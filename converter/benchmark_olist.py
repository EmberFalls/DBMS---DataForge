"""Benchmark existing Olist files, optionally verify and remove MySQL test tables."""

import argparse
import getpass
import json
import os
import statistics
import time
from pathlib import Path
from uuid import uuid4

from engine.normalization_engine import normalize
from engine.sql_generator import generate_ddl, generate_dml, quote_identifier
from main import get_parser


def run(path, prefix, config):
    started = time.perf_counter()
    records = get_parser(path).parse(path)
    parsed = time.perf_counter()
    schema, data = normalize(prefix, records)
    normalized = time.perf_counter()
    ddl, dml = generate_ddl(schema), generate_dml(schema, data)
    compiled = time.perf_counter()
    result = dict(format=path.suffix[1:], input_rows=len(records),
                  output_rows=sum(len(rows) for rows in data.values()),
                  parse_s=parsed-started, normalize_s=normalized-parsed,
                  sql_s=compiled-normalized, mysql_s=None)
    if config:
        import mysql.connector

        created = []
        connection = mysql.connector.connect(**config)
        cursor = connection.cursor()
        try:
            for name, statement in zip(schema.tables, ddl):
                cursor.execute(statement)  # No IF NOT EXISTS: never reuse an existing table.
                created.append(name)
            for statement, rows in dml.values():
                cursor.executemany(statement, rows)
            connection.commit()
            loaded = time.perf_counter()
            result["mysql_s"] = loaded - compiled
            for name, rows in data.items():
                cursor.execute(f"SELECT COUNT(*) FROM {quote_identifier(name)}")
                actual = cursor.fetchone()[0]
                if actual != len(rows):
                    raise RuntimeError(f"Row count mismatch in {name}: {actual} != {len(rows)}")
            print(f"  Verified {len(created)} tables / {result['output_rows']:,} output rows.", flush=True)
        except Exception:
            connection.rollback()
            raise
        finally:
            try:
                # Children precede parents; only exact names successfully created above are dropped.
                for name in reversed(created):
                    cursor.execute(f"DROP TABLE {quote_identifier(name)}")
                connection.commit()
                print(f"  Removed {len(created)} benchmark tables.", flush=True)
            finally:
                cursor.close()
                connection.close()
    else:
        loaded = compiled
    result["total_s"] = loaded - started
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path,
                        default=Path(__file__).parent / "demo_inputs" / "olist_10000")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--mysql", action="store_true")
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=3306)
    parser.add_argument("--user", default="root")
    parser.add_argument("--database", default="dataforge")
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    paths = [args.input_dir / f"olist_orders.{ext}" for ext in ("csv", "json", "xlsx", "txt")]
    for path in paths:
        if not path.is_file():
            parser.error(f"Missing input: {path}")
    config = None
    if args.mysql:
        password = os.environ.get("MYSQL_PASSWORD")
        if password is None:
            password = getpass.getpass("MySQL password: ")
        config = dict(host=args.host, port=args.port, user=args.user,
                      password=password, database=args.database)
    run_id = uuid4().hex[:12]
    results = []
    print("Times exclude row-count verification and cleanup; include MySQL connect/create/insert/commit when enabled.", flush=True)
    for path in paths:
        samples = []
        for repeat in range(args.repeats):
            print(f"{path.suffix[1:].upper()} repeat {repeat+1}/{args.repeats}", flush=True)
            sample = run(path, f"dfbench_{run_id}_{path.suffix[1:]}_{repeat}", config)
            samples.append(sample)
            results.append(sample)
        elapsed = statistics.mean(s["total_s"] for s in samples)
        print(f"MEAN {path.suffix[1:].upper()}: {elapsed:.3f}s | "
              f"{samples[0]['input_rows']/elapsed:,.0f} input orders/s | "
              f"{samples[0]['output_rows']/elapsed:,.0f} output rows/s", flush=True)
    output = Path(__file__).parent / ".benchmark-output"
    output.mkdir(exist_ok=True)
    report = output / f"olist_{run_id}.json"
    report.write_text(json.dumps(dict(mysql=bool(config), repeats=args.repeats,
                                     input_dir=str(args.input_dir.resolve()), results=results), indent=2),
                      encoding="utf-8")
    print(f"Raw results saved to {report.resolve()}")


if __name__ == "__main__":
    main()
