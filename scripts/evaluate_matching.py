"""Run offline RODI matching experiments and export auditable results."""
import csv
import json
import re
from collections import defaultdict
from pathlib import Path
from random import Random
from urllib.parse import quote

from rdflib import Graph, Literal, Namespace, OWL, RDF, RDFS, URIRef

from run_components import Namer, Retriever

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


def value_hints(examples):
    values = [str(x).strip() for x in examples if str(x).strip()]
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


def evaluate(dataset, data, rejection):
    scenario = DATA / dataset
    graph = Graph().parse(scenario / "ontology.ttl")
    namespace = Namespace(dict(graph.namespaces())[""])
    candidates = {
        "class": set(graph.subjects(RDF.type, OWL.Class)),
        "property": set(graph.subjects(RDF.type, OWL.DatatypeProperty)) | {RDFS.label, RDFS.comment},
    }
    rows = []
    for (kind, table, column, gold), queries in references(scenario, namespace).items():
        pool = sorted(str(x) for x in candidates[kind] if isinstance(x, URIRef))
        source = column or table
        profile = data["profiles"][table]["columns"][column] if column else None
        sql_type = next((c["data_type"] for c in data["schema"][table]["columns"]
                         if c["column_name"] == column), "") if column else ""
        variants = ["name"]
        if profile:
            variants += ["table_context", "ontology_domain", "sql_date_type",
                         "schema", "examples", "profiles", "both"]
        examples = profile["examples"] if profile else []
        runs = [(variant, None, examples) for variant in variants]
        if profile:
            for seed in range(10):
                samples = list(examples)
                Random(seed).shuffle(samples)
                for size in (1, 3, 10):
                    runs.append((f"sample_{size}", seed, samples[:size]))
        for variant, seed, samples in runs:
            hints = set()
            if variant in ("examples", "both") or seed is not None:
                hints |= value_hints(samples)
            if variant in ("profiles", "both"):
                hints |= profile_hints(profile)
            def score(uri):
                lexical = RETRIEVER.similarity(source, local(uri))
                if variant == "name":
                    return lexical
                term = URIRef(uri)
                context = RETRIEVER.similarity(f"{table} {source}", local(uri))
                domain = max((RETRIEVER.similarity(table, local(x))
                              for x in graph.objects(term, RDFS.domain)
                              if isinstance(x, URIRef)), default=0)
                hints_for_target = target_hints(graph, term)
                type_match = ("date" in hints_for_target and
                              sql_type.startswith(("date", "timestamp")))
                if variant == "table_context":
                    return lexical + 0.25 * context
                if variant == "ontology_domain":
                    return lexical + 0.25 * domain
                if variant == "sql_date_type":
                    return lexical + 0.25 * type_match
                return (lexical + 0.25 * context + 0.25 * domain
                        + 0.25 * type_match + 0.25 * len(hints & hints_for_target))
            scores = {uri: score(uri) for uri in pool}
            ranking = sorted(pool, key=lambda uri: (-scores[uri], uri))
            if variant in ("schema", "examples", "profiles", "both"):
                if gold not in scores:
                    raise ValueError(f"{dataset}/{table}.{column}: target outside candidate pool")
                for condition, options in (
                    ("intact", ranking),
                    ("target_withheld", [uri for uri in ranking if uri != gold]),
                ):
                    margin = scores[options[0]] - scores[options[1]]
                    for threshold in (0.0, 0.05, 0.10):
                        prediction = options[0] if margin >= threshold else ""
                        rejection.append(dict(
                            dataset=dataset, table=table, column=column, method=variant,
                            condition=condition, threshold=threshold, margin=round(margin, 6),
                            prediction=prediction, accepted=int(bool(prediction)),
                            correct=int(prediction == (gold if condition == "intact" else "")),
                        ))
            rows.append(dict(
                dataset=dataset, kind=kind, table=table, column=column,
                queries="|".join(queries), gold=gold, method=variant, seed=seed,
                hints="|".join(sorted(hints)), prediction=ranking[0],
                correct=int(ranking[0] == gold), top5=int(gold in ranking[:5]),
            ))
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


def describe_empty(dataset, data, names):
    lines = [
        f"## {dataset}", "",
        f"[Generated Turtle](empty_{dataset}.ttl)", "",
        "| SQL table | Generated class label | Literal properties | Object properties and target class |",
        "| --- | --- | --- | --- |",
    ]
    for table, info in sorted(data["schema"].items()):
        foreign = {fk["column_name"]: fk["foreign_table"] for fk in info["foreign_keys"]}
        literals = [f"`{col['column_name']}`" for col in info["columns"]
                    if col["column_name"] not in foreign]
        links = [f"`{column}` → **{names[target]}** (`{target}`)"
                 for column, target in foreign.items()]
        lines.append(f"| `{table}` | **{names[table]}** | "
                     f"{', '.join(literals) or '—'} | {', '.join(links) or '—'} |")
    return "\n".join(lines)


def main():
    OUT.mkdir(exist_ok=True, parents=True)
    records, empty, rejection, descriptions = [], [], [], []
    for dataset in ("cmt_structured", "sigkdd_renamed", "northwind", "chinook"):
        data = json.loads((ROOT / "out/preprocessed" / f"{dataset}.json").read_text(encoding="utf-8"))
        names, stats = empty_ontology(dataset, data)
        descriptions.append(describe_empty(dataset, data, names))
        if (DATA / dataset).is_dir():
            results = evaluate(dataset, data, rejection)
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
    write_csv("rejection.csv", rejection)
    review_intro = (
        "# Empty ontology semantic review\n\n"
        "Each row shows the class created for a SQL table, including the class label, "
        "literal properties and FK-derived relationships. Target tables appear in parentheses.\n\n"
        "For each row, check whether the label describes the entity, whether a linking table "
        "should be represented as a class or a relationship, and whether the property names "
        "and relationship directions express the intended meaning. Review identifier columns "
        "separately from descriptive attributes. The tables expose the generated decisions "
        "for human review. They record no semantic verdict.\n\n"
    )
    (OUT / "empty_review.md").write_text(
        review_intro + "\n\n".join(descriptions) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
