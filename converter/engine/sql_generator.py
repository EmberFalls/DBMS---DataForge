"""Generate MySQL DDL and parameterized DML."""

from hashlib import sha1

from models.column_schema import SqlType

ALLOWED_REFERENTIAL_ACTIONS = {"CASCADE", "RESTRICT", "SET NULL", "NO ACTION"}
ALLOWED_CHECK_OPERATORS = {"=", "!=", "<>", ">", ">=", "<", "<="}


def quote_identifier(name: str) -> str:
    """Safely quote reserved words and unusual MySQL identifiers."""
    if not name or "\x00" in name or len(name) > 64:
        raise ValueError(f"Invalid MySQL identifier: {name!r}")
    return f"`{name.replace('`', '``')}`"


def generate_ddl(schema) -> list[str]:
    statements = []
    for table in schema.tables.values():
        definitions = []
        for column in table.columns:
            parts = [quote_identifier(column.name), _sql_type(column)]
            if not column.nullable and column.name not in table.get_primary_key_columns():
                parts.append("NOT NULL")
            definitions.append(" ".join(parts))

        primary_key = table.get_primary_key_columns()
        if primary_key:
            definitions.append(
                "PRIMARY KEY (" + ", ".join(quote_identifier(name) for name in primary_key) + ")"
            )

        for index, columns in enumerate(table.unique_constraints, start=1):
            if not columns:
                raise ValueError(f"Unique constraint on {table.name!r} cannot have no columns")
            name = _short_name(f"uq_{table.name}_{index}")
            _validate_columns(table, columns, "unique constraint")
            definitions.append(
                f"CONSTRAINT {quote_identifier(name)} UNIQUE ("
                + ", ".join(quote_identifier(name) for name in columns) + ")"
            )

        for check in table.check_constraints:
            operator = check.operator.upper()
            if operator not in ALLOWED_CHECK_OPERATORS:
                raise ValueError(f"Unsupported CHECK operator: {check.operator!r}")
            _validate_columns(table, (check.column,), "CHECK constraint")
            definitions.append(
                f"CONSTRAINT {quote_identifier(check.name)} CHECK "
                f"({quote_identifier(check.column)} {operator} {_sql_literal(check.value)})"
            )

        explicit_foreign_key_columns = set()
        for index, foreign_key in enumerate(table.foreign_keys, start=1):
            _validate_columns(table, foreign_key.columns, "foreign key")
            if len(foreign_key.columns) != len(foreign_key.referenced_columns):
                raise ValueError(f"Foreign key {foreign_key.name!r} has mismatched column counts")
            actions = _foreign_key_actions(foreign_key.on_delete, foreign_key.on_update)
            definitions.append(
                f"CONSTRAINT {quote_identifier(_short_name(foreign_key.name or f'fk_{table.name}_{index}'))} "
                f"FOREIGN KEY ({', '.join(quote_identifier(name) for name in foreign_key.columns)}) "
                f"REFERENCES {quote_identifier(foreign_key.referenced_table)}"
                f"({', '.join(quote_identifier(name) for name in foreign_key.referenced_columns)}){actions}"
            )
            explicit_foreign_key_columns.update(foreign_key.columns)

        for column in table.columns:
            if column.is_foreign_key and column.references and column.name not in explicit_foreign_key_columns:
                actions = _foreign_key_actions(column.on_delete, column.on_update)
                definitions.append(
                    f"FOREIGN KEY ({quote_identifier(column.name)}) REFERENCES "
                    f"{_quote_reference(column.references)}{actions}"
                )

        for index in table.indexes:
            if not index.columns:
                raise ValueError(f"Index {index.name!r} cannot have no columns")
            _validate_columns(table, index.columns, "index")
            unique = "UNIQUE " if index.unique else ""
            definitions.append(
                f"{unique}INDEX {quote_identifier(index.name)} ("
                + ", ".join(quote_identifier(name) for name in index.columns) + ")"
            )
        statements.append(
            f"CREATE TABLE {quote_identifier(table.name)} (\n  " + ",\n  ".join(definitions) + "\n);"
        )
    return statements


def _sql_type(column) -> str:
    if column.sql_type == SqlType.VARCHAR:
        length = column.varchar_length or 255
        if not 1 <= length <= 255:
            raise ValueError(f"VARCHAR length must be from 1 to 255: {length}")
        return f"VARCHAR({length})"
    if column.sql_type == SqlType.DECIMAL:
        precision = column.decimal_precision or 12
        scale = column.decimal_scale or 0
        if not 1 <= precision <= 65 or not 0 <= scale <= min(30, precision):
            raise ValueError(f"Invalid MySQL DECIMAL({precision},{scale})")
        return f"DECIMAL({precision},{scale})"
    return column.sql_type.value


def _sql_literal(value) -> str:
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return "'" + value.replace("'", "''") + "'"
    raise ValueError(f"Unsupported CHECK value: {value!r}")


def _foreign_key_actions(on_delete, on_update) -> str:
    actions = []
    for label, action in (("ON DELETE", on_delete), ("ON UPDATE", on_update)):
        if action:
            normalized_action = " ".join(action.upper().split())
            if normalized_action not in ALLOWED_REFERENTIAL_ACTIONS:
                raise ValueError(f"Unsupported foreign-key action: {action!r}")
            actions.append(f"{label} {normalized_action}")
    return (" " + " ".join(actions)) if actions else ""


def _validate_columns(table, names, context):
    existing = {column.name for column in table.columns}
    missing = [name for name in names if name not in existing]
    if missing:
        raise ValueError(f"Unknown {context} column(s) in {table.name!r}: {missing}")


def _short_name(name: str) -> str:
    if len(name) > 64:
        suffix = sha1(name.encode("utf-8")).hexdigest()[:8]
        name = name[:55] + "_" + suffix
    return name


def generate_dml(schema, table_data: dict[str, list[dict]]) -> dict[str, tuple[str, list[tuple]]]:
    result = {}
    for table_name, rows in table_data.items():
        table = schema.get_table(table_name)
        if table is None or not rows:
            continue
        names = [column.name for column in table.columns]
        columns = ", ".join(quote_identifier(name) for name in names)
        placeholders = ", ".join("%s" for _ in names)
        statement = f"INSERT INTO {quote_identifier(table_name)} ({columns}) VALUES ({placeholders})"
        result[table_name] = (statement, [tuple(row.get(name) for name in names) for row in rows])
    return result


def _quote_reference(reference: str) -> str:
    table_name, separator, column_name = reference.partition("(")
    if not separator or not column_name.endswith(")"):
        return reference
    return f"{quote_identifier(table_name)}({quote_identifier(column_name[:-1])})"
