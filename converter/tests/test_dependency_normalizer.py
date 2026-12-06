import itertools

import pytest

from engine.dependency_normalizer import (
    NormalizationError,
    _candidate_keys,
    _minimal_cover,
    decompose_relation,
)
from models.column_schema import ColumnSchema, SqlType
from models.table_schema import TableSchema


def _schema(name, names, primary_key):
    columns = [
        ColumnSchema(
            column_name,
            SqlType.INTEGER if column_name in {"id", "student_id", "course_id"} else SqlType.VARCHAR,
            nullable=column_name not in primary_key,
            is_primary_key=column_name in primary_key,
        )
        for column_name in names
    ]
    return TableSchema(name=name, columns=columns, primary_key=tuple(primary_key))


def test_2nf_removes_partial_dependency_on_composite_candidate_key():
    relation = _schema("enrollment", ["student_id", "course_id", "student_name", "grade"],
                       ["student_id", "course_id"])
    rows = [
        {"student_id": 1, "course_id": 10, "student_name": "Ria", "grade": "A"},
        {"student_id": 1, "course_id": 20, "student_name": "Ria", "grade": "B"},
        {"student_id": 2, "course_id": 10, "student_name": "Sam", "grade": "A"},
    ]
    options = {
        "primary_key": ["student_id", "course_id"],
        "functional_dependencies": [
            {"determinant": ["student_id"], "dependent": ["student_name"]}
        ],
    }
    schemas, data, report = decompose_relation(relation, rows, options, "2NF")

    assert len(schemas) == 2
    assert {tuple(schema.get_primary_key_columns()) for schema in schemas} == {
        ("student_id",), ("student_id", "course_id")
    }
    assert any(set(column.name for column in schema.columns) == {"student_id", "student_name"}
               for schema in schemas)
    assert report[0]["steps"][0]["normal_form"] == "2NF"
    assert report[0]["reconstruction_check"]["status"] == "passed"
    assert sum(len(table_rows) for table_rows in data.values()) == 5


def test_3nf_synthesis_preserves_dependencies_and_reconstructs_rows():
    relation = _schema("people", ["person_id", "postal_code", "city"], ["person_id"])
    rows = [
        {"person_id": 1, "postal_code": "100", "city": "A"},
        {"person_id": 2, "postal_code": "100", "city": "A"},
        {"person_id": 3, "postal_code": "200", "city": "B"},
    ]
    options = {"functional_dependencies": [
        {"determinant": ["postal_code"], "dependent": ["city"]}
    ]}
    schemas, data, report = decompose_relation(relation, rows, options, "3NF")

    assert len(schemas) == 2
    assert any(set(column.name for column in schema.columns) == {"person_id", "postal_code"}
               for schema in schemas)
    assert any(set(column.name for column in schema.columns) == {"postal_code", "city"}
               for schema in schemas)
    assert report[0]["dependency_preservation"]["preserved"] is True
    assert report[0]["reconstruction_check"]["status"] == "passed"
    assert "people" in data


def test_bcnf_reports_dependency_that_is_not_preserved():
    relation = _schema("teaching", ["student", "course", "instructor"], ["student", "course"])
    rows = [
        {"student": "s1", "course": "c1", "instructor": "i1"},
        {"student": "s2", "course": "c1", "instructor": "i1"},
        {"student": "s1", "course": "c2", "instructor": "i2"},
    ]
    options = {"functional_dependencies": [
        {"determinant": ["instructor"], "dependent": ["course"]}
    ]}
    schemas, _, report = decompose_relation(relation, rows, options, "BCNF")

    assert len(schemas) == 2
    assert report[0]["dependency_preservation"]["preserved"] is False
    assert report[0]["dependency_preservation"]["not_preserved"]
    assert report[0]["reconstruction_check"]["status"] == "passed"


def test_4nf_requires_and_applies_a_consistent_declared_mvd():
    relation = _schema("student_facts", ["student_id", "hobby", "language"],
                       ["student_id", "hobby", "language"])
    rows = [
        {"student_id": 1, "hobby": hobby, "language": language}
        for hobby, language in itertools.product(("chess", "music"), ("en", "fr"))
    ]
    options = {"multivalued_dependencies": [
        {"determinant": ["student_id"], "dependent": ["hobby"]}
    ], "dependencies_complete": True, "multivalued_dependencies_complete": True}
    schemas, data, report = decompose_relation(relation, rows, options, "4NF")

    assert len(schemas) == 2
    assert {frozenset(column.name for column in schema.columns) for schema in schemas} == {
        frozenset({"student_id", "hobby"}), frozenset({"student_id", "language"})
    }
    assert report[0]["steps"][-1]["lossless_basis"].startswith("conditional on")
    assert sum(len(table_rows) for table_rows in data.values()) == 4
    assert report[0]["normal_form_claim"].startswith("conditional on")
    assert report[0]["normal_form_certification"]["certified"] is True


def test_4nf_rejects_mvd_contradicted_by_rows():
    relation = _schema("student_facts", ["student_id", "hobby", "language"],
                       ["student_id", "hobby", "language"])
    rows = [
        {"student_id": 1, "hobby": "chess", "language": "en"},
        {"student_id": 1, "hobby": "music", "language": "fr"},
    ]
    options = {"multivalued_dependencies": [
        {"determinant": ["student_id"], "dependent": ["hobby"]}
    ]}
    with pytest.raises(NormalizationError, match="MVD is contradicted"):
        decompose_relation(relation, rows, options, "4NF")


def test_5nf_applies_explicit_join_dependency_and_checks_instance_join():
    relation = _schema("supply", ["supplier", "part", "project"],
                       ["supplier", "part", "project"])
    rows = [
        {"supplier": supplier, "part": part, "project": project}
        for supplier, part, project in itertools.product(("s1", "s2"), ("p1", "p2"), ("j1", "j2"))
    ]
    options = {"join_dependencies": [{
        "projections": [["supplier", "part"], ["supplier", "project"], ["part", "project"]]
    }], "dependencies_complete": True, "multivalued_dependencies_complete": True,
        "join_dependencies_complete": True}
    schemas, _, report = decompose_relation(relation, rows, options, "5NF")

    assert len(schemas) == 3
    assert report[0]["steps"][-1]["normal_form"] == "5NF"
    assert report[0]["steps"][-1]["instance_reconstruction_check"] == "passed"
    assert report[0]["steps"][-1]["universal_validity_inferred_from_sample"] is False
    assert report[0]["normal_form_certification"]["certified"] is True


def test_4nf_rejects_decomposition_that_would_break_incoming_primary_key_reference():
    relation = _schema("student_facts", ["student_id", "hobby", "language"],
                       ["student_id", "hobby", "language"])
    rows = [
        {"student_id": 1, "hobby": hobby, "language": language}
        for hobby, language in itertools.product(("chess", "music"), ("en", "fr"))
    ]
    options = {
        "incoming_foreign_keys": True,
        "multivalued_dependencies": [
            {"determinant": ["student_id"], "dependent": ["hobby"]}
        ],
    }
    with pytest.raises(NormalizationError, match="another table references its primary key"):
        decompose_relation(relation, rows, options, "4NF")


def test_5nf_rejects_join_dependency_that_adds_spurious_tuples():
    relation = _schema("supply", ["supplier", "part", "project"],
                       ["supplier", "part", "project"])
    rows = [
        {"supplier": "s1", "part": "p1", "project": "j1"},
        {"supplier": "s1", "part": "p2", "project": "j2"},
        {"supplier": "s2", "part": "p1", "project": "j2"},
    ]
    options = {"join_dependencies": [{
        "projections": [["supplier", "part"], ["supplier", "project"], ["part", "project"]]
    }]}
    with pytest.raises(NormalizationError, match="does not reconstruct"):
        decompose_relation(relation, rows, options, "5NF")


def test_duplicate_complete_rows_are_not_silently_collapsed():
    relation = _schema("people", ["person_id", "city"], ["person_id"])
    rows = [
        {"person_id": 1, "city": "A"},
        {"person_id": 2, "city": "A"},
        {"person_id": 2, "city": "A"},
    ]
    with pytest.raises(NormalizationError, match="Duplicate complete source rows"):
        decompose_relation(relation, rows, {}, "3NF")


def test_declared_fd_that_disagrees_with_data_is_rejected():
    relation = _schema("people", ["person_id", "postal_code", "city"], ["person_id"])
    rows = [
        {"person_id": 1, "postal_code": "100", "city": "A"},
        {"person_id": 2, "postal_code": "100", "city": "B"},
    ]
    options = {"functional_dependencies": [
        {"determinant": ["postal_code"], "dependent": ["city"]}
    ]}
    with pytest.raises(NormalizationError, match="contradicted"):
        decompose_relation(relation, rows, options, "3NF")


def test_minimal_cover_removes_redundant_transitive_dependency():
    cover = _minimal_cover([
        (("a",), "b"),
        (("b",), "c"),
        (("a",), "c"),
    ])
    assert cover == [(('a',), 'b'), (('b',), 'c')]


def test_candidate_key_search_finds_composite_minimal_key():
    fds = [(("a", "b"), "c"), (("c",), "d")]
    assert _candidate_keys(("a", "b", "c", "d"), fds) == [("a", "b")]
