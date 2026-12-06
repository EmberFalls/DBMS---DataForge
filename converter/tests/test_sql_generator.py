from pathlib import Path

from engine.normalization_engine import normalize
from engine.sql_generator import generate_ddl, generate_dml
from parsers.csv_parser import CsvParser

FIXTURES = Path(__file__).parent / "fixtures"


def test_reserved_words_are_quoted_in_ddl():
    schema, _ = normalize("t", CsvParser().parse(FIXTURES / "reserved_words.csv"))
    combined = "\n".join(generate_ddl(schema))
    assert "`order`" in combined
    assert "`group`" in combined


def test_generated_dml_includes_values_for_surrogate_primary_key():
    schema, table_data = normalize("people", CsvParser().parse(FIXTURES / "no_primary_key.csv"))
    _, values = generate_dml(schema, table_data)["people"]
    assert values[0][0] == 1


def test_all_identifiers_are_quoted_and_backticks_escaped():
    from engine.sql_generator import quote_identifier

    assert quote_identifier("ordinary") == "`ordinary`"
    assert quote_identifier("a`b") == "`a``b`"


def test_mysql_dml_uses_mysql_placeholders_and_identifier_quotes():
    schema, table_data = normalize("order", CsvParser().parse(FIXTURES / "reserved_words.csv"))
    ddl = "\n".join(generate_ddl(schema))
    statement, _ = generate_dml(schema, table_data)["order"]
    assert "`order`" in ddl
    assert "%s" in statement
