"""Load and validate explicit schema rules used for normalization and MySQL DDL."""

import json
import math
from pathlib import Path


NORMAL_FORMS = ("1NF", "2NF", "3NF", "BCNF", "4NF", "5NF")
_TABLE_KEYS = {
    "primary_key", "normal_form", "functional_dependencies", "dependencies_complete",
    "multivalued_dependencies", "multivalued_dependencies_complete",
    "join_dependencies", "join_dependencies_complete", "unique", "not_null",
    "checks", "indexes", "foreign_keys",
}
_TOP_LEVEL_KEYS = {"format_version", "tables"}


def load_schema_config(path: Path | None) -> dict:
    if path is None:
        return {"format_version": 1, "tables": {}}
    try:
        config = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"Cannot read schema configuration {path}: {error}") from error
    if not isinstance(config, dict):
        raise ValueError("Schema configuration root must be a JSON object")
    unknown = set(config) - _TOP_LEVEL_KEYS
    if unknown:
        raise ValueError(f"Unknown top-level schema configuration key(s): {sorted(unknown)}")
    version = config.get("format_version", 1)
    if type(version) is not int or version != 1:
        raise ValueError("Unsupported schema configuration format_version")
    tables = config.get("tables", {})
    if not isinstance(tables, dict):
        raise ValueError("Schema configuration 'tables' must be an object")
    for table_name, options in tables.items():
        _validate_table_options(table_name, options)
    return {"format_version": 1, "tables": tables}


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key in schema configuration: {key!r}")
        result[key] = value
    return result


def _validate_table_options(table_name, options):
    if not isinstance(table_name, str) or not table_name.strip():
        raise ValueError("Schema configuration table names must be nonempty strings")
    if not isinstance(options, dict):
        raise ValueError(f"Configuration for table {table_name!r} must be an object")
    unknown = set(options) - _TABLE_KEYS
    if unknown:
        raise ValueError(f"Unknown configuration key(s) for {table_name!r}: {sorted(unknown)}")
    normal_form_value = options.get("normal_form", "1NF")
    if not isinstance(normal_form_value, str):
        raise ValueError(f"{table_name}.normal_form must be a string")
    normal_form = normal_form_value.upper()
    if normal_form not in NORMAL_FORMS:
        raise ValueError(f"Unsupported normal form for {table_name!r}: {normal_form}")
    for flag in (
        "dependencies_complete", "multivalued_dependencies_complete", "join_dependencies_complete"
    ):
        if flag in options and not isinstance(options[flag], bool):
            raise ValueError(f"{table_name}.{flag} must be boolean")
    if "primary_key" in options:
        _name_list(options["primary_key"], f"{table_name}.primary_key", allow_empty=False)
    for field in ("unique",):
        for index, columns in enumerate(_list_option(options, field, table_name), start=1):
            _name_list(columns, f"{table_name}.{field}[{index}]", allow_empty=False)
    _name_list(options.get("not_null", []), f"{table_name}.not_null")
    for field in ("functional_dependencies", "multivalued_dependencies"):
        for index, rule in enumerate(_list_option(options, field, table_name), start=1):
            if not isinstance(rule, dict):
                raise ValueError(f"{table_name}.{field}[{index}] must be an object")
            _name_list(rule.get("determinant"), f"{table_name}.{field}[{index}].determinant", allow_empty=False)
            _name_list(rule.get("dependent"), f"{table_name}.{field}[{index}].dependent", allow_empty=False)
    for index, rule in enumerate(_list_option(options, "join_dependencies", table_name), start=1):
        if not isinstance(rule, dict):
            raise ValueError(f"{table_name}.join_dependencies[{index}] must be an object")
        projections = rule.get("projections")
        if not isinstance(projections, list) or len(projections) < 2:
            raise ValueError(f"{table_name}.join_dependencies[{index}] needs at least two projections")
        for projection in projections:
            _name_list(projection, f"{table_name}.join_dependencies[{index}].projections", allow_empty=False)
    for index, check in enumerate(_list_option(options, "checks", table_name), start=1):
        if not isinstance(check, dict) or not isinstance(check.get("column"), str):
            raise ValueError(f"{table_name}.checks[{index}] needs a column")
        if check.get("operator") not in {"=", "!=", "<>", ">", ">=", "<", "<="}:
            raise ValueError(f"{table_name}.checks[{index}] has an unsupported operator")
        value = check.get("value")
        if not isinstance(value, (str, int, float, bool)) or (
            isinstance(value, float) and not math.isfinite(value)
        ):
            raise ValueError(f"{table_name}.checks[{index}].value must be a string or number")
        if "name" in check and (not isinstance(check["name"], str) or not check["name"]):
            raise ValueError(f"{table_name}.checks[{index}].name must be a nonempty string")
    for index, item in enumerate(_list_option(options, "indexes", table_name), start=1):
        if not isinstance(item, dict):
            raise ValueError(f"{table_name}.indexes[{index}] must be an object")
        _name_list(item.get("columns"), f"{table_name}.indexes[{index}].columns", allow_empty=False)
        if not isinstance(item.get("name"), str) or not item["name"]:
            raise ValueError(f"{table_name}.indexes[{index}] needs a nonempty name")
        if "unique" in item and not isinstance(item["unique"], bool):
            raise ValueError(f"{table_name}.indexes[{index}].unique must be boolean")
    for index, item in enumerate(_list_option(options, "foreign_keys", table_name), start=1):
        if not isinstance(item, dict):
            raise ValueError(f"{table_name}.foreign_keys[{index}] must be an object")
        _name_list(item.get("columns"), f"{table_name}.foreign_keys[{index}].columns", allow_empty=False)
        _name_list(item.get("referenced_columns"), f"{table_name}.foreign_keys[{index}].referenced_columns", allow_empty=False)
        if not isinstance(item.get("referenced_table"), str) or not item["referenced_table"]:
            raise ValueError(f"{table_name}.foreign_keys[{index}] needs referenced_table")
        if len(item["columns"]) != len(item["referenced_columns"]):
            raise ValueError(f"{table_name}.foreign_keys[{index}] has mismatched column counts")
        for action in (item.get("on_delete"), item.get("on_update")):
            if action is not None and not isinstance(action, str):
                raise ValueError(f"{table_name}.foreign_keys[{index}] actions must be strings")


def _list_option(options, field, table_name):
    value = options.get(field, [])
    if not isinstance(value, list):
        raise ValueError(f"{table_name}.{field} must be a list")
    return value


def _name_list(value, label, *, allow_empty=True):
    if not isinstance(value, list) or (not allow_empty and not value):
        raise ValueError(f"{label} must be {'a nonempty ' if not allow_empty else 'a '}list of column names")
    if any(not isinstance(name, str) or not name.strip() for name in value):
        raise ValueError(f"{label} must contain only nonempty column names")
    if len(set(value)) != len(value):
        raise ValueError(f"{label} cannot contain duplicate column names")
    return value
