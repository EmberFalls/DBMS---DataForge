"""Exercise every input format through MySQL statement generation."""

from pathlib import Path
from uuid import uuid4

import pytest
from openpyxl import Workbook

from engine.normalization_engine import normalize
from engine.sql_generator import generate_ddl, generate_dml
from main import get_parser

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize(
    ("filename", "expected_rows", "expected_children"),
    [
        ("no_primary_key.csv", 2, 0),
        ("nested_orders.json", 2, 3),
        ("key_value_records.txt", 2, 2),
    ],
)
def test_file_to_mysql_statements(filename, expected_rows, expected_children):
    path = FIXTURES / filename
    _check_pipeline(path, expected_rows, expected_children)


def test_excel_to_mysql_statements():
    output_dir = Path(__file__).parent / ".test-output"
    output_dir.mkdir(exist_ok=True)
    path = output_dir / f"input_{uuid4().hex}.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["id", "name", "orders"])
    sheet.append([101, "Rohan", '[{"item":"Laptop","qty":1}]'])
    sheet.append([102, "Anita", '[{"item":"Mouse","qty":2},{"item":"Pen","qty":5}]'])
    try:
        workbook.save(path)
        _check_pipeline(path, expected_rows=2, expected_children=3)
    finally:
        workbook.close()
        path.unlink(missing_ok=True)


def _check_pipeline(path: Path, expected_rows: int, expected_children: int) -> None:
    records = get_parser(path).parse(path)
    assert len(records) == expected_rows
    schema, table_data = normalize("students", records)
    ddl = generate_ddl(schema)
    dml = generate_dml(schema, table_data)

    assert "CREATE TABLE `students`" in ddl[0]
    assert len(dml["students"][1]) == expected_rows
    assert dml["students"][0].count("%s") == len(schema.tables["students"].columns)

    if expected_children:
        assert "students_orders" in schema.tables or "students_tags" in schema.tables
        child_name = next(name for name in schema.tables if name != "students")
        assert len(dml[child_name][1]) == expected_children
        assert "FOREIGN KEY" in "\n".join(ddl[1:])
