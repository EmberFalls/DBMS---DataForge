import pytest

from engine.normalization_engine import normalize
from engine.schema_config import load_schema_config
from engine.schema_planner import apply_schema_rules
from engine.sql_generator import generate_ddl


def _enrollment():
    return normalize("enrollment", [
        {"student_id": 1, "course_id": 10, "student_name": "Ari", "course_name": "DBMS", "grade": 9},
        {"student_id": 1, "course_id": 11, "student_name": "Ari", "course_name": "Networks", "grade": 8},
        {"student_id": 2, "course_id": 10, "student_name": "Bo", "course_name": "DBMS", "grade": 7},
    ])


def test_higher_normal_form_requires_confirmed_complete_dependencies():
    schema, rows = _enrollment()
    config = {"tables": {"enrollment": {"normal_form": "2NF"}}}

    with pytest.raises(ValueError, match="dependencies_complete=true"):
        apply_schema_rules(schema, rows, config)


def test_planner_applies_3nf_constraints_and_retains_original_key_table():
    schema, rows = _enrollment()
    config = {"tables": {"enrollment": {
        "primary_key": ["student_id", "course_id"],
        "normal_form": "3NF",
        "dependencies_complete": True,
        "functional_dependencies": [
            {"determinant": ["student_id"], "dependent": ["student_name"]},
            {"determinant": ["course_id"], "dependent": ["course_name"]},
        ],
        "unique": [["student_id", "course_id"]],
        "not_null": ["student_id", "course_id"],
        "checks": [{"column": "grade", "operator": ">=", "value": 0}],
        "indexes": [{"name": "idx_enrollment_course", "columns": ["course_id"]}],
    }}}

    schema, rows = apply_schema_rules(schema, rows, config)
    assert "enrollment" in schema.tables
    assert len(schema.tables) >= 3
    assert schema.tables["enrollment"].get_primary_key_columns() == ("student_id", "course_id")
    ddl = "\n".join(generate_ddl(schema))
    assert "idx_enrollment_course" in ddl
    assert "CHECK (`grade` >= 0)" in ddl
    assert schema.normalization_report[-1]["reconstruction_check"]["status"] == "passed"


def test_schema_config_rejects_unknown_keys(monkeypatch):
    from pathlib import Path

    monkeypatch.setattr(
        Path,
        "read_text",
        lambda self, encoding=None: '{"tables":{"t":{"guess_dependencies":true}}}',
    )

    with pytest.raises(ValueError, match="Unknown configuration key"):
        load_schema_config(Path("schema.json"))


def test_schema_config_rejects_duplicate_json_keys(monkeypatch):
    from pathlib import Path

    monkeypatch.setattr(
        Path,
        "read_text",
        lambda self, encoding=None: '{"format_version":1,"format_version":1}',
    )

    with pytest.raises(ValueError, match="Duplicate JSON key"):
        load_schema_config(Path("schema.json"))
