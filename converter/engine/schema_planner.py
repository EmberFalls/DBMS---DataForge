"""Apply user-confirmed key, normalization, and MySQL constraint rules."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
import operator

from models.column_schema import CheckConstraint, ForeignKeyConstraint, IndexSchema


_COMPARISONS = {
    "=": operator.eq,
    "!=": operator.ne,
    "<>": operator.ne,
    ">": operator.gt,
    ">=": operator.ge,
    "<": operator.lt,
    "<=": operator.le,
}


def apply_schema_rules(schema, table_data, config, *, normal_form_override: str | None = None):
    """Apply explicit schema rules, decompose tables, then validate the planned schema."""
    table_options = dict(config.get("tables", {}))
    source_fragments = {name: {name} for name in schema.tables}
    if normal_form_override:
        for table_name in schema.tables:
            table_options.setdefault(table_name, {})
    targets = {}
    for table_name, options in table_options.items():
        if table_name not in schema.tables:
            raise ValueError(f"Schema configuration refers to missing table {table_name!r}")
        target = (normal_form_override or options.get("normal_form", "1NF")).upper()
        _validate_normal_form_evidence(table_name, options, target)
        targets[table_name] = target
        if "primary_key" in options:
            _set_primary_key(schema, table_data, table_name, tuple(options["primary_key"]))

    # Keep each source relation's position so dependent/nested tables retain load order.
    for source_name, target in targets.items():
        if target == "1NF":
            continue
        from engine.dependency_normalizer import decompose_relation

        original_schema = schema.tables[source_name]
        original_rows = table_data[source_name]
        options = dict(table_options[source_name])
        options["incoming_foreign_keys"] = any(
            foreign_key.referenced_table == source_name
            for table in schema.tables.values()
            for foreign_key in table.foreign_keys
        )
        result_tables, result_data, report = decompose_relation(
            original_schema,
            original_rows,
            options,
            target,
        )
        if not result_tables or source_name not in {table.name for table in result_tables}:
            raise ValueError(
                f"Normalization of {source_name!r} must preserve the original table name "
                "for existing foreign-key references"
            )
        rebuilt = {}
        for name, table in schema.tables.items():
            if name == source_name:
                for fragment in result_tables:
                    rebuilt[fragment.name] = fragment
            else:
                rebuilt[name] = table
        schema.tables = rebuilt
        table_data.pop(source_name)
        # Insert decomposed rows in schema order; loader will apply dependency ordering.
        table_data.update(result_data)
        source_fragments[source_name] = {table.name for table in result_tables}
        schema.normalization_report.extend(report)

    _apply_constraints(schema, table_data, table_options, source_fragments)
    _validate_relational_data(schema, table_data)
    return schema, table_data


def _validate_normal_form_evidence(table_name: str, options: dict, target: str) -> None:
    level = {"1NF": 1, "2NF": 2, "3NF": 3, "BCNF": 4, "4NF": 5, "5NF": 6}[target]
    if level >= 2 and not options.get("dependencies_complete", False):
        raise ValueError(
            f"{table_name!r}: set dependencies_complete=true after confirming its full FD list "
            f"before claiming {target}"
        )
    if level >= 5 and not options.get("multivalued_dependencies_complete", False):
        raise ValueError(
            f"{table_name!r}: set multivalued_dependencies_complete=true after confirming "
            f"its MVD list before claiming {target}"
        )
    if level >= 6 and not options.get("join_dependencies_complete", False):
        raise ValueError(
            f"{table_name!r}: set join_dependencies_complete=true after confirming "
            "its join-dependency list before claiming 5NF"
        )


def _set_primary_key(schema, table_data, table_name: str, names: tuple[str, ...]) -> None:
    if not names:
        raise ValueError(f"Primary key for {table_name!r} cannot be empty")
    table = schema.tables[table_name]
    existing_columns = {column.name: column for column in table.columns}
    missing = [name for name in names if name not in existing_columns]
    if missing:
        raise ValueError(f"Primary key for {table_name!r} refers to missing columns: {missing}")
    rows = table_data.get(table_name, [])
    values = [tuple(row.get(name) for name in names) for row in rows]
    if any(any(value is None or value == "" for value in key) for key in values):
        raise ValueError(f"Primary key for {table_name!r} contains NULL/empty values")
    try:
        if len(set(values)) != len(values):
            raise ValueError(f"Primary key for {table_name!r} is not unique")
    except TypeError as error:
        raise ValueError(f"Primary key for {table_name!r} must contain scalar values") from error
    table.primary_key = names
    table.candidate_keys = [key for key in table.candidate_keys if key != names]
    table.candidate_keys.insert(0, names)
    for column in table.columns:
        column.is_primary_key = column.name in names
        if column.is_primary_key:
            column.nullable = False


def _apply_constraints(schema, table_data, table_options, source_fragments) -> None:
    for original_name, options in table_options.items():
        owned_names = source_fragments.get(original_name, {original_name})
        owned_tables = [schema.tables[name] for name in owned_names if name in schema.tables]
        for columns in options.get("unique", []):
            table = _smallest_table_with_columns(owned_tables, original_name, columns)
            table.unique_constraints.append(tuple(columns))
            _validate_unique(table, table_data[table.name], columns)
        for name in options.get("not_null", []):
            table = _smallest_table_with_columns(owned_tables, original_name, [name])
            column = next(item for item in table.columns if item.name == name)
            column.nullable = False
            if any(row.get(name) is None for row in table_data[table.name]):
                raise ValueError(f"NOT NULL rule on {table.name}.{name} fails for existing data")
        for index, check in enumerate(options.get("checks", []), start=1):
            matching = [table for table in owned_tables
                        if any(column.name == check["column"] for column in table.columns)]
            if not matching:
                raise ValueError(f"CHECK rule refers to missing column {original_name}.{check['column']}")
            for table in matching:
                rule = CheckConstraint(
                    name=check.get("name", f"ck_{original_name}_{index}"),
                    column=check["column"], operator=check["operator"], value=check["value"],
                )
                _validate_check(rule, table_data[table.name], table)
                table.check_constraints.append(rule)
        for raw_index in options.get("indexes", []):
            table = _smallest_table_with_columns(owned_tables, original_name, raw_index["columns"])
            table.indexes.append(IndexSchema(
                name=raw_index["name"], columns=tuple(raw_index["columns"]),
                unique=raw_index.get("unique", False),
            ))
        for index, raw_fk in enumerate(options.get("foreign_keys", []), start=1):
            table = _smallest_table_with_columns(owned_tables, original_name, raw_fk["columns"])
            table.foreign_keys.append(ForeignKeyConstraint(
                name=raw_fk.get("name", f"fk_{original_name}_{index}"),
                columns=tuple(raw_fk["columns"]),
                referenced_table=raw_fk["referenced_table"],
                referenced_columns=tuple(raw_fk["referenced_columns"]),
                on_delete=raw_fk.get("on_delete"),
                on_update=raw_fk.get("on_update"),
            ))


def _smallest_table_with_columns(tables, source_table: str, columns: list[str]):
    wanted = set(columns)
    matches = [table for table in tables
               if wanted.issubset({column.name for column in table.columns})]
    if not matches:
        raise ValueError(f"Configured rule for {source_table!r} refers to missing columns: {columns}")
    return min(matches, key=lambda table: (len(table.columns), table.name))


def _validate_unique(table, rows, columns):
    seen = set()
    for row in rows:
        values = tuple(row.get(name) for name in columns)
        if any(value is None for value in values):
            continue  # MySQL permits multiple NULL tuples in a UNIQUE constraint.
        try:
            if values in seen:
                raise ValueError(f"UNIQUE rule on {table.name}{tuple(columns)!r} is violated")
            seen.add(values)
        except TypeError as error:
            raise ValueError(f"UNIQUE columns on {table.name!r} must contain scalar values") from error


def _validate_check(rule: CheckConstraint, rows, table) -> None:
    compare = _COMPARISONS[rule.operator]
    column = next(column for column in table.columns if column.name == rule.column)
    for row_number, row in enumerate(rows, start=1):
        value = row.get(rule.column)
        if value is None:
            continue
        if column.sql_type.value.startswith(("INTEGER", "BIGINT", "DECIMAL")):
            try:
                value, expected = Decimal(str(value)), Decimal(str(rule.value))
            except InvalidOperation as error:
                raise ValueError(f"CHECK {rule.name!r} cannot parse numeric value at row {row_number}") from error
        else:
            expected = rule.value
        try:
            valid = compare(value, expected)
        except TypeError as error:
            raise ValueError(f"CHECK {rule.name!r} compares incompatible values at row {row_number}") from error
        if not valid:
            raise ValueError(f"CHECK {rule.name!r} fails at row {row_number} in {table.name!r}")


def _validate_relational_data(schema, table_data) -> None:
    for table in schema.tables.values():
        rows = table_data.get(table.name, [])
        primary_key = table.get_primary_key_columns()
        if primary_key:
            values = [tuple(row.get(name) for name in primary_key) for row in rows]
            if any(any(value is None for value in key) for key in values):
                raise ValueError(f"Primary key {primary_key!r} in {table.name!r} contains NULL")
            if len(set(values)) != len(values):
                raise ValueError(f"Primary key {primary_key!r} in {table.name!r} is duplicated")
        for foreign_key in table.foreign_keys:
            parent = schema.tables.get(foreign_key.referenced_table)
            if parent is None:
                raise ValueError(f"Foreign key references unknown table {foreign_key.referenced_table!r}")
            parent_columns = {column.name for column in parent.columns}
            missing = [name for name in foreign_key.referenced_columns if name not in parent_columns]
            if missing:
                raise ValueError(f"Foreign key references missing parent columns: {missing}")
            parent_unique_keys = {
                parent.get_primary_key_columns(),
                *parent.candidate_keys,
                *parent.unique_constraints,
            }
            if tuple(foreign_key.referenced_columns) not in parent_unique_keys:
                raise ValueError(
                    f"Foreign key {foreign_key.name!r} must reference a primary, candidate, "
                    "or unique key"
                )
            parent_values = {
                tuple(row.get(name) for name in foreign_key.referenced_columns)
                for row in table_data.get(parent.name, [])
            }
            for child_row in rows:
                child_values = tuple(child_row.get(name) for name in foreign_key.columns)
                if any(value is None for value in child_values):
                    continue
                if child_values not in parent_values:
                    raise ValueError(
                        f"Foreign key {foreign_key.name!r} value {child_values!r} "
                        f"has no matching {parent.name}{foreign_key.referenced_columns!r} row"
                    )
