from engine.normalization_engine import normalize
from engine.schema_profiler import profile_schema


def test_profile_reports_full_input_or_explicit_truncation_and_observed_only_fds():
    schema, rows = normalize("people", [
        {"person_id": 1, "postal_code": "100", "city": "A"},
        {"person_id": 2, "postal_code": "100", "city": "A"},
        {"person_id": 3, "postal_code": "200", "city": "B"},
    ])

    full = profile_schema(schema, rows)["tables"][0]
    limited = profile_schema(schema, rows, max_rows=1)["tables"][0]

    assert full["profiled_row_count"] == 3
    assert full["profile_truncated"] is False
    assert any(
        suggestion["determinant"] == ["postal_code"]
        and suggestion["dependent"] == ["city"]
        and suggestion["observed_only"] is True
        for suggestion in full["observed_functional_dependency_suggestions"]
    )
    assert limited["profiled_row_count"] == 1
    assert limited["profile_truncated"] is True
