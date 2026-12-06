"""Repeatable DataForge throughput benchmark for supported input formats."""

import argparse
import csv
import getpass
import json
import os
import statistics
import time
from pathlib import Path
from uuid import uuid4

from openpyxl import Workbook

from database.db_loader import load_mysql
from engine.normalization_engine import normalize
from engine.sql_generator import generate_ddl, generate_dml
from main import get_parser

FORMATS = ("csv", "json", "xlsx", "txt")


def make_input(path: Path, rows: int) -> None:
    """Write the same flat id/name/amount records in each format."""
    values = ((i, f"Person {i}", round(i * 1.25, 2)) for i in range(1, rows + 1))
    if path.suffix == ".csv":
        with path.open("w", encoding="utf-8", newline="") as output:
            writer = csv.writer(output)
            writer.writerow(("id", "name", "amount"))
            writer.writerows(values)
    elif path.suffix == ".json":
        with path.open("w", encoding="utf-8") as output:
            json.dump([{"id": i, "name": name, "amount": amount}
                       for i, name, amount in values], output)
    elif path.suffix == ".xlsx":
        workbook = Workbook(write_only=True)
        sheet = workbook.create_sheet("Records")
        sheet.append(("id", "name", "amount"))
        for row in values:
            sheet.append(row)
        workbook.save(path)
        workbook.close()
    elif path.suffix == ".txt":
        with path.open("w", encoding="utf-8") as output:
            for i, name, amount in values:
                output.write(f"id: {i}\nname: {name}\namount: {amount}\n\n")


def measure(path: Path, table_name: str, mysql_config: dict | None) -> dict:
    start = time.perf_counter()
    records = get_parser(path).parse(path)
    parsed = time.perf_counter()
    schema, table_data = normalize(table_name, records)
    normalized = time.perf_counter()
    ddl = generate_ddl(schema)
    dml = generate_dml(schema, table_data)
    compiled = time.perf_counter()
    if mysql_config:
        result = load_mysql(schema, table_data, **mysql_config)
        if not result.verified:
            raise RuntimeError("Benchmark MySQL row-count verification failed")
    finished = time.perf_counter()
    count = len(records)
    return {
        "rows": count,
        "parse_s": parsed - start,
        "normalize_s": normalized - parsed,
        "sql_s": compiled - normalized,
        "mysql_s": finished - compiled if mysql_config else None,
        "total_s": finished - start,
        "rows_per_s": count / (finished - start),
        "table": table_name if mysql_config else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark DataForge conversion throughput.")
    parser.add_argument("--rows", type=int, default=1000)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--formats", nargs="+", choices=FORMATS, default=list(FORMATS))
    parser.add_argument("--mysql", action="store_true", help="Also create and populate MySQL tables.")
    parser.add_argument("--database", default="dataforge")
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=3306)
    parser.add_argument("--user", default="root")
    args = parser.parse_args()
    if args.rows < 1 or args.repeats < 1:
        parser.error("--rows and --repeats must be positive")

    mysql_config = None
    if args.mysql:
        mysql_config = dict(host=args.host, port=args.port, user=args.user,
                            password=os.environ.get("MYSQL_PASSWORD") or getpass.getpass("MySQL password: "),
                            database=args.database)

    output_dir = Path(__file__).parent / ".benchmark-output"
    output_dir.mkdir(exist_ok=True)
    run_id = uuid4().hex[:8]
    print(f"Rows per file: {args.rows}; repeats: {args.repeats}; MySQL: {args.mysql}")
    print("Timing excludes synthetic input generation. MySQL tables are left in place when enabled.")
    for format_name in args.formats:
        path = output_dir / f"benchmark_{run_id}.{format_name}"
        try:
            make_input(path, args.rows)
            results = []
            for repeat in range(1, args.repeats + 1):
                table = f"bench_{format_name}_{run_id}_{repeat}"
                results.append(measure(path, table, mysql_config))
            mean_total = statistics.mean(result["total_s"] for result in results)
            mean_rate = args.rows / mean_total
            print(f"{format_name.upper():4} total={mean_total:.3f}s  throughput={mean_rate:,.0f} rows/s  "
                  f"parse={statistics.mean(r['parse_s'] for r in results):.3f}s  "
                  f"normalize={statistics.mean(r['normalize_s'] for r in results):.3f}s  "
                  f"sql={statistics.mean(r['sql_s'] for r in results):.3f}s")
            if mysql_config:
                print("     MySQL tables: " + ", ".join(result["table"] for result in results))
        finally:
            path.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
