"""Score paired RODI answer exports from PostgreSQL and aligned Ontop runs."""
import argparse
import csv
import json
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
ARMS = ("baseline", "examples", "profiles", "both")


def load_answers(path, expected):
    data = json.loads(path.read_text(encoding="utf-8"))
    if set(data) != expected:
        raise ValueError(f"{path}: missing {sorted(expected - set(data))}, "
                         f"unexpected {sorted(set(data) - expected)}")
    for query, rows in data.items():
        if not isinstance(rows, list) or any(
            not isinstance(row, list) or any(
                cell is not None and not isinstance(cell, str) for cell in row)
            for row in rows
        ):
            raise ValueError(f"{path}: {query} must contain arrays of strings or nulls")
    return {query: {tuple(row) for row in rows} for query, rows in data.items()}


def score(reference, actual):
    if not reference and not actual:
        return 1.0, 1.0, 1.0
    overlap = len(reference & actual)
    return (overlap / len(actual) if actual else 0.0,
            overlap / len(reference) if reference else 0.0,
            2 * overlap / (len(reference) + len(actual)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=("cmt_structured", "sigkdd_renamed"))
    parser.add_argument("answers", type=Path, help="Directory with sql.json and one JSON per arm")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    queries = ROOT / "datasets" / "rodi" / args.scenario / "queries"
    expected = {path.stem for path in queries.glob("*.qpair")}
    if not expected:
        raise ValueError(f"No RODI query pairs found in {queries}")
    reference = load_answers(args.answers / "sql.json", expected)
    results = {arm: load_answers(args.answers / f"{arm}.json", expected) for arm in ARMS}
    rows = []
    for query in sorted(expected):
        baseline = score(reference[query], results["baseline"][query])[2]
        for arm, answers in results.items():
            widths = {len(row) for row in reference[query] | answers[query]}
            if len(widths) > 1:
                raise ValueError(f"{query}/{arm}: inconsistent projection widths")
            precision, recall, f1 = score(reference[query], answers[query])
            rows.append(dict(query=query, arm=arm, sql_rows=len(reference[query]),
                             sparql_rows=len(answers[query]), precision=precision,
                             recall=recall, f1=f1, delta_f1=f1 - baseline))
    output = args.out or ROOT / "docs" / "results" / "matching" / f"rodi_{args.scenario}.csv"
    with output.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    for arm in ARMS:
        subset = [row for row in rows if row["arm"] == arm]
        print(f"{arm}: macro F1 {mean(row['f1'] for row in subset):.3f}, "
              f"delta {mean(row['delta_f1'] for row in subset):+.3f}")


if __name__ == "__main__":
    main()
