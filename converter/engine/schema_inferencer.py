"""Infer SQL-compatible schemas from a union of record keys."""

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import re

from models.column_schema import ColumnSchema, SqlType
from models.table_schema import TableSchema

BOOL_STRINGS = {"true", "false", "yes", "no"}


def infer_table_schema(table_name: str, records: list[dict]) -> TableSchema:
    """Infer every scalar column from all records, never only the first one."""
    all_keys = {key for record in records for key in record}
    schema = TableSchema(name=table_name)

    for key in sorted(all_keys):
        values = [record[key] for record in records if key in record and record[key] not in (None, "")]
        if any(isinstance(value, list) for value in values):
            schema.add_column(ColumnSchema(f"__nested_array__{key}", SqlType.TEXT))
        elif any(isinstance(value, dict) for value in values):
            schema.add_column(ColumnSchema(f"__nested_object__{key}", SqlType.TEXT))
        else:
            sql_type = _resolve_type(values, column_name=key)
            varchar_length = None
            decimal_precision = None
            decimal_scale = None
            if sql_type == SqlType.VARCHAR:
                varchar_length = max(1, max((len(str(value)) for value in values), default=1))
                varchar_length = min(varchar_length, 255)
            elif sql_type == SqlType.DECIMAL:
                decimal_precision, decimal_scale = _decimal_shape(values)
                if decimal_precision == 0:
                    sql_type = SqlType.TEXT
                    decimal_precision = decimal_scale = None
            schema.add_column(ColumnSchema(
                key, sql_type, nullable=len(values) < len(records),
                varchar_length=varchar_length, decimal_precision=decimal_precision,
                decimal_scale=decimal_scale,
            ))

    _assign_primary_key(schema, records)
    return schema


def _resolve_type(values: list, *, column_name: str = "") -> SqlType:
    if not values:
        return SqlType.VARCHAR
    if _is_identifier_column(column_name) and any(
        isinstance(value, str) and re.fullmatch(r"0\d+", value.strip()) for value in values
    ):
        return SqlType.VARCHAR
    max_utf8_bytes = max(
        (len(str(value).encode("utf-8")) for value in values
         if _scalar_type(value) == SqlType.VARCHAR),
        default=0,
    )
    if max_utf8_bytes > 16 * 1024 * 1024:
        return SqlType.LONGTEXT
    if max_utf8_bytes > 64 * 1024:
        return SqlType.MEDIUMTEXT
    if max_utf8_bytes > 255:
        return SqlType.TEXT
    seen_types = {_scalar_type(value) for value in values}
    if seen_types == {SqlType.INTEGER}:
        return SqlType.INTEGER
    if seen_types <= {SqlType.INTEGER, SqlType.BIGINT}:
        return SqlType.BIGINT
    if seen_types <= {SqlType.INTEGER, SqlType.BIGINT, SqlType.DECIMAL}:
        return SqlType.DECIMAL
    if seen_types == {SqlType.BOOLEAN}:
        return SqlType.BOOLEAN
    if seen_types == {SqlType.TIMESTAMP}:
        return SqlType.TIMESTAMP
    return SqlType.VARCHAR


def _scalar_type(value) -> SqlType:
    if isinstance(value, bool):
        return SqlType.BOOLEAN
    if isinstance(value, int):
        if -(2 ** 31) <= value <= (2 ** 31 - 1):
            return SqlType.INTEGER
        if -(2 ** 63) <= value <= (2 ** 63 - 1):
            return SqlType.BIGINT
        return SqlType.DECIMAL
    if isinstance(value, float):
        return SqlType.DECIMAL
    if isinstance(value, (date, datetime)):
        return SqlType.TIMESTAMP

    text = str(value).strip()
    if text.lower() in BOOL_STRINGS:
        return SqlType.BOOLEAN
    if _looks_like_int(text):
        integer = int(text)
        if -(2 ** 31) <= integer <= (2 ** 31 - 1):
            return SqlType.INTEGER
        if -(2 ** 63) <= integer <= (2 ** 63 - 1):
            return SqlType.BIGINT
        return SqlType.DECIMAL
    if _looks_like_float(text):
        return SqlType.DECIMAL
    if _looks_like_timestamp(text):
        return SqlType.TIMESTAMP
    return SqlType.VARCHAR


def _is_identifier_column(name: str) -> bool:
    tokens = {token for token in re.split(r"[^a-z0-9]+", name.lower()) if token}
    return bool(tokens & {
        "id", "code", "zip", "zipcode", "postal", "phone", "mobile", "sku",
        "ssn", "account", "routing", "isbn", "ean", "upc",
    })


def _decimal_shape(values: list) -> tuple[int, int]:
    shapes = []
    for value in values:
        try:
            decimal = Decimal(str(value).strip())
        except InvalidOperation:
            continue
        if not decimal.is_finite():
            continue
        sign, digits, exponent = decimal.as_tuple()
        scale = max(0, -exponent)
        integer_digits = max(0, len(digits) + exponent)
        shapes.append((integer_digits, scale))
    if not shapes:
        return 12, 4
    scale = max(item[1] for item in shapes)
    precision = max(item[0] for item in shapes) + scale
    precision = max(1, precision)
    if precision > 65 or scale > 30:
        # Preserve the source text instead of allowing MySQL to round or overflow it.
        return 0, 0
    return max(precision, scale), scale


def _looks_like_int(text: str) -> bool:
    try:
        int(text)
        return True
    except ValueError:
        return False


def _looks_like_float(text: str) -> bool:
    try:
        float(text)
        return "." in text or "e" in text.lower()
    except ValueError:
        return False


def _looks_like_timestamp(text: str) -> bool:
    for pattern in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            datetime.strptime(text, pattern)
            return True
        except ValueError:
            continue
    return False


def _assign_primary_key(schema: TableSchema, records: list[dict]) -> None:
    expected_names = {
        f"{schema.name.rstrip('s')}_id".lower(),
        f"{schema.name}_id".lower(),
    }
    for index, column in enumerate(schema.columns):
        if (column.name.lower() == "id" or column.name.lower() in expected_names) and _is_unique_non_null(
            records, column.name
        ):
            column.is_primary_key = True
            column.nullable = False
            if index:
                schema.columns.insert(0, schema.columns.pop(index))
            schema.primary_key = (column.name,)
            schema.candidate_keys.append((column.name,))
            return
    surrogate = ColumnSchema(
        name=f"{schema.name}_id", sql_type=SqlType.INTEGER,
        nullable=False, is_primary_key=True,
    )
    schema.columns.insert(0, surrogate)
    schema.primary_key = (surrogate.name,)


def _is_unique_non_null(records: list[dict], column: str) -> bool:
    values = [record.get(column) for record in records]
    if not values or any(value is None or value == "" for value in values):
        return False
    try:
        return len(set(values)) == len(values)
    except TypeError:
        return False
