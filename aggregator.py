import argparse
import os
import sys
import time
import tracemalloc

import pandas as pd

NUMERIC_COLUMNS = ["impressions", "clicks", "spend", "conversions"]
USE_COLUMNS = ["campaign_id"] + NUMERIC_COLUMNS
DEFAULT_CHUNK_SIZE = 500_000
BENCHMARK_CHUNK_SIZES = [50_000, 100_000, 500_000, 1_000_000]


def parse_arguments():
    """Defines and parses the command-line interface."""
    parser = argparse.ArgumentParser(
        description="Aggregate ad performance data by campaign from a large CSV."
    )
    parser.add_argument(
        "-i", "--input", required=True, help="Path to the input CSV file"
    )
    parser.add_argument(
        "-o", "--output", required=True, help="Path to the output directory"
    )
    parser.add_argument(
        "--chunk-size",
        type=int,
        default=DEFAULT_CHUNK_SIZE,
        help=f"Rows per read chunk (default: {DEFAULT_CHUNK_SIZE})",
    )
    parser.add_argument(
        "--benchmark",
        action="store_true",
        help="Time several chunk sizes instead of writing results",
    )
    parser.add_argument(
        "--engine",
        choices=["pandas", "duckdb"],
        default="duckdb",
        help="Aggregation engine to use (default: duckdb, recommended)",
    )
    return parser.parse_args()


def aggregate(input_path, chunk_size):
    """Reads the CSV in chunks and sums metrics per campaign.

    Each chunk is collapsed to one row per campaign before being stored, so
    memory stays proportional to the number of campaigns, not the file size.
    Returns (totals DataFrame indexed by campaign_id, count of skipped rows).
    """
    partials = []
    skipped_rows = 0

    reader = pd.read_csv(input_path, usecols=USE_COLUMNS, chunksize=chunk_size)
    for chunk in reader:
        rows_before = len(chunk)

        # Coerce numeric columns; malformed values become NaN and are dropped.
        for col in NUMERIC_COLUMNS:
            chunk[col] = pd.to_numeric(chunk[col], errors="coerce")
        chunk = chunk.dropna(subset=NUMERIC_COLUMNS)
        skipped_rows += rows_before - len(chunk)

        partials.append(chunk.groupby("campaign_id")[NUMERIC_COLUMNS].sum())

    if not partials:
        return pd.DataFrame(columns=NUMERIC_COLUMNS), skipped_rows

    totals = pd.concat(partials).groupby(level=0).sum()
    return totals, skipped_rows


def aggregate_duckdb(input_path):
    """Aggregates per campaign with a single DuckDB SQL query.

    DuckDB scans the CSV in parallel and out-of-core, so the full file is never
    materialized in Python. Returns (totals DataFrame indexed by campaign_id,
    count of skipped rows).
    """
    import duckdb

    query = """
        SELECT
            campaign_id,
            SUM(impressions) AS impressions,
            SUM(clicks)      AS clicks,
            SUM(spend)       AS spend,
            SUM(conversions) AS conversions
        FROM read_csv_auto(?, header = true, ignore_errors = true)
        GROUP BY campaign_id
    """
    totals = duckdb.execute(query, [input_path]).df()
    totals = totals.set_index("campaign_id")
    return totals, 0


def add_metrics(totals):
    """Adds CTR and CPA, then renames columns to the expected output names."""
    totals = totals.rename(
        columns={
            "impressions": "total_impressions",
            "clicks": "total_clicks",
            "spend": "total_spend",
            "conversions": "total_conversions",
        }
    )

    for col in ["total_impressions", "total_clicks", "total_conversions"]:
        totals[col] = totals[col].astype("int64")

    # .where(... != 0) yields NaN for zero denominators, keeping CTR/CPA null
    # instead of raising or producing inf.
    totals["CTR"] = (
        totals["total_clicks"]
        / totals["total_impressions"].where(totals["total_impressions"] != 0)
    )
    totals["CPA"] = (
        totals["total_spend"]
        / totals["total_conversions"].where(totals["total_conversions"] != 0)
    )

    return totals.reset_index()


def format_for_output(df):
    """Formats numeric columns to match the expected CSV precision."""
    out = pd.DataFrame()
    out["campaign_id"] = df["campaign_id"]
    out["total_impressions"] = df["total_impressions"]
    out["total_clicks"] = df["total_clicks"]
    out["total_spend"] = df["total_spend"].map(lambda v: f"{v:.2f}")
    out["total_conversions"] = df["total_conversions"]
    out["CTR"] = df["CTR"].map(lambda v: "" if pd.isna(v) else f"{v:.4f}")
    out["CPA"] = df["CPA"].map(lambda v: "" if pd.isna(v) else f"{v:.2f}")
    return out


def write_results(metrics, output_dir):
    """Writes the top-10 CTR and top-10 CPA result files."""
    os.makedirs(output_dir, exist_ok=True)

    top_ctr = metrics.sort_values("CTR", ascending=False).head(10)
    top_cpa = (
        metrics[metrics["total_conversions"] > 0]
        .sort_values("CPA", ascending=True)
        .head(10)
    )

    ctr_path = os.path.join(output_dir, "top10_ctr.csv")
    cpa_path = os.path.join(output_dir, "top10_cpa.csv")
    format_for_output(top_ctr).to_csv(ctr_path, index=False)
    format_for_output(top_cpa).to_csv(cpa_path, index=False)
    return ctr_path, cpa_path


def run_aggregation(input_path, chunk_size, engine="duckdb"):
    """Runs one aggregation pass, measuring elapsed time and peak memory."""
    tracemalloc.start()
    tracemalloc.reset_peak()
    start_time = time.time()

    if engine == "duckdb":
        totals, skipped_rows = aggregate_duckdb(input_path)
    else:
        totals, skipped_rows = aggregate(input_path, chunk_size)

    elapsed = time.time() - start_time
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return totals, skipped_rows, elapsed, peak


def run_benchmark(input_path):
    """Times the aggregation across several chunk sizes."""
    print(f"{'chunk_size':>12} {'time (s)':>10} {'peak (MB)':>12}")
    for chunk_size in BENCHMARK_CHUNK_SIZES:
        _, _, elapsed, peak = run_aggregation(input_path, chunk_size)
        print(f"{chunk_size:>12,} {elapsed:>10.2f} {peak / 1024 / 1024:>12.1f}")


def main():
    args = parse_arguments()

    if not os.path.isfile(args.input):
        print(f"Error: input file not found: {args.input}", file=sys.stderr)
        sys.exit(1)

    try:
        if args.benchmark:
            run_benchmark(args.input)
            return

        print(f"Aggregating: {args.input} (engine: {args.engine})")
        totals, skipped_rows, elapsed, peak = run_aggregation(
            args.input, args.chunk_size, args.engine
        )
    except (ValueError, pd.errors.ParserError) as exc:
        print(f"Error: failed to parse CSV: {exc}", file=sys.stderr)
        sys.exit(1)

    metrics = add_metrics(totals)
    ctr_path, cpa_path = write_results(metrics, args.output)

    print(f"Campaigns:    {len(metrics):,}")
    print(f"Skipped rows: {skipped_rows:,}")
    print(f"Time:         {elapsed:.2f}s")
    print(f"Peak memory:  {peak / 1024 / 1024:.1f} MB (Python allocations)")
    print(f"Output:       {ctr_path}")
    print(f"              {cpa_path}")


if __name__ == "__main__":
    main()
