from pathlib import Path
from uuid import uuid4

import pytest
from openpyxl import Workbook

from parsers.csv_parser import CsvParser
from parsers.excel_parser import ExcelParser
from parsers.json_parser import JsonParser
from parsers.text_parser import TextParser

FIXTURES = Path(__file__).parent / "fixtures"


def test_csv_parser_reads_rows_as_dicts():
    records = CsvParser().parse(FIXTURES / "mixed_types.csv")
    assert records == [{"id": "1", "age": "25"}, {"id": "2", "age": "thirty"}]


def test_tsv_parser_decodes_nested_json_cells():
    path = _write_temp("tsv", "id\titems\n1\t[{\"sku\":\"A\"}]\n")
    try:
        assert CsvParser().parse(path) == [{"id": "1", "items": [{"sku": "A"}]}]
    finally:
        path.unlink(missing_ok=True)


def test_json_parser_returns_list_of_dicts():
    records = JsonParser().parse(FIXTURES / "heterogeneous_keys.json")
    assert len(records) == 2
    assert records[1]["email"] == "anita@example.com"


def test_text_parser_separates_records_and_decodes_arrays():
    records = TextParser().parse(FIXTURES / "key_value_records.txt")
    assert records == [
        {"name": "Rohan", "active": "true"},
        {"name": "Anita", "tags": ["mentor", "speaker"]},
    ]


def test_csv_parser_skips_blank_rows_and_preserves_missing_values():
    path = _write_temp("csv", "id,name\n1,Ada\n\n2,\n")
    try:
        assert CsvParser().parse(path) == [
            {"id": "1", "name": "Ada"},
            {"id": "2", "name": ""},
        ]
    finally:
        path.unlink(missing_ok=True)


@pytest.mark.parametrize("content", ["id,name\n1,Ada,extra\n", "id,id\n1,2\n", ",name\n1,Ada\n"])
def test_csv_parser_rejects_ambiguous_or_unmatched_fields(content):
    path = _write_temp("csv", content)
    try:
        with pytest.raises(ValueError):
            CsvParser().parse(path)
    finally:
        path.unlink(missing_ok=True)


def test_json_parser_rejects_duplicate_object_keys_and_non_object_rows():
    path = _write_temp("json", '{"id": 1, "id": 2}')
    try:
        with pytest.raises(ValueError, match="duplicate key"):
            JsonParser().parse(path)

        path.write_text('[{"id": 1}, 2]', encoding="utf-8")
        with pytest.raises(ValueError, match="record 2"):
            JsonParser().parse(path)
    finally:
        path.unlink(missing_ok=True)


def test_text_parser_rejects_unparsed_lines_and_duplicate_keys():
    path = _write_temp("txt", "name: Ada\nthis is not key-value data\n")
    try:
        with pytest.raises(ValueError, match="line 2"):
            TextParser().parse(path)

        path.write_text("name: Ada\nname: Grace\n", encoding="utf-8")
        with pytest.raises(ValueError, match="repeats key"):
            TextParser().parse(path)
    finally:
        path.unlink(missing_ok=True)


def test_excel_parser_requires_explicit_handling_of_multiple_sheets():
    path = _temp_path("xlsx")
    workbook = Workbook()
    first = workbook.active
    first.title = "Customers"
    first.append(["id", "name"])
    first.append([1, "Ada"])
    second = workbook.create_sheet("Orders")
    second.append(["order_id", "customer_id"])
    second.append([11, 1])
    workbook.create_sheet("Empty")
    try:
        workbook.save(path)
        workbook.close()

        parser = ExcelParser()
        all_sheets = parser.parse_all_sheets(path)
        assert all_sheets == {
            "Customers": [{"id": 1, "name": "Ada"}],
            "Orders": [{"order_id": 11, "customer_id": 1}],
            "Empty": [],
        }
        with pytest.raises(ValueError, match="multiple non-empty worksheets"):
            parser.parse(path)
    finally:
        workbook.close()
        path.unlink(missing_ok=True)


def _temp_path(suffix: str) -> Path:
    output_dir = Path(__file__).parent / ".test-output"
    output_dir.mkdir(exist_ok=True)
    return output_dir / f"parser_{uuid4().hex}.{suffix}"


def _write_temp(suffix: str, content: str) -> Path:
    path = _temp_path(suffix)
    path.write_text(content, encoding="utf-8")
    return path
