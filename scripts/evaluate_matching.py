"""Run offline RODI matching experiments and export auditable results."""
import csv
import json
import re
from collections import defaultdict
from pathlib import Path
from urllib.parse import quote

from rdflib import Graph, Literal, Namespace, OWL, RDF, RDFS, URIRef

from run_components import Matcher, Namer, Retriever

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs/results/matching"
DATA = ROOT / "datasets/rodi"
RETRIEVER = Retriever()


def write_csv(name, rows):
    with (OUT / name).open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def local(term):
    return str(term).rsplit("#", 1)[-1].rsplit("/", 1)[-1]


def references(scenario, namespace):
    """Only unconditional single-table counts and single-column projections."""
    cases = defaultdict(list)
    for path in sorted((scenario / "queries").glob("*.qpair")):
        content = path.read_text(encoding="utf-8").replace("\\n\\", " ")
        sql = re.search(r"^sql=(.*?)^sparql=", content, re.M | re.S)
        if not sql:
            continue
        query = " ".join(sql[1].replace('"', "").split())
        graph = re.search(r"WHERE\s*\{([^}]+)\}\s*(?:categories=|$)", content, re.I)
        if not graph:
            continue
        pattern = graph[1].strip()
        count = re.fullmatch(r"SELECT COUNT\(\*\) FROM (\w+)", query, re.I)
        cls = re.fullmatch(r"\?\w+\s+rdf:type\s+:(\w+)", pattern)
        if count and cls:
            cases["class", count[1], "", str(namespace[cls[1]])].append(path.stem)
        col = re.fullmatch(r"SELECT (\w+)\.(\w+) FROM \1", query, re.I)
        prop = re.fullmatch(r"\?\w+\s+rdf:type\s+:[\w-]+\s*;\s*(rdfs:|:)([\w-]+)\s+\?\w+", pattern)
        if col and prop:
            uri = RDFS[prop[2]] if prop[1] == "rdfs:" else namespace[prop[2]]
            cases["property", col[1], col[2], str(uri)].append(path.stem)
    return cases


def trigram(left, right):
    def grams(value):
        value = value.casefold()
        return {value[i:i + 3] for i in range(len(value) - 2)}
    a, b = grams(left), grams(right)
    return len(a & b) / len(a | b) if a or b else float(left.casefold() == right.casefold())


def value_hints(profile):
    values = [str(x).strip() for x in profile["examples"] if str(x).strip()]
    if not values:
        return set()
    rules = {"email": r"\S+@\S+\.\S+", "url": r"https?://\S+",
             "date": r"\d{4}-\d\d-\d\d.*", "number": r"-?\d+(\.\d+)?"}
    return {tag for tag, pattern in rules.items()
            if all(re.fullmatch(pattern, x, re.I) for x in values)}


def profile_hints(profile):
    if not profile["distinct_count"]:
        return set()
    if "numeric" in profile:
        return {"number"}
    if "text" in profile:
        return {"string"}
    if any(k in profile for k in ("date", "datetime", "temporal", "timestamp")):
        return {"date"}
    return set()


def target_hints(graph, uri):
    name = re.sub(r"[^a-z]", "", local(uri).lower())
    tags = {tag for tag in ("email", "url", "date") if tag in name}
    types = {local(t).lower() for t in graph.objects(uri, RDFS.range)}
    if types & {"string", "literal"}:
        tags.add("string")
    if types & {"date", "datetime"}:
        tags.add("date")
    if types & {"integer", "int", "decimal", "float", "double", "long"}:
        tags.add("number")
    return tags


def evaluate(dataset, data):
    scenario = DATA / dataset
    graph = Graph().parse(scenario / "ontology.ttl")
    namespace = Namespace(dict(graph.namespaces())[""])
    candidates = {
        "class": set(graph.subjects(RDF.type, OWL.Class)),
        "property": set(graph.subjects(RDF.type, OWL.DatatypeProperty)) | {RDFS.label, RDFS.comment},
    }
    rows = []
    matcher = Matcher()
    for (kind, table, column, gold), queries in references(scenario, namespace).items():
        pool = sorted(str(x) for x in candidates[kind] if isinstance(x, URIRef))
        source = column or table
        profile = data["profiles"][table]["columns"][column] if column else None
        variants = ["trigram", "name"]
        if profile:
            variants += ["examples", "profiles", "both"]
        for variant in variants:
            hints = set()
            if variant in ("examples", "both"):
                hints |= value_hints(profile)
            if variant in ("profiles", "both"):
                hints |= profile_hints(profile)
            def score(uri):
                if variant == "trigram":
                    return trigram(source, local(uri))
                return (RETRIEVER.similarity(source, local(uri))
                        + 0.25 * len(hints & target_hints(graph, URIRef(uri))))
            ranking = sorted(pool, key=lambda uri: (-score(uri), uri))
            def record(method, decision, prediction):
                rows.append(dict(dataset=dataset, kind=kind, table=table, column=column,
                                 queries="|".join(queries), gold=gold, method=method,
                                 hints="|".join(sorted(hints)), label=decision, prediction=prediction,
                                 correct=int(prediction == gold), top5=int(gold in ranking[:5])))
            record(variant, "top1", ranking[0])
            if variant == "name" and kind == "class":
                match = matcher.invoke(dict(source_concept=source,
                                            target_concepts=[local(x) for x in ranking[:5]]))
                accepted = next((x for x in ranking[:5] if local(x) == match["target_concept"]
                                 and match["label"] == "highly matching"), "")
                record("local_matcher", match["label"], accepted)
    return rows


def empty_ontology(dataset, data):
    graph = Graph()
    ns = Namespace(f"urn:llm4vkg:{dataset}:")
    namer = Namer()
    names = {}
    for table in sorted(data["schema"]):
        label = namer.invoke({"source_DB_concept": table})["name"]
        uri = ns["class/" + quote(table, safe="")]
        names[table] = label
        graph.add((uri, RDF.type, OWL.Class))
        graph.add((uri, RDFS.label, Literal(label)))
    for table, info in data["schema"].items():
        domain = ns["class/" + quote(table, safe="")]
        foreign = {f["column_name"]: f["foreign_table"] for f in info["foreign_keys"]}
        for col in info["columns"]:
            column = col["column_name"]
            prop = ns["property/" + quote(table, safe="") + "/" + quote(column, safe="")]
            graph.add((prop, RDFS.domain, domain))
            graph.add((prop, RDFS.label, Literal(column)))
            if column in foreign:
                target = ns["class/" + quote(foreign[column], safe="")]
                assert (target, RDF.type, OWL.Class) in graph
                graph.add((prop, RDF.type, OWL.ObjectProperty))
                graph.add((prop, RDFS.range, target))
            else:
                graph.add((prop, RDF.type, OWL.DatatypeProperty))
    path = OUT / f"empty_{dataset}.ttl"
    graph.serialize(path, format="turtle")
    assert set(Graph().parse(path)) == set(graph)
    return names, dict(dataset=dataset, classes=len(names), duplicate_labels=len(names)-len(set(names.values())),
                       object_properties=len(set(graph.subjects(RDF.type, OWL.ObjectProperty))),
                       data_properties=len(set(graph.subjects(RDF.type, OWL.DatatypeProperty))),
                       triples=len(graph))


def main():
    OUT.mkdir(exist_ok=True, parents=True)
    records, empty = [], []
    for dataset in ("cmt_structured", "sigkdd_renamed", "northwind", "chinook"):
        data = json.loads((ROOT / "out/preprocessed" / f"{dataset}.json").read_text(encoding="utf-8"))
        names, stats = empty_ontology(dataset, data)
        if (DATA / dataset).is_dir():
            results = evaluate(dataset, data)
            records.extend(results)
            cases = [r for r in results if r["kind"] == "class" and r["method"] == "name"]
            stats["reference_classes"] = len(cases)
            stats["exact_labels"] = sum(names[r["table"]] == local(r["gold"]) for r in cases)
        else:
            stats.update(reference_classes=0, exact_labels="")
        empty.append(stats)
    write_csv("predictions.csv", records)
    groups = defaultdict(list)
    for r in records:
        groups[r["dataset"], r["kind"], r["method"]].append(r)
    summary = [dict(dataset=d, kind=k, method=m, cases=len(rows),
                    correct=sum(r["correct"] for r in rows), gold_in_top5=sum(r["top5"] for r in rows))
               for (d, k, m), rows in sorted(groups.items())]
    write_csv("scores.csv", summary)
    write_csv("empty.csv", empty)


if __name__ == "__main__":
    main()
