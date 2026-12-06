"""Profile inferred schemas and suggest keys/dependencies from observed rows."""

from __future__ import annotations

from itertools import combinations

from models.column_schema import SqlType


def profile_schema(
    schema,
    table_data: dict[str, list[dict]],
    *,
    max_rows: int | None = None,
) -> dict:
    """Profile all rows by default; observed dependencies are suggestions only."""
    tables = []
    for table_name, table in schema.tables.items():
        rows = table_data.get(table_name, [])
        sample = rows if max_rows is None else rows[:max_rows]
        truncated = len(rows) > len(sample)
        columns = []
        for column in table.columns:
            values = [row.get(column.name) for row in sample]
            non_null = [value for value in values if value is not None]
            text_values = [str(value) for value in non_null]
            columns.append({
                "name": column.name,
                "mysql_type": _sql_type(column),
                "nullable": column.nullable,
                "null_count": len(values) - len(non_null),
                "distinct_values": len({_hashable(value) for value in non_null}),
                "max_text_characters": max(map(len, text_values), default=0),
                "max_utf8_bytes": max((len(value.encode("utf-8")) for value in text_values), default=0),
                "decimal_precision": column.decimal_precision,
                "decimal_scale": column.decimal_scale,
                "primary_key": column.name in table.get_primary_key_columns(),
                "foreign_key": column.is_foreign_key,
                "references": column.references,
            })
        candidates = _candidate_keys(table.columns, sample, table.get_primary_key_columns())
        dependencies = _observed_fds(table.columns, sample, table.get_primary_key_columns())
        tables.append({
            "name": table_name,
            "row_count": len(rows),
            "profiled_row_count": len(sample),
            "profile_truncated": truncated,
            "primary_key": list(table.get_primary_key_columns()),
            "candidate_key_suggestions": candidates,
            "candidate_key_search_limited": len(table.columns) > 14,
            "observed_functional_dependency_suggestions": dependencies,
            "columns": columns,
        })
    return {
        "format_version": 1,
        "dependency_warning": (
            "Observed uniqueness and dependencies describe these rows only; confirm them "
            "against business rules before normalization."
        ),
        "tables": tables,
    }


def _candidate_keys(columns, rows, declared_pk) -> list[list[str]]:
    names = [column.name for column in columns]
    if not rows or not names:
        return []
    candidates = []
    if len(names) > 24:
        # Search every possible single-column key, then bounded composites with the
        # declared key columns and the first sorted attributes.
        composite_names = list(dict.fromkeys([*declared_pk, *names[:14]]))
    else:
        composite_names = names
    max_width = 3 if len(names) <= 14 else 2
    for width in range(1, min(max_width, len(composite_names)) + 1):
        search_names = names if width == 1 else composite_names
        for subset in combinations(search_names, width):
            if any(set(key).issubset(subset) for key in candidates):
                continue
            if any(any(row.get(name) is None for name in subset) for row in rows):
                continue
            values = [tuple(_hashable(row.get(name)) for name in subset) for row in rows]
            if len(set(values)) == len(rows):
                candidates.append(list(subset))
                if len(candidates) >= 10:
                    return candidates
    return candidates


def _observed_fds(columns, rows, declared_pk) -> list[dict]:
    if len(rows) < 2:
        return []
    names = [column.name for column in columns if column.name not in declared_pk]
    determinants = names[:20]
    suggestions = []
    for width in (1, 2):
        if width == 2 and len(determinants) > 12:
            break
        for determinant in combinations(determinants, width):
            groups = {}
            valid = True
            for row in rows:
                key = tuple(_hashable(row.get(name)) for name in determinant)
                if any(value is None for value in key):
                    valid = False
                    break
                groups.setdefault(key, []).append(row)
            if not valid or len(groups) == len(rows):
                continue
            for dependent in names:
                if dependent in determinant:
                    continue
                if all(len({_hashable(row.get(dependent)) for row in group}) <= 1
                       for group in groups.values()):
                    suggestions.append({
                        "determinant": list(determinant),
                        "dependent": [dependent],
                        "observed_only": True,
                    })
                    if len(suggestions) >= 50:
                        return suggestions
    return suggestions


def _hashable(value):
    if isinstance(value, dict):
        return tuple(sorted((key, _hashable(item)) for key, item in value.items()))
    if isinstance(value, list):
        return tuple(_hashable(item) for item in value)
    return value


def _sql_type(column) -> str:
    if column.sql_type == SqlType.VARCHAR:
        return f"VARCHAR({column.varchar_length or 255})"
    return column.sql_type.value
