"""Restore the project's PostgreSQL dumps for preprocessing."""

from contextlib import contextmanager
import os
from pathlib import Path
import re
import shutil
import subprocess
import uuid

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
SOURCES = {
    'cmt_structured': 'rodi/cmt_structured/dump.sql',
    'sigkdd_renamed': 'rodi/sigkdd_renamed/dump.sql',
    'chinook': 'chinook/Chinook_PostgreSql.sql',
    'northwind': 'northwind/northwind.sql',
}
CONNECTION = {
    'host': os.environ.get('PGHOST', '127.0.0.1'),
    'port': os.environ.get('PGPORT', '55439'),
    'user': os.environ.get('PGUSER', 'eda'),
}


def schema_name(dataset):
    return dataset if SOURCES[dataset].startswith('rodi/') else 'public'


def read_dump(dataset):
    return (ROOT / 'datasets' / SOURCES[dataset]).read_text(encoding='utf-8-sig')


@contextmanager
def temporary_database(admin, prefix):
    database = f'{prefix}_{uuid.uuid4().hex}'
    identifier = sql.Identifier(database)
    admin.execute(sql.SQL('CREATE DATABASE {}').format(identifier))
    try:
        yield database
    finally:
        admin.execute(sql.SQL('DROP DATABASE {}').format(identifier))


def find_psql():
    executable = shutil.which('psql', path=os.environ.get('PG_BINDIR'))
    if executable is None:
        raise FileNotFoundError('psql not found. Add it to PATH or set PG_BINDIR to its directory.')
    return executable


def restore_dump(raw, database):
    # Drop only obsolete settings and Chinook commands that switch databases.
    cleaned = re.sub(
        r'^SET default_with_oids = false;[ \t]*$', '', raw, flags=re.M)
    cleaned = re.sub(
        r'^(?:DROP DATABASE IF EXISTS chinook;|CREATE DATABASE chinook;|\\c chinook;)[ \t]*$',
        '', cleaned, flags=re.M)
    return subprocess.run(
        [find_psql(), '-X', '-h', CONNECTION['host'], '-p', str(CONNECTION['port']),
         '-U', CONNECTION['user'], '-d', database, '-v', 'ON_ERROR_STOP=1',
         '--single-transaction', '--file', '-'],
        input=cleaned.encode('utf-8'), capture_output=True,
        env={**os.environ, 'PGCLIENTENCODING': 'UTF8'})


@contextmanager
def restored_dataset(admin, dataset):
    """Keep the restored database available throughout the consumer's run."""
    with temporary_database(admin, 'preprocess') as database:
        result = restore_dump(read_dump(dataset), database)
        if result.returncode:
            error = result.stderr.decode('utf-8', errors='replace').strip()
            raise RuntimeError(f'{dataset} import failed: {error}')
        with psycopg.connect(dbname=database, **CONNECTION) as connection:
            connection.execute('SET TRANSACTION READ ONLY')
            yield connection

