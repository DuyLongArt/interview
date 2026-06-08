# Ad Performance Aggregator

A CLI tool that processes a large (~1 GB) advertising CSV and outputs per-campaign analytics:

- **`top10_ctr.csv`** — top 10 campaigns by CTR (highest first).
- **`top10_cpa.csv`** — top 10 campaigns by CPA (lowest first; zero-conversion campaigns excluded).

The data has ~26.8M rows but only 50 campaigns, so the file is streamed and only a tiny
per-campaign accumulator is kept in memory.

## Metrics (per `campaign_id`)

- `total_impressions`, `total_clicks`, `total_spend`, `total_conversions` (sums)
- `CTR = total_clicks / total_impressions` (4 decimals)
- `CPA = total_spend / total_conversions` (2 decimals; `null` when conversions = 0)

## Setup

```bash
pip install -r requirements.txt   # duckdb (default engine) + pandas (fallback)
```

Requires Python 3.9+.

## Usage

```bash
python aggregator.py --input ad_data.csv --output results/
```

`--output` is a directory (created if missing). Options:

| Flag | Default | Description |
|------|---------|-------------|
| `-i`, `--input` | (required) | Input CSV path |
| `-o`, `--output` | (required) | Output directory |
| `--engine` | `duckdb` | `duckdb` (recommended) or `pandas` |
| `--chunk-size` | `500000` | Rows per chunk (pandas only) |
| `--benchmark` | off | Time several chunk sizes instead of writing results |

## Performance (~1 GB, 26.8M rows; peak RSS via `/usr/bin/time -l`)

| Engine | Time | Peak RSS |
|--------|------|----------|
| pandas (chunk 500k) | ~7.9 s | ~560 MB |
| **duckdb (recommended)** | **~0.8 s** | **~335 MB** |

the python cli using duck
python aggregator.py --input ad_data.csv --output results/ --engine=duckdb

DuckDB is ~10× faster and ~half the memory (multi-threaded, native execution),
with byte-identical output — hence the default.

