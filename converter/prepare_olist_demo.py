"""Package real Kaggle Olist records as nested, cross-format demo inputs."""

import argparse
import csv
import io
import json
import random
import zipfile
from collections import defaultdict
from pathlib import Path

from openpyxl import Workbook

from engine.normalization_engine import normalize
from engine.sql_generator import generate_ddl, generate_dml
from main import get_parser


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=10000, help="Real orders per format (default 10000).")
    args = parser.parse_args()
    if args.rows < 1:
        parser.error("--rows must be positive")
    root = Path(__file__).resolve().parent
    archive = root.parent / "olist_source.zip"
    output = root / "demo_inputs" / f"olist_{args.rows}"
    output.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as source:
        def read(entity):
            with source.open(f"olist_{entity}_dataset.csv") as stream:
                return [{k: v if v != "" else None for k, v in row.items()}
                        for row in csv.DictReader(io.TextIOWrapper(stream, encoding="utf-8-sig"))]

        orders = read("orders")
        customers = {row["customer_id"]: row for row in read("customers")}
        products = {row["product_id"]: row for row in read("products")}
        sellers = {row["seller_id"]: row for row in read("sellers")}
        groups = {}
        for entity in ("order_items", "order_payments", "order_reviews"):
            groups[entity] = defaultdict(list)
            for row in read(entity):
                groups[entity][row["order_id"]].append(row)

    # Use fully linked orders so each demo exercises all six child relations.
    eligible = [row for row in orders if all(value is not None for value in row.values())
                and all(groups[entity][row["order_id"]] for entity in groups)]
    rng = random.Random(20261130)
    if args.rows > len(eligible):
        parser.error(f"Only {len(eligible)} fully linked orders are available; reduce --rows")
    selected = rng.sample(eligible, args.rows)
    report = {}
    for extension in ("csv", "json", "xlsx", "txt"):
        records = []
        for order in selected:
            key = order["order_id"]
            items = groups["order_items"][key]
            record = dict(order)
            record["id"] = record.pop("order_id")
            # Child rows link to the order via the normalizer's generated FK.
            record["customers"] = [customers[order["customer_id"]]]
            record["items"] = [{k: v for k, v in row.items() if k != "order_id"} for row in items]
            record["payments"] = [{k: v for k, v in row.items() if k != "order_id"}
                                  for row in groups["order_payments"][key]]
            record["reviews"] = [{k: v for k, v in row.items()
                                  if k not in {"order_id", "review_comment_title", "review_comment_message"}}
                                 for row in groups["order_reviews"][key]]
            record["products"] = [products[k] for k in sorted({item["product_id"] for item in items})]
            record["sellers"] = [sellers[k] for k in sorted({item["seller_id"] for item in items})]
            records.append(record)
        path = output / f"olist_orders.{extension}"
        headers = list(records[0])
        def cell(value):
            return json.dumps(value, ensure_ascii=False) if isinstance(value, list) else value
        if extension == "json":
            path.write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")
        elif extension == "csv":
            with path.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=headers)
                writer.writeheader()
                writer.writerows({k: cell(v) for k, v in row.items()} for row in records)
        elif extension == "xlsx":
            book = Workbook(write_only=True)
            sheet = book.create_sheet("Orders")
            sheet.append(headers)
            for row in records:
                sheet.append([cell(row[k]) for k in headers])
            book.save(path)
            book.close()
        else:
            with path.open("w", encoding="utf-8") as stream:
                for row in records:
                    for k, v in row.items():
                        stream.write(f"{k}: {cell(v) if v is not None else ''}\n")
                    stream.write("---\n")

        parsed = get_parser(path).parse(path)
        schema, data = normalize(f"olist_{extension}", parsed)
        assert len(parsed) == len(records)
        assert len(schema.tables) == 7
        assert all(not isinstance(v, (list, dict)) for rows in data.values() for row in rows for v in row.values())
        generate_ddl(schema)
        dml = generate_dml(schema, data)
        counts = {name: len(rows) for name, rows in data.items()}
        report[extension] = counts
        print(extension, counts)
        assert sum(len(values) for _, values in dml.values()) == sum(counts.values())
    (output / "record_counts.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
