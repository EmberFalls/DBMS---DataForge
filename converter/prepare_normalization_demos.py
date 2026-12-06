"""Build a real Olist 2NF/3NF demo plus small explicit 4NF/5NF examples."""

import csv
import itertools
import json
from pathlib import Path

from openpyxl import Workbook


ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "demo_inputs" / "olist_10000" / "olist_orders.json"
OUTPUT = ROOT / "demo_inputs" / "normalization"

ORDER_FIELDS = ("order_status", "customer_id")
CUSTOMER_FIELDS = ("customer_city",)
PRODUCT_FIELDS = ("product_category_name",)
SELLER_FIELDS = ("seller_city",)
ITEM_FIELDS = ("price",)
HEADERS = (
    "order_id", "order_item_id", *ORDER_FIELDS, *CUSTOMER_FIELDS,
    "product_id", *PRODUCT_FIELDS, "seller_id", *SELLER_FIELDS, *ITEM_FIELDS,
)


def main() -> None:
    if not SOURCE.is_file():
        raise SystemExit(
            f"Missing source file: {SOURCE}\n"
            "Generate the existing Olist demo first with: python converter/prepare_olist_demo.py --rows 10000"
        )
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with SOURCE.open(encoding="utf-8") as source_file:
        orders = json.load(source_file)
    rows = flatten_orders(orders)
    validate_functional_dependencies(rows)

    for extension in ("csv", "json", "xlsx", "txt"):
        write_records(OUTPUT / f"olist_line_items.{extension}", rows, extension)
    for target in ("2NF", "3NF", "BCNF"):
        write_olist_config(OUTPUT / f"olist_{target.lower()}_config.json", f"olist_{target.lower()}", target)

    student_rows = student_fact_rows()
    (OUTPUT / "student_independent_facts.json").write_text(
        json.dumps(student_rows, indent=2), encoding="utf-8"
    )
    write_schema_config(
        OUTPUT / "student_4nf_config.json",
        "student_independent_facts",
        {
            "primary_key": ["student_id", "hobby", "language"],
            "normal_form": "4NF",
            "dependencies_complete": True,
            "functional_dependencies": [],
            "multivalued_dependencies": [
                {"determinant": ["student_id"], "dependent": ["hobby"]}
            ],
            "multivalued_dependencies_complete": True,
        },
    )

    supplier_rows = supplier_part_project_rows()
    (OUTPUT / "supplier_part_project.json").write_text(
        json.dumps(supplier_rows, indent=2), encoding="utf-8"
    )
    write_schema_config(
        OUTPUT / "supplier_5nf_config.json",
        "supplier_part_project",
        {
            "primary_key": ["supplier", "part", "project"],
            "normal_form": "5NF",
            "dependencies_complete": True,
            "functional_dependencies": [],
            "multivalued_dependencies": [],
            "multivalued_dependencies_complete": True,
            "join_dependencies": [{
                "projections": [
                    ["supplier", "part"],
                    ["supplier", "project"],
                    ["part", "project"],
                ]
            }],
            "join_dependencies_complete": True,
        },
    )

    counts = {
        "source_orders": len(orders),
        "olist_line_item_rows": len(rows),
        "student_4nf_rows": len(student_rows),
        "supplier_5nf_rows": len(supplier_rows),
    }
    (OUTPUT / "record_counts.json").write_text(json.dumps(counts, indent=2), encoding="utf-8")
    print(f"Wrote normalization demos to {OUTPUT}")
    print(json.dumps(counts, indent=2))


def flatten_orders(orders: list[dict]) -> list[dict[str, str]]:
    records = []
    for order_number, order in enumerate(orders, start=1):
        order_id = order.get("id")
        customers = order.get("customers", [])
        if len(customers) != 1:
            raise ValueError(f"Order {order_number} must have exactly one customer record")
        customer = customers[0]
        products = {item["product_id"]: item for item in order.get("products", [])}
        sellers = {item["seller_id"]: item for item in order.get("sellers", [])}
        items = order.get("items", [])
        if not order_id or not items:
            raise ValueError(f"Order {order_number} is missing an ID or order items")
        for item in items:
            product = products.get(item.get("product_id"))
            seller = sellers.get(item.get("seller_id"))
            if product is None or seller is None:
                raise ValueError(f"Order {order_id!r} contains an item without product/seller details")
            record = {
                "order_id": order_id,
                "order_item_id": item["order_item_id"],
                **{name: order.get(name) for name in ORDER_FIELDS},
                **{name: customer.get(name) for name in CUSTOMER_FIELDS},
                "product_id": item["product_id"],
                **{name: product.get(name) for name in PRODUCT_FIELDS},
                "seller_id": item["seller_id"],
                **{name: seller.get(name) for name in SELLER_FIELDS},
                **{name: item.get(name) for name in ITEM_FIELDS},
            }
            # Use the same explicit marker in all four encodings so XLSX/CSV/TXT
            # blanks do not turn into different SQL values than JSON nulls.
            records.append({name: "[missing]" if value is None or value == "" else str(value)
                            for name, value in record.items()})
    keys = [(row["order_id"], row["order_item_id"]) for row in records]
    if len(set(keys)) != len(keys):
        raise ValueError("The selected Olist rows do not have unique (order_id, order_item_id) keys")
    return records


def validate_functional_dependencies(rows: list[dict]) -> None:
    rules = [
        ("order_id", (*ORDER_FIELDS, *CUSTOMER_FIELDS)),
        ("customer_id", CUSTOMER_FIELDS),
        ("product_id", PRODUCT_FIELDS),
        ("seller_id", SELLER_FIELDS),
    ]
    for determinant, dependents in rules:
        observed = {}
        for row in rows:
            key = row[determinant]
            values = tuple(row[name] for name in dependents)
            if key in observed and observed[key] != values:
                raise ValueError(
                    f"Source sample contradicts declared demo dependency "
                    f"{determinant} -> {', '.join(dependents)}"
                )
            observed[key] = values


def write_records(path: Path, records: list[dict], extension: str) -> None:
    if extension == "json":
        path.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
    elif extension == "csv":
        with path.open("w", newline="", encoding="utf-8") as output:
            writer = csv.DictWriter(output, fieldnames=HEADERS)
            writer.writeheader()
            writer.writerows(records)
    elif extension == "xlsx":
        workbook = Workbook(write_only=True)
        sheet = workbook.create_sheet("Order line items")
        sheet.append(HEADERS)
        for row in records:
            sheet.append([row[name] for name in HEADERS])
        workbook.save(path)
        workbook.close()
    else:
        with path.open("w", encoding="utf-8", newline="\n") as output:
            for index, row in enumerate(records):
                if index:
                    output.write("\n---\n")
                for name in HEADERS:
                    output.write(f"{name}: {row[name]}\n")


def write_olist_config(path: Path, table_name: str, target: str) -> None:
    options = {
        "primary_key": ["order_id", "order_item_id"],
        "normal_form": target,
        "dependencies_complete": True,
        "functional_dependencies": [
            {"determinant": ["order_id"], "dependent": list(ORDER_FIELDS)},
            {"determinant": ["order_id"], "dependent": list(CUSTOMER_FIELDS)},
            {"determinant": ["customer_id"], "dependent": list(CUSTOMER_FIELDS)},
            {"determinant": ["product_id"], "dependent": list(PRODUCT_FIELDS)},
            {"determinant": ["seller_id"], "dependent": list(SELLER_FIELDS)},
        ],
    }
    write_schema_config(path, table_name, options)


def write_schema_config(path: Path, table_name: str, options: dict) -> None:
    path.write_text(json.dumps({"format_version": 1, "tables": {table_name: options}},
                               indent=2), encoding="utf-8")


def student_fact_rows() -> list[dict[str, str]]:
    facts = {
        "STU-101": (["chess", "cycling", "photography"], ["English", "Hindi"]),
        "STU-205": (["music", "trekking"], ["English", "French"]),
        "STU-310": (["coding", "gardening"], ["Hindi", "Marathi"]),
    }
    return [
        {"student_id": student_id, "hobby": hobby, "language": language}
        for student_id, (hobbies, languages) in facts.items()
        for hobby, language in itertools.product(hobbies, languages)
    ]


def supplier_part_project_rows() -> list[dict[str, str]]:
    return [
        {"supplier": supplier, "part": part, "project": project}
        for supplier, part, project in itertools.product(
            ("Supplier-A", "Supplier-B"),
            ("Part-Red", "Part-Blue"),
            ("Project-North", "Project-South"),
        )
    ]


if __name__ == "__main__":
    main()
