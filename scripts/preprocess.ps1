$ErrorActionPreference = 'Stop'

$repo = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repo '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Create .venv with python -m venv .venv and install requirements.txt first.'
}

$runtime = Join-Path $repo '.eda_runtime'
$bin = Join-Path $runtime 'pgsql\bin'
$cluster = Join-Path $runtime 'pipeline_pgdata'
$pgCtl = Join-Path $bin 'pg_ctl.exe'
$pgIsReady = Join-Path $bin 'pg_isready.exe'
$useLocal = (!$env:PGHOST -or $env:PGHOST -eq '127.0.0.1') -and
            (!$env:PGPORT -or $env:PGPORT -eq '55439')

$previousBin = $env:PG_BINDIR
try {
    if (!$env:PG_BINDIR -and (Test-Path -LiteralPath (Join-Path $bin 'psql.exe'))) {
        $env:PG_BINDIR = $bin
    }
    if ($useLocal -and $args -notcontains '--help' -and $args -notcontains '-h' -and
        (Test-Path -LiteralPath (Join-Path $cluster 'PG_VERSION')) -and
        (Test-Path -LiteralPath $pgCtl) -and (Test-Path -LiteralPath $pgIsReady)) {
        & $pgIsReady -h 127.0.0.1 -p 55439 -U eda -d postgres -q
        if ($LASTEXITCODE -ne 0) {
            & $pgCtl -D $cluster -l (Join-Path $runtime 'pipeline_postgres.log') -o '-p 55439 -h 127.0.0.1' -w start
            if ($LASTEXITCODE -ne 0) { throw 'Could not start the local PostgreSQL server.' }
        }
    }

    & $python (Join-Path $PSScriptRoot 'preprocess.py') @args
    exit $LASTEXITCODE
} finally {
    $env:PG_BINDIR = $previousBin
}
