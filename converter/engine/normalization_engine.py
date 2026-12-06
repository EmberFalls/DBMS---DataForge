"""Convert nested records into related, first-normal-form-oriented tables."""

from __future__ import annotations

from hashlib import sha1
import re
from typing import Any

from engine.schema_inferencer import infer_table_schema
from models.column_schema import ColumnSchema, ForeignKeyConstraint, SqlType
from models.relational_schema import RelationalSchema
from models.table_schema import TableSchema


def normalize(
    table_name: str,
    records: list[dict],
    *,
    primary_keys: dict[str, list[str] | tuple[str, ...]] | None = None,
) -> tuple[RelationalSchema, dict[str, list[dict]]]:
    """Recursively flatten objects and materialize each array as a child table.

    Array element order is retained in a generated position column. Source duplicates
    remain distinct; generated surrogate IDs identify records when natural keys are
    absent, incomplete, or duplicated.
    """
    if not records or not all(isinstance(record, dict) for record in records):
        raise ValueError("Input must contain at least one record, and every record must be an object")

    schema = RelationalSchema()
    table_data: dict[str, list[dict]] = {}
    key_config = primary_keys or {}

    def build_entity(
        entity_name: str,
        source_records: list[dict],
        parent_relation: tuple[str, tuple[str, ...], tuple[str, ...], tuple[str, ...]] | None = None,
    ) -> None:
        flattened_records = []
        array_records = []
        for record in source_records:
            flat, arrays = _flatten_record(record)
            flattened_records.append(flat)
            array_records.append(arrays)

        configured_pk = tuple(key_config.get(entity_name, ()))
        schema_for_table = infer_table_schema(entity_name, flattened_records)
        if configured_pk:
            _set_declared_primary_key(schema_for_table, flattened_records, configured_pk, entity_name)

        foreign_key_names: tuple[str, ...] = ()
        parent_columns: tuple[str, ...] = ()
        if parent_relation:
            parent_name, parent_columns, requested_names, temporary_names = parent_relation
            # Replace temporary key-carrying fields with collision-safe FK names.
            for flat in flattened_records:
                for foreign_col, temporary in zip(requested_names, temporary_names):
                    # Child rows carry the corresponding parent key from the
                    # array-flattening step. Child row indexes cannot be used to
                    # look up parent rows because one parent may have many children.
                    flat[foreign_col] = flat.pop(temporary)
            foreign_key_names = tuple(requested_names)
            schema_for_table = infer_table_schema(entity_name, flattened_records)
            if configured_pk:
                _set_declared_primary_key(schema_for_table, flattened_records, configured_pk, entity_name)

        primary_key = schema_for_table.get_primary_key_columns()
        if not primary_key:
            raise ValueError(f"Could not assign a primary key to table {entity_name!r}")
        rows = [dict(record) for record in flattened_records]
        _ensure_primary_key_values(schema_for_table, rows, primary_key)

        if parent_relation:
            parent_schema = schema.tables[parent_relation[0]]
            parent_key_columns = parent_relation[1]
            child_columns = {column.name: column for column in schema_for_table.columns}
            for parent_col, foreign_col in zip(parent_key_columns, foreign_key_names):
                parent_column = next(column for column in parent_schema.columns if column.name == parent_col)
                child_column = child_columns[foreign_col]
                child_column.sql_type = parent_column.sql_type
                child_column.varchar_length = parent_column.varchar_length
                child_column.decimal_precision = parent_column.decimal_precision
                child_column.decimal_scale = parent_column.decimal_scale
                child_column.nullable = False
                child_column.is_foreign_key = True
                child_column.references = f"{parent_relation[0]}({parent_col})"
            schema_for_table.foreign_keys.append(ForeignKeyConstraint(
                name=f"fk_{entity_name}_{parent_relation[0]}",
                columns=foreign_key_names,
                referenced_table=parent_relation[0],
                referenced_columns=parent_key_columns,
            ))

        if entity_name in schema.tables:
            raise ValueError(f"Nested fields generate a duplicate table name: {entity_name!r}")
        schema.add_table(schema_for_table)
        table_data[entity_name] = rows

        array_fields = sorted({field for arrays in array_records for field in arrays})
        for field_name in array_fields:
            child_table_name = _child_table_name(entity_name, field_name)
            child_source_fields = set()
            for arrays in array_records:
                for element in arrays.get(field_name, []):
                    if isinstance(element, dict):
                        child_flat, child_arrays = _flatten_record(element)
                        child_source_fields.update(child_flat)
                        child_source_fields.update(child_arrays)
            used_child_names = set(child_source_fields)
            position_name = _available_name("__df_array_position", used_child_names)
            temporary_names = tuple(
                _available_name(f"__df_parent_key_{index}", used_child_names)
                for index in range(len(primary_key))
            )
            foreign_key_names = tuple(
                _available_name(_foreign_key_name(entity_name, key), used_child_names)
                for key in primary_key
            )
            child_records = []
            for record_index, arrays in enumerate(array_records):
                values = arrays.get(field_name, [])
                if values is None:
                    continue
                items = values if isinstance(values, list) else [values]
                parent_row = rows[record_index]
                for position, item in enumerate(items):
                    child = dict(item) if isinstance(item, dict) else {"value": item}
                    child[position_name] = position
                    # Temporary, collision-free FK names are replaced after child fields
                    # have been profiled, while preserving the selected parent values.
                    for parent_col, temporary in zip(primary_key, temporary_names):
                        child[temporary] = parent_row[parent_col]
                    child_records.append(child)
            if child_records:
                build_entity(
                    child_table_name,
                    child_records,
                    (entity_name, primary_key, foreign_key_names, temporary_names),
                )

    build_entity(table_name, records)
    schema.normalization_report.append({
        "source_table": table_name,
        "target_form": "1NF",
        "result_tables": list(schema.tables),
        "method": "recursive object flattening and array-to-child-table decomposition",
        "verification": "source row and array element counts are preserved by construction",
        "notes": ["Higher normal forms require confirmed dependency declarations."],
    })
    return schema, table_data


def _flatten_record(record: dict[str, Any], prefix: str = "") -> tuple[dict, dict]:
    flat = {}
    arrays = {}
    for name, value in record.items():
        key = f"{prefix}_{name}" if prefix else str(name)
        if isinstance(value, dict):
            nested_flat, nested_arrays = _flatten_record(value, key)
            flat.update(nested_flat)
            arrays.update(nested_arrays)
        elif isinstance(value, list):
            arrays[key] = value
        else:
            flat[key] = value
    return flat, arrays


def _set_declared_primary_key(
    table: TableSchema,
    rows: list[dict],
    key_columns: tuple[str, ...],
    table_name: str,
) -> None:
    if not key_columns:
        return
    existing = {column.name for column in table.columns}
    missing = [name for name in key_columns if name not in existing]
    if missing:
        raise ValueError(f"Configured primary key for {table_name!r} has missing/non-scalar columns: {missing}")
    # If inference inserted a synthetic key, drop it before applying the declared key.
    row_names = {name for row in rows for name in row}
    table.columns = [
        column for column in table.columns
        if not (column.is_primary_key and column.name not in row_names)
    ]
    values = [tuple(row.get(name) for name in key_columns) for row in rows]
    if any(any(value is None or value == "" for value in key) for key in values):
        raise ValueError(f"Configured primary key for {table_name!r} contains a missing value")
    try:
        if len(set(values)) != len(values):
            raise ValueError(f"Configured primary key for {table_name!r} is not unique in the input")
    except TypeError as error:
        raise ValueError(f"Configured primary key for {table_name!r} must contain scalar values") from error
    for column in table.columns:
        column.is_primary_key = column.name in key_columns
        if column.is_primary_key:
            column.nullable = False
    table.primary_key = key_columns
    table.candidate_keys = [key_columns]


def _ensure_primary_key_values(table: TableSchema, rows: list[dict], primary_key: tuple[str, ...]) -> None:
    if len(primary_key) == 1:
        key = primary_key[0]
        if all(key not in row for row in rows):
            for index, row in enumerate(rows, start=1):
                row[key] = index
    # A natural key selected by the inferencer is valid only if every value is present
    # and unique. Otherwise replace it with an explicit surrogate while retaining source data.
    values = [tuple(row.get(name) for name in primary_key) for row in rows]
    valid = not any(any(value is None or value == "" for value in key) for key in values)
    try:
        valid = valid and len(set(values)) == len(values)
    except TypeError:
        valid = False
    if valid:
        return
    surrogate = _available_name(f"{table.name}_id", {column.name for column in table.columns})
    table.columns = [column for column in table.columns if not column.is_primary_key]
    table.columns.insert(0, ColumnSchema(
        name=surrogate, sql_type=SqlType.INTEGER,
        nullable=False, is_primary_key=True,
    ))
    for index, row in enumerate(rows, start=1):
        row[surrogate] = index
    table.primary_key = (surrogate,)
    table.candidate_keys = [(surrogate,)]


def _foreign_key_name(parent_name: str, parent_key_name: str) -> str:
    base = parent_key_name if parent_key_name.startswith(f"{parent_name}_") else f"{parent_name}_{parent_key_name}"
    return _identifier_name(base)


def _child_table_name(parent_name: str, field_name: str) -> str:
    return _identifier_name(f"{parent_name}_{field_name}")


def _identifier_name(name: str) -> str:
    if len(name) <= 64:
        return name
    return name[:55] + "_" + sha1(name.encode("utf-8")).hexdigest()[:8]


def _available_name(requested: str, used: set[str]) -> str:
    if requested not in used and len(requested) <= 64:
        used.add(requested)
        return requested
    suffix = sha1(requested.encode("utf-8")).hexdigest()[:8]
    candidate = _identifier_name(f"{requested}_{suffix}")
    counter = 1
    while candidate in used:
        candidate = _identifier_name(f"{requested}_{suffix}_{counter}")
        counter += 1
    used.add(candidate)
    return candidate
