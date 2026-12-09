"""Restore a project dump and export its schema, statistics, and all rows."""

import argparse
from datetime import date
from decimal import Decimal
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

if __package__:
    from .postgres_data import CONNECTION, ROOT, SOURCES, restored_dataset, schema_name
else:
    from postgres_data import CONNECTION, ROOT, SOURCES, restored_dataset, schema_name


EXAMPLE_SIZE = 10
TOP_VALUES = 5
NUMERIC_TYPES = {'smallint', 'integer', 'bigint', 'numeric', 'real', 'double precision'}
TEMPORAL_TYPES = {'date', 'timestamp without time zone', 'timestamp with time zone'}
TEXT_TYPES = {'text', 'character varying', 'character'}


def read_column_profile(connection, table, name, data_type, row_count):
    column = sql.Identifier(name)
    group, metrics = None, {}
    if data_type in NUMERIC_TYPES:
        group = 'numeric'
        metrics = {
            'min': 'min({column})',
            'max': 'max({column})',
            'mean': 'avg({column})::double precision',
        }
    elif data_type in TEMPORAL_TYPES:
        group = 'temporal'
        metrics = {'min': 'min({column})', 'max': 'max({column})'}
    elif data_type in TEXT_TYPES:
        group = 'text'
        metrics = {
            'empty_count': "count(*) FILTER (WHERE {column} = '')",
            'whitespace_count': "count(*) FILTER (WHERE {column} ~ '^[[:space:]]+$')",
            'min_length': 'min(char_length({column}))',
            'max_length': 'max(char_length({column}))',
            'mean_length': 'avg(char_length({column}))::double precision',
        }

    expressions = ('count(*) - count({column})', 'count(DISTINCT {column})', *metrics.values())
    aggregates = sql.SQL(', ').join(sql.SQL(expr).format(column=column) for expr in expressions)
    query = sql.SQL('SELECT {} FROM {}').format(aggregates, table)
    null_count, distinct_count, *extra = connection.execute(query).fetchone()
    non_null_count = row_count - null_count

    frequencies = []
    if data_type != 'bytea' and non_null_count:
        distribution = sql.SQL('''
            SELECT {column}::text COLLATE "C", count(*)
            FROM {table}
            WHERE {column} IS NOT NULL
            GROUP BY {column}
            ORDER BY 1
        ''').format(column=column, table=table)
        frequencies = connection.execute(distribution).fetchall()
    examples = [value for value, _ in frequencies]
    if len(examples) > EXAMPLE_SIZE:
        last = len(examples) - 1
        examples = [examples[i * last // (EXAMPLE_SIZE - 1)] for i in range(EXAMPLE_SIZE)]
    ranked = sorted(frequencies, key=lambda item: (-item[1], item[0]))[:TOP_VALUES]

    profile = {
        'null_count': null_count,
        'null_ratio': null_count / row_count if row_count else None,
        'distinct_count': distinct_count,
        'distinct_ratio': distinct_count / non_null_count if non_null_count else None,
        'examples': examples,
        'top_values': [{'value': value, 'count': count} for value, count in ranked],
    }
    if group:
        profile[group] = dict(zip(metrics, extra, strict=True))
    return profile


def read_table_info(connection, namespace):
    """Read the schema in the structure used by LLM4VKG."""
    columns = connection.execute('''
        SELECT c.table_name, c.column_name, c.data_type
        FROM information_schema.columns c
        JOIN information_schema.tables t USING (table_catalog, table_schema, table_name)
        WHERE c.table_schema = %s AND t.table_type = 'BASE TABLE'
        ORDER BY c.table_name, c.ordinal_position
    ''', (namespace,)).fetchall()
    table_info = {}
    for name, column, data_type in columns:
        table = table_info.setdefault(name, {
            'table_name': name, 'columns': [], 'primary_keys': [], 'foreign_keys': [],
        })
        table['columns'].append({
            'column_name': column, 'data_type': data_type, 'is_primary_key': False,
        })

    constraints = connection.execute('''
        SELECT t.relname, c.contype, c.conname, target.relname,
               ARRAY(SELECT a.attname FROM unnest(c.conkey) WITH ORDINALITY k(n, i)
                     JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.n
                     ORDER BY k.i),
               ARRAY(SELECT a.attname FROM unnest(c.confkey) WITH ORDINALITY k(n, i)
                     JOIN pg_attribute a ON a.attrelid = c.confrelid AND a.attnum = k.n
                     ORDER BY k.i)
        FROM pg_constraint c
        JOIN pg_class t ON t.oid = c.conrelid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        LEFT JOIN pg_class target ON target.oid = c.confrelid
        WHERE n.nspname = %s AND t.relkind IN ('r', 'p') AND c.contype IN ('p', 'f')
        ORDER BY t.relname, c.conname
    ''', (namespace,)).fetchall()
    for name, kind, constraint_name, target, columns, target_columns in constraints:
        entry = table_info[name]
        if kind == 'p':
            entry['primary_keys'] = columns
            for column in entry['columns']:
                column['is_primary_key'] = column['column_name'] in columns
        else:
            entry['foreign_keys'].extend({
                'column_name': source,
                'foreign_table': target,
                'foreign_column': destination,
                'constraint_name': constraint_name,
            } for source, destination in zip(columns, target_columns, strict=True))
    return table_info


def read_profiles(connection, namespace, table_info):
    profiles = {}
    for name, schema in table_info.items():
        table = sql.Identifier(namespace, name)
        row_count = connection.execute(sql.SQL('SELECT count(*) FROM {}').format(table)).fetchone()[0]
        profiles[name] = {
            'row_count': row_count,
            'columns': {
                column['column_name']: read_column_profile(
                    connection, table, column['column_name'], column['data_type'], row_count
                )
                for column in schema['columns']
            },
        }
    return profiles


def read_data(connection, namespace, table_info):
    data = {}
    with connection.cursor(row_factory=dict_row) as cursor:
        for name, schema in table_info.items():
            query = sql.SQL('SELECT * FROM {}').format(sql.Identifier(namespace, name))
            if schema['primary_keys']:
                keys = sql.SQL(', ').join(map(sql.Identifier, schema['primary_keys']))
                query += sql.SQL(' ORDER BY {}').format(keys)
            data[name] = cursor.execute(query).fetchall()
    return data


def encode_value(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bytes):
        return '\\x' + value.hex()
    raise TypeError(f'Unsupported PostgreSQL value type: {type(value).__name__}')


def export_dataset(admin, dataset, output_dir):
    namespace = schema_name(dataset)
    with restored_dataset(admin, dataset) as connection:
        table_info = read_table_info(connection, namespace)
        if not table_info:
            raise RuntimeError(f'{dataset}: no tables found')
        profiles = read_profiles(connection, namespace, table_info)
        data = read_data(connection, namespace, table_info)

    payload = {'schema_name': namespace, 'schema': table_info, 'profiles': profiles, 'data': data}
    output_dir.mkdir(parents=True, exist_ok=True)
    output = output_dir / f'{dataset}.json'
    with TemporaryDirectory(dir=output_dir) as staging:
        temporary = Path(staging) / output.name
        content = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False, default=encode_value)
        temporary.write_text(content + '\n', encoding='utf-8')
        temporary.replace(output)
    return output, sum(len(table['columns']) for table in profiles.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('datasets', nargs='*', metavar='DATASET',
                        help=f'One or more of {", ".join(SOURCES)}. Defaults to all four.')
    parser.add_argument('--output-dir', type=Path, default=ROOT / 'out' / 'preprocessed')
    args = parser.parse_args()
    datasets = dict.fromkeys(args.datasets or SOURCES)
    unknown = datasets.keys() - SOURCES.keys()
    if unknown:
        parser.error(f'Unknown dataset: {", ".join(sorted(unknown))}. Choose from {", ".join(SOURCES)}.')
    try:
        with psycopg.connect(dbname='postgres', autocommit=True, **CONNECTION) as admin:
            for dataset in datasets:
                output, columns = export_dataset(admin, dataset, args.output_dir)
                print(f'{dataset}: schema and {columns} column profiles -> {output}')
    except (OSError, RuntimeError, psycopg.Error) as error:
        parser.exit(1, f'{parser.prog}: {error}\n')


if __name__ == '__main__':
    main()
