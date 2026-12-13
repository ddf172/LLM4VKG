"""Freeze LLM4VKG ontology-completion inputs, optionally checking PostgreSQL parity."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import types

OUT = Path(__file__).resolve().parent
# The original project scripts use sibling imports, including in evaluate_matching.
sys.path.insert(0, str(OUT.parents[1] / "scripts"))
from postgres_data import CONNECTION, ROOT, SOURCES, restored_dataset, schema_name

RESULTS = OUT / "results"
UPSTREAM = "f107bd9b737aa37c69ad55c4b9f3435137122b32"
BGE = "5617a9f61b028005a4858fdac845db406aefb181"


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def paths(dataset):
    json_path = ROOT / "out/preprocessed" / f"{dataset}.json"
    ontology = (ROOT / "datasets" / SOURCES[dataset]).with_name("ontology.ttl")
    return json_path, ontology


def load_authors(path):
    revision = subprocess.check_output(["git", "-C", path, "rev-parse", "HEAD"], text=True).strip()
    if revision != UPSTREAM:
        raise ValueError(f"Expected HomuraT/LLM4VKG at {UPSTREAM}, found {revision}")
    sys.path.insert(0, str(path.resolve()))
    from run_components import PAIR_PREDICTION_PROMPT
    prompt = json.loads((path / "prompts/OntologyCompletion/prompt.json").read_text())
    if prompt["pair_prediction"]["content"] != PAIR_PREDICTION_PROMPT:
        raise ValueError("Local pair_prediction prompt differs from upstream")


def postgres_payload(dataset):
    import psycopg
    from preprocess import read_profiles, read_data, read_table_info, encode_value

    # Upstream imports a private config module. get_table_structure takes explicit settings.
    config = types.ModuleType("config")
    config.db_config = {}
    sys.modules.setdefault("config", config)
    from src.db_utils.db_utils import get_table_structure
    ns = schema_name(dataset)
    with psycopg.connect(dbname="postgres", autocommit=True, **CONNECTION) as admin:
        with restored_dataset(admin, dataset) as conn:
            schema = get_table_structure(conn.info.dbname, password=os.getenv("PGPASSWORD", ""),
                                         db_schema=ns, **CONNECTION)
            export_schema = read_table_info(conn, ns)
            payload = dict(schema_name=ns, schema=export_schema,
                           profiles=read_profiles(conn, ns, export_schema),
                           data=read_data(conn, ns, export_schema))
    return schema, json.loads(json.dumps(payload, default=encode_value))


def compare_schema(a, b):
    # The authors' PG query does not preserve composite primary-key order.
    def normalized(schema):
        return {key: dict(row, primary_keys=sorted(row["primary_keys"])) for key, row in schema.items()}
    if normalized(a) != normalized(b):
        raise ValueError("Database schema mismatch")
    from src.vkg_generation.mapping_pattern_recognition import DBSchemaGraph
    left, right = DBSchemaGraph(a), DBSchemaGraph(b)
    if set(left.graph) != set(right.graph):
        raise ValueError("Schema graph mismatch")
    counts = {}
    for kind in left.mapping_pattern_types:
        first = sorted(left.recognize_mapping_pattern(kind))
        if first != sorted(right.recognize_mapping_pattern(kind)):
            raise ValueError(f"Mapping pattern mismatch for {kind}")
        counts[kind] = len(first)
    return counts


def rank(schema, ontology, encoder):
    from src.vkg_generation.VKGDatasets import TableDataset
    table = TableDataset(dict(sorted(schema.items())))
    batches = [
        (table.get_table_names(), table.get_table_names(), ["class", "object property"]),
        (table.get_column_names(mode="simple"), table.get_column_names(), "data property"),
    ]
    rows = {}
    for ids, texts, kind in batches:
        # Sort the upstream sets before topk to make ties reproducible across processes.
        names, iris = ontology.get_attr_names(kind)
        pairs = sorted(zip(names, iris, strict=True))
        targets = [name for name, _ in pairs]
        sources = encoder.encode(texts, convert_to_tensor=True, show_progress_bar=False)
        concepts = encoder.encode(targets, convert_to_tensor=True, show_progress_bar=False)
        indices = (sources @ concepts.T).topk(min(50, len(targets)), dim=1).indices.tolist()
        for key, text, order in zip(ids, texts, indices, strict=True):
            rows[key] = {"source": text, "ranked": [pairs[i][1] for i in order]}
    return rows


def prepare(encoder, verify):
    from src.vkg_generation.VKGDatasets import OntologyDataset
    checked = []
    for dataset in SOURCES:
        path, ttl = paths(dataset)
        payload = json.loads(path.read_text())
        ontology = OntologyDataset(str(ttl))
        ranked = rank(payload["schema"], ontology, encoder)
        print(f"{dataset}: {len(ranked)} sources", flush=True)
        if verify:
            schema, export = postgres_payload(dataset)
            if export != payload:
                raise ValueError(f"{dataset}: fresh PostgreSQL export differs from JSON")
            counts = compare_schema(schema, payload["schema"])
            if rank(schema, ontology, encoder) != ranked:
                raise ValueError(f"{dataset}: different source strings or ordered BGE candidates")
            checked.append(dict(dataset=dataset, rows=sum(map(len, export["data"].values())),
                                tables=len(schema), columns=len(ranked)-len(schema),
                                identical_matcher_inputs=len(ranked), **counts))
            print(checked[-1], flush=True)
        # One IRI dictionary per dataset keeps the frozen lists small and preserves
        # distinct IRIs sharing a local name (e.g. the two CMT Review classes).
        vocab = sorted(set(iri for row in ranked.values() for iri in row["ranked"]))
        index = {iri: i for i, iri in enumerate(vocab)}
        for row in ranked.values():
            row["ranked"] = [index[iri] for iri in row["ranked"]]
        frozen = dict(json_sha256=digest(path), ontology_sha256=digest(ttl), upstream=UPSTREAM,
                      bge_m3=BGE, iris=vocab, rows=ranked)
        out = OUT / "inputs" / f"{dataset}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(frozen, ensure_ascii=False, separators=(",", ":")) + "\n")
    if verify:
        RESULTS.mkdir(parents=True, exist_ok=True)
        with (RESULTS / "postgres_parity.csv").open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=checked[0], lineterminator="\n")
            writer.writeheader()
            writer.writerows(checked)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", required=True, type=Path)
    parser.add_argument("--local-bge", type=Path, help="Local copy of the pinned BAAI/bge-m3 snapshot")
    parser.add_argument("--verify-postgres", action="store_true")
    args = parser.parse_args()
    load_authors(args.upstream)
    from sentence_transformers import SentenceTransformer
    if args.local_bge:
        if digest(args.local_bge / "pytorch_model.bin") != "b5e0ce3470abf5ef3831aa1bd5553b486803e83251590ab7ff35a117cf6aad38":
            raise ValueError("Unexpected BGE-M3 weights")
        model = SentenceTransformer(str(args.local_bge), device="cpu", local_files_only=True)
    else:
        model = SentenceTransformer("BAAI/bge-m3", device="cpu", revision=BGE)
    prepare(model, args.verify_postgres)


if __name__ == "__main__":
    main()
