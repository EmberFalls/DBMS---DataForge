from pathlib import Path

from engine.schema_inferencer import infer_table_schema
from models.column_schema import SqlType
from parsers.csv_parser import CsvParser
from parsers.json_parser import JsonParser

FIXTURES = Path(__file__).parent / "fixtures"


def test_mixed_type_column_falls_back_to_varchar():
    schema = infer_table_schema("t", CsvParser().parse(FIXTURES / "mixed_types.csv"))
    assert next(column for column in schema.columns if column.name == "age").sql_type == SqlType.VARCHAR


def test_union_scan_catches_key_present_in_only_one_record():
    schema = infer_table_schema("t", JsonParser().parse(FIXTURES / "heterogeneous_keys.json"))
    email = next(column for column in schema.columns if column.name == "email")
    assert email.nullable is True


def test_surrogate_primary_key_generated_when_missing():
    schema = infer_table_schema("people", CsvParser().parse(FIXTURES / "no_primary_key.csv"))
    assert schema.get_primary_key().name == "people_id"


def test_zero_one_values_remain_integers():
    schema = infer_table_schema("flags", [{"id": 1, "value": "0"}, {"id": 2, "value": "1"}])
    assert next(column for column in schema.columns if column.name == "value").sql_type == SqlType.INTEGER


def test_large_numeric_and_long_text_values_get_wide_mysql_types():
    schema = infer_table_schema("measurements", [
        {"id": 1, "large_count": "3000000000", "ratio": "12.340", "description": "x" * 300}
    ])
    columns = {column.name: column for column in schema.columns}

    assert columns["large_count"].sql_type == SqlType.BIGINT
    assert columns["ratio"].sql_type == SqlType.DECIMAL
    assert (columns["ratio"].decimal_precision, columns["ratio"].decimal_scale) == (5, 3)
    assert columns["description"].sql_type == SqlType.TEXT


def test_identifier_with_leading_zero_is_not_converted_to_integer():
    schema = infer_table_schema("contacts", [
        {"contact_id": "00127", "name": "Ada"},
        {"contact_id": "00128", "name": "Bo"},
    ])

    assert next(column for column in schema.columns if column.name == "contact_id").sql_type == SqlType.VARCHAR
