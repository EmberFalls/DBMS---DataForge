# DataForge implementation contracts

Scope: Phases 1–6 of the implementation plan. The product remains a terminal
converter and schema planner backed by MySQL.

## Parser output

- `parse(path) -> list[dict[str, Any]]`; each record is a mapping from source column
  name to a Python scalar, mapping, or list.
- `parse_all_sheets(path) -> dict[str, list[dict[str, Any]]]` is available for Excel
  workbooks. The caller chooses whether to combine sheets or load them as entities.
- Parsers preserve source values and do not infer relationships or discard records.

## Schema models

- `ColumnSchema` owns SQL type, nullability, scalar primary/foreign-key compatibility
  flags, and an optional inferred `varchar_length`.
- `TableSchema.primary_key` is the authoritative ordered tuple of one or more column
  names. `get_primary_key_columns()` preserves the legacy single-column flags.
- `TableSchema` stores unique constraints, checks, indexes, and table-level composite
  foreign keys. Raw SQL expressions are not accepted in configuration.
- `RelationalSchema.tables` is an insertion-ordered mapping of table name to schema;
  its normalization report describes the rules and verification evidence.

## Schema configuration (`format_version: 1`)

```json
{
  "format_version": 1,
  "tables": {
    "enrollment": {
      "primary_key": ["student_id", "course_id"],
      "normal_form": "3NF",
      "functional_dependencies": [
        {"determinant": ["student_id"], "dependent": ["student_name"]}
      ],
      "multivalued_dependencies": [],
      "join_dependencies": [],
      "unique": [["email"]],
      "not_null": ["email"],
      "checks": [
        {"name": "ck_credits", "column": "credits", "operator": ">=", "value": 0}
      ],
      "indexes": [{"name": "idx_course", "columns": ["course_id"], "unique": false}],
      "foreign_keys": []
    }
  }
}
```

Functional, multivalued, and join dependencies are user-declared rules. Data-based
profiles may suggest rules but may not promote them to confirmed constraints.
Supported `normal_form` values are `1NF`, `2NF`, `3NF`, `BCNF`, `4NF`, and `5NF`.
Advanced modes must refuse undeclared or unsupported dependencies instead of guessing.

## Pipeline functions

- `normalize(name, records, primary_keys=...) -> (RelationalSchema, table_data)` performs
  structural relationalization and preserves all source rows.
- `profile_schema(schema, table_data) -> JSON-serializable report` marks observed-only
  key and dependency suggestions.
- `decompose_relation(table_schema, rows, table_options, target_nf)` receives one
  `TableSchema`, its rows, declared rules, and target normal form; it returns
  `(list[TableSchema], table_data_by_name, explainable_report_entries)`. One resulting
  relation keeps the original table name and primary key when possible, preserving
  existing references. Unsupported or invalid rules raise a clear validation error.
- `generate_ddl(schema) -> list[str]` and `generate_dml(schema, table_data)` generate
  MySQL identifiers and parameterized `%s` inserts.
- `load_mysql(schema, table_data, connection settings, conflict policy) -> LoadResult`
  imports through isolated staging tables, verifies row counts, and publishes final
  names only after a successful load.

## Error and data-safety rules

- Invalid files, missing keys, duplicate declared keys, invalid dependencies, and
  unsupported losslessness checks fail with actionable messages before import.
- Do not infer that finite-sample uniqueness proves a business key or FD.
- Keep original duplicate rows unless a declared relational projection intentionally
  forms a set; retain source identity/multiplicity when needed for reconstruction.
- Existing destination tables are never overwritten by default.
- Credentials are never written to reports, logs, source files, or generated SQL.
