# LLM4VKG Matcher Improvement

This project explores improvements to matching relational database schemas with ontology concepts using LLM4VKG.

## Experiment results

[CodeSencor](experiments/CodeSencor/results/README.md) · [ddf172](experiments/ddf172/results/README.md) · [PiotrFoltyniewicz](experiments/PiotrFoltyniewicz/results/README.md)

## Data acquisition

The current analysis uses four datasets in `datasets/` (the earlier CMT-only version used `dataset/`).
The files are available locally; no separate download is needed when these folders are present in your checkout.
If a dataset is missing, obtain it from the source below and preserve the listed directory structure.

| Dataset | Contents | Source | Local path |
| --- | --- | --- | --- |
| CMT structured | Papers, authors, reviews, and program committees | [LLM4VKG scenario](https://github.com/HomuraT/LLM4VKG/tree/main/datasets/rodi/cmt_structured) | `datasets/rodi/cmt_structured/` |
| SIGKDD renamed | Conference organization, papers, participants, sponsors, and registration | [LLM4VKG scenario](https://github.com/HomuraT/LLM4VKG/tree/main/datasets/rodi/sigkdd_renamed) | `datasets/rodi/sigkdd_renamed/` |
| Chinook | Music catalog, customers, and sales | [PostgreSQL dump](https://raw.githubusercontent.com/lerocha/chinook-database/master/ChinookDatabase/DataSources/Chinook_PostgreSql.sql) | `datasets/chinook/Chinook_PostgreSql.sql` |
| Northwind | Products, suppliers, customers, and orders | [PostgreSQL dump](https://raw.githubusercontent.com/pthom/northwind_psql/master/northwind.sql) | `datasets/northwind/northwind.sql` |

For each RODI scenario, retain the complete folder, including:

| File | Description |
| --- | --- |
| `dump.sql` | PostgreSQL dump of the scenario. |
| `ontology.ttl` | Ontology in RDF/Turtle, used for analysis. |
| `ontology.owl` | Ontology in OWL/XML, preserved as a source. |
| `queries/*.qpair` | Reference SQL-SPARQL query pairs. |

The SQL and SPARQL query pairs used in the [RODI benchmark](https://github.com/chrpin/rodi) are stored in two directories, each containing 29 `.qpair` files.

- [`datasets/rodi/cmt_structured/queries/`](datasets/rodi/cmt_structured/queries/)
- [`datasets/rodi/sigkdd_renamed/queries/`](datasets/rodi/sigkdd_renamed/queries/)

- [Northwind](datasets/northwind/ontology.ttl) — [Ontop](https://github.com/ontop/ontop/blob/efeac43a26e834727a23d771a77f304c5a8d08db/test/docker-tests/src/test/resources/mysql/northwind/northwind.owl), converted to Turtle. [Apache 2.0](datasets/northwind/ONTOP-LICENSE.txt).
- [Chinook](datasets/chinook/ontology.ttl) — subset of [RIGOR](https://github.com/NadeenAhmad/RIGOR/blob/88c582081e882b206297413c921d0f886dff6cec/output/generated_ontologies/rigor_chinook_deepseek_ontology.owl). [MIT](datasets/chinook/RIGOR-LICENSE.txt).

## Exploratory data analysis (EDA)

- [Notebook](docs/EDA.ipynb): code, results, and findings in English.
- [HTML report](docs/EDA.html): results without code.
- [Full profiles and import logs](docs/results/): detailed statistics and checks.

The notebook imports the dumps into PostgreSQL and checks record counts across
source dumps, SQL tables, and DataFrames. It covers:

- schema completeness, missing values, empty tables, and primary/foreign key integrity;
- ontology classes and properties, graph sizes, relation types, and textual descriptions;
- reference query availability and SQL execution;
- implications for preprocessing and matcher design, resource estimates, and conclusions.

**Findings for CMT:** 32 tables, 5,386 rows, 20 empty tables, and 19.46% NULL values.
The current EDA also covers SIGKDD, Chinook, and Northwind; see the notebook for the complete comparison.
EDA runs on a CPU without GPU or LLM API calls. Missing values and empty tables need interpretation before preprocessing.

The ontology graph statistics do not describe a materialized VKG. Reproducing the
paper's evaluation additionally requires scenario configuration and mappings, and
executing SPARQL through a VKG to compare its answers with the reference SQL results.
Chinook and Northwind have no reference SQL-SPARQL query pairs in this project.

### Setup (Linux / WSL)

Use Python 3.12 and PostgreSQL server/client tools. No Docker is required.
On Debian/Ubuntu, install the prerequisites:

```bash
sudo apt update
sudo apt install python3 python3-venv postgresql postgresql-client libpq-dev
```

Check that `python3 --version` reports the intended Python version. From the project
root, run setup as a regular user (without `sudo`):

```bash
bash scripts/setup_eda.sh
```

Setup installs [requirements-eda.txt](requirements-eda.txt) into `.eda_runtime/venv`,
creates a separate PostgreSQL cluster, and starts it on `127.0.0.1:55439`, with user
`eda` and no password (local testing only). The EDA runtime is separate from the
project's `uv` environment (`.venv`, created by `uv sync`); it pins the notebook
dependencies itself. PostgreSQL binaries are located using
`pg_config` or `pg_ctl`; set `PG_BINDIR` if they are installed elsewhere:

```bash
PG_BINDIR=/usr/lib/postgresql/16/bin bash scripts/setup_eda.sh
```

Adjust that example to your installed PostgreSQL version. Use a fresh `.eda_runtime`
on Linux/WSL; Windows virtual environments and database clusters cannot be reused there.
The setup script targets Linux/WSL, not native PowerShell.

### Run the notebook

After setup, execute all cells and save their outputs from the project root:

```bash
./.eda_runtime/venv/bin/python -m jupyter nbconvert \
  --to notebook --execute --inplace \
  --ExecutePreprocessor.timeout=600 docs/EDA.ipynb
```

Refresh the HTML report after a successful run:

```bash
./.eda_runtime/venv/bin/python -m jupyter nbconvert \
  --to html --no-input docs/EDA.ipynb
```

Alternatively, open `docs/EDA.ipynb` in VS Code, select
`.eda_runtime/venv/bin/python` as the notebook kernel, and choose **Run All**.
The notebook can run from the project root or `docs/`; PostgreSQL must be running first.
Rerun `bash scripts/setup_eda.sh` to start the existing cluster if it has been stopped.

The analysis creates temporary databases and removes them after use. Raw files remain
unchanged. Import copies omit only the obsolete `default_with_oids` setting and
Chinook database creation/switching commands. Import stops on any SQL error.
Profiles and import logs are written to `docs/results/`.

Stop the local PostgreSQL cluster after use:

```bash
"$(cat .eda_runtime/pg_bin.txt)/pg_ctl" -D .eda_runtime/pgdata -m fast stop
```

## Data preprocessing

Run from the repository root with PostgreSQL running and `psql` on `PATH`
or in `PG_BINDIR`. Set `PGHOST`, `PGPORT`, and `PGUSER` if they differ
from `127.0.0.1`, `55439`, and `eda`. The user needs permission to create databases.

The project environment is managed with [uv](https://docs.astral.sh/uv/):
`pyproject.toml` and `uv.lock` pin the dependencies, and `.python-version` pins
Python 3.12, which `uv sync` provisions automatically. Install uv once, then sync
and run the exporter from the repository root:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
uv sync
uv run scripts/preprocess.py
```

This replaces the old `python -m venv` / `pip install` flow on every platform.
On Windows, run `uv sync` first (it creates `.venv`), then run the
`preprocess.ps1` script to start the local PostgreSQL cluster if needed and
export the data.

Pass a dataset name such as `chinook` to export one dump. Each JSON file in
`out/preprocessed/` includes `schema_name` (the PostgreSQL namespace), `schema`
(tables, column types, and PK/FK in LLM4VKG's `table_info` format), and
`profiles` (row counts and column statistics) alongside `data` (all rows).
Both `profiles` and `data` are keyed by table name.

```json
{
  "schema_name": "public",
  "schema": {
    "region": {
      "table_name": "region",
      "columns": [
        {"column_name": "region_id", "data_type": "smallint", "is_primary_key": true},
        {"column_name": "region_description", "data_type": "character varying", "is_primary_key": false}
      ],
      "primary_keys": ["region_id"],
      "foreign_keys": []
    }
  },
  "profiles": {
    "region": {
      "row_count": 4,
      "columns": {
        "region_id": {
          "null_count": 0, "null_ratio": 0.0, "distinct_count": 4, "distinct_ratio": 1.0,
          "examples": ["1", "2", "3", "4"],
          "top_values": [
            {"value": "1", "count": 1}, {"value": "2", "count": 1},
            {"value": "3", "count": 1}, {"value": "4", "count": 1}
          ],
          "numeric": {"min": 1, "max": 4, "mean": 2.5}
        },
        "region_description": {
          "null_count": 0, "null_ratio": 0.0, "distinct_count": 4, "distinct_ratio": 1.0,
          "examples": ["Eastern", "Northern", "Southern", "Western"],
          "top_values": [
            {"value": "Eastern", "count": 1}, {"value": "Northern", "count": 1},
            {"value": "Southern", "count": 1}, {"value": "Western", "count": 1}
          ],
          "text": {
            "empty_count": 0, "whitespace_count": 0,
            "min_length": 7, "max_length": 8, "mean_length": 7.5
          }
        }
      }
    }
  },
  "data": {
    "region": [
      {"region_id": 1, "region_description": "Eastern"},
      {"region_id": 2, "region_description": "Western"},
      {"region_id": 3, "region_description": "Northern"},
      {"region_id": 4, "region_description": "Southern"}
    ]
  }
}
```

- `columns` includes the NULL count and ratio, distinct non-NULL count and
  ratio, up to 10 distinct text examples, and the five most frequent non-NULL
  values. Ratios are fractions from 0 to 1 and are `null` when their denominator
  is zero. The distinct ratio uses the number of non-NULL values.
- Numeric columns add min, max, and mean. Date and timestamp columns add
  min and max. Text columns add length statistics and counts of empty and
  whitespace-only values. Binary columns have empty example and frequency lists.
- `data` contains a list of complete rows for each table, ordered by primary key
  where one exists. Empty tables have `[]`. SQL NULL becomes JSON `null`.
  Exact decimals and dates are strings, and binary values use PostgreSQL hex.

The exporter computes statistics and reads rows from a temporary PostgreSQL
database. In the loaded `payload`, `payload["data"]["region"]` contains the rows,
and `payload["profiles"]["region"]["columns"]["region_description"]` contains a
column profile. LLM4VKG's `TableDataset` and `DBSchemaGraph` accept
`payload["schema"]`. The original pipeline reads the schema and full records
directly from PostgreSQL.

## License and attribution

- Project code and documentation: [MIT](LICENSE).
- CMT dataset (`cmt_structured`): [MIT, as distributed by RODI](https://github.com/chrpin/rodi/blob/64ae74ba2b9d21e98733e0ddfbd3a1ffae73706a/LICENSE). Copyright (c) 2015 Christoph Pinkel, fluid Operations AG. Redistribution requires preserving the original copyright and license notice.
- For other RODI material, consult the [RODI repository](https://github.com/chrpin/rodi) and the distributed notices.
- Chinook: [upstream license](https://github.com/lerocha/chinook-database/blob/master/LICENSE.md).
- Northwind PostgreSQL port: [upstream repository and attribution](https://github.com/pthom/northwind_psql).

The project's code license should not be assumed to cover external datasets.

## References

- Xiao et al. (2025). [*LLM4VKG: Leveraging Large Language Models for Virtual Knowledge Graph Construction*](https://doi.org/10.24963/ijcai.2025/525). [Authors' implementation](https://github.com/HomuraT/LLM4VKG).
- [RODI: Relational-to-Ontology Mapping Quality Benchmark](https://github.com/chrpin/rodi). Pinkel et al. (2018), [paper](https://doi.org/10.3233/SW-170268).
- Nguyen et al. (2025), [KROMA](https://arxiv.org/abs/2507.14032).
- Parciak et al. (2024), [Schema Matching with Large Language Models](https://www.vldb.org/workshops/2024/proceedings/TaDA/TaDA.8.pdf).
- [Jev](https://typesafe.ai/blog/introducing-system-one-models-and-jev): a vendor description, not a published RODI experiment.
