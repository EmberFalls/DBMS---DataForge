"""Safely publish inferred relational schemas into an existing MySQL database."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
from hashlib import sha1
import re
from uuid import uuid4

from engine.sql_generator import generate_ddl, generate_dml, quote_identifier
from models.column_schema import ForeignKeyConstraint
from models.relational_schema import RelationalSchema


_REFERENCE_PATTERN = re.compile(r"^([^()]+)\(([^()]+)\)$")


@dataclass(frozen=True)
class LoadResult:
    """Names and row counts confirmed by a completed MySQL publish."""

    created_tables: tuple[str, ...]
    row_counts: dict[str, int]
    verified: bool = True


class TableConflictError(RuntimeError):
    """Raised when one or more final destination names already exist."""


def load_mysql(
    schema: RelationalSchema,
    table_data: dict[str, list[dict]],
    *,
    host: str,
    port: int,
    user: str,
    password: str,
    database: str,
    conflict_policy: str = "fail",
) -> LoadResult:
    """Load through unique staging tables and publish all final names together.

    MySQL commits CREATE/ALTER/RENAME/DROP statements independently of a DML
    rollback. Therefore all new objects use per-run staging names until inserts and
    row-count verification have succeeded. Cleanup drops only staging tables this
    call successfully created; existing user tables are never dropped or replaced.
    """
    if conflict_policy != "fail":
        raise ValueError("Only conflict_policy='fail' is supported; existing tables are never overwritten")
    if not schema.tables:
        raise ValueError("Cannot load an empty relational schema")
    final_names = tuple(schema.tables)
    folded_final_names = {name.casefold() for name in final_names}
    if len(folded_final_names) != len(final_names):
        raise ValueError("Schema contains table names that differ only by letter case")
    unknown_data_tables = sorted(set(table_data) - set(final_names))
    if unknown_data_tables:
        raise ValueError(f"Data provided for table(s) missing from schema: {unknown_data_tables}")
    insert_order = _dependency_order(schema)

    try:
        import mysql.connector
    except ImportError as error:
        raise RuntimeError(
            "MySQL support is not installed. Run: python -m pip install -r requirements.txt"
        ) from error

    connection = mysql.connector.connect(
        host=host, port=port, user=user, password=password, database=database,
    )
    cursor = None
    created_staging: list[str] = []
    published = False
    try:
        cursor = connection.cursor()
        cursor.execute("SHOW TABLES")
        existing_names = {row[0] for row in cursor.fetchall()}
        existing_names_folded = {name.casefold() for name in existing_names}
        conflicts = sorted(name for name in final_names if name.casefold() in existing_names_folded)
        if conflicts:
            raise TableConflictError(
                "Destination table name(s) already exist in "
                f"{database!r}: {', '.join(conflicts)}. Choose a new table prefix."
            )

        mapping = _staging_mapping(final_names, existing_names)
        staging_schema, staging_data, staging_foreign_keys = _staging_copy(
            schema, table_data, mapping,
        )
        ddl = generate_ddl(staging_schema)
        dml = generate_dml(staging_schema, staging_data)

        # Create all tables without FKs first; DDL commits immediately in MySQL.
        # This permits a safe rollback-by-drop if a later statement fails.
        for table_name, statement in zip(staging_schema.tables, ddl):
            cursor.execute(statement)
            created_staging.append(table_name)

        for table_name in insert_order:
            staged_name = mapping[table_name]
            if staged_name not in dml:
                continue
            insert_sql, value_tuples = dml[staged_name]
            if value_tuples:
                cursor.executemany(insert_sql, value_tuples)
        connection.commit()

        row_counts = {}
        for table_name in final_names:
            staged_name = mapping[table_name]
            expected = len(table_data.get(table_name, []))
            cursor.execute(f"SELECT COUNT(*) FROM {quote_identifier(staged_name)}")
            actual = cursor.fetchone()[0]
            if actual != expected:
                raise RuntimeError(
                    f"Row-count verification failed for {table_name!r}: "
                    f"expected {expected}, found {actual}"
                )
            row_counts[table_name] = actual

        # Adding constraints after loading lets InnoDB validate the full dataset,
        # including self-references, without disabling FK checks during import.
        for table_name, foreign_key in staging_foreign_keys:
            cursor.execute(_add_foreign_key_sql(table_name, foreign_key))

        rename_pairs = [
            f"{quote_identifier(mapping[name])} TO {quote_identifier(name)}"
            for name in final_names
        ]
        cursor.execute("RENAME TABLE " + ", ".join(rename_pairs))
        published = True
        connection.commit()
        return LoadResult(
            created_tables=final_names,
            row_counts=row_counts,
            verified=True,
        )
    except Exception as error:
        try:
            connection.rollback()
        except Exception:
            pass
        if not published and cursor is not None and created_staging:
            cleanup_errors = []
            for table_name in reversed(created_staging):
                try:
                    cursor.execute(f"DROP TABLE {quote_identifier(table_name)}")
                except Exception as cleanup_error:  # keep cleanup limited to our exact names
                    cleanup_errors.append(f"{table_name}: {cleanup_error}")
            try:
                connection.commit()
            except Exception as cleanup_error:
                cleanup_errors.append(f"cleanup commit: {cleanup_error}")
            if cleanup_errors:
                raise RuntimeError(
                    f"MySQL import failed: {error}. Staging cleanup was incomplete: "
                    + "; ".join(cleanup_errors)
                ) from error
        raise
    finally:
        if cursor is not None:
            try:
                cursor.close()
            finally:
                connection.close()
        else:
            connection.close()


def _staging_mapping(final_names: tuple[str, ...], existing_names: set[str]) -> dict[str, str]:
    """Generate unique MySQL-safe staging identifiers under the 64-char limit."""
    existing_names_folded = {name.casefold() for name in existing_names}
    for _ in range(8):
        token = uuid4().hex[:20]
        mapping = {name: f"dfstage_{token}_{index}" for index, name in enumerate(final_names)}
        if not ({name.casefold() for name in mapping.values()} & existing_names_folded):
            return mapping
    raise RuntimeError("Could not allocate unique MySQL staging table names")


def _staging_copy(schema, table_data, mapping):
    staged_schema = deepcopy(schema)
    renamed_tables = {}
    foreign_keys = []
    for final_name, table in staged_schema.tables.items():
        staged_name = mapping[final_name]
        table.name = staged_name
        explicit_columns = set()
        for index, constraint in enumerate(table.foreign_keys, start=1):
            referenced_table = mapping.get(constraint.referenced_table, constraint.referenced_table)
            staging_constraint = replace(
                constraint,
                name=_constraint_name(staged_name, index),
                referenced_table=referenced_table,
            )
            foreign_keys.append((staged_name, staging_constraint))
            explicit_columns.update(constraint.columns)
        for index, column in enumerate(table.columns, start=1):
            if column.is_foreign_key and column.references:
                parsed = _parse_reference(column.references)
                if parsed and column.name not in explicit_columns:
                    referenced_table, referenced_column = parsed
                    foreign_keys.append((staged_name, ForeignKeyConstraint(
                        name=_constraint_name(staged_name, len(foreign_keys) + index),
                        columns=(column.name,),
                        referenced_table=mapping.get(referenced_table, referenced_table),
                        referenced_columns=(referenced_column,),
                        on_delete=column.on_delete,
                        on_update=column.on_update,
                    )))
            column.is_foreign_key = False
            column.references = None
            column.on_delete = None
            column.on_update = None
        table.foreign_keys.clear()
        renamed_tables[staged_name] = table
    staged_schema.tables = renamed_tables
    staged_data = {
        mapping[table_name]: rows
        for table_name, rows in table_data.items()
        if table_name in mapping
    }
    return staged_schema, staged_data, foreign_keys


def _add_foreign_key_sql(table_name: str, foreign_key: ForeignKeyConstraint) -> str:
    from engine.sql_generator import _foreign_key_actions

    columns = ", ".join(quote_identifier(name) for name in foreign_key.columns)
    referenced_columns = ", ".join(quote_identifier(name) for name in foreign_key.referenced_columns)
    actions = _foreign_key_actions(foreign_key.on_delete, foreign_key.on_update)
    return (
        f"ALTER TABLE {quote_identifier(table_name)} "
        f"ADD CONSTRAINT {quote_identifier(foreign_key.name)} FOREIGN KEY ({columns}) "
        f"REFERENCES {quote_identifier(foreign_key.referenced_table)}({referenced_columns}){actions}"
    )


def _dependency_order(schema: RelationalSchema) -> list[str]:
    """Topologically order local tables for FK-safe inserts; reject FK cycles."""
    names = list(schema.tables)
    dependencies = {name: set() for name in names}
    for table_name, table in schema.tables.items():
        for foreign_key in table.foreign_keys:
            if foreign_key.referenced_table in dependencies and foreign_key.referenced_table != table_name:
                dependencies[table_name].add(foreign_key.referenced_table)
        explicit_columns = {
            column for foreign_key in table.foreign_keys for column in foreign_key.columns
        }
        for column in table.columns:
            if column.is_foreign_key and column.name not in explicit_columns and column.references:
                reference = _parse_reference(column.references)
                if reference and reference[0] in dependencies and reference[0] != table_name:
                    dependencies[table_name].add(reference[0])

    ordered = []
    while dependencies:
        ready = [name for name in names if name in dependencies and not dependencies[name]]
        if not ready:
            cycle = ", ".join(sorted(dependencies))
            raise ValueError(
                "Cannot safely insert tables with cyclic foreign-key dependencies: " + cycle
            )
        for name in ready:
            ordered.append(name)
            del dependencies[name]
        for required_by in dependencies.values():
            required_by.difference_update(ready)
    return ordered


def _parse_reference(reference: str) -> tuple[str, str] | None:
    match = _REFERENCE_PATTERN.fullmatch(reference.strip())
    if not match:
        return None
    return match.group(1).strip(), match.group(2).strip()


def _constraint_name(table_name: str, index: int) -> str:
    name = f"fk_{table_name}_{index}"
    if len(name) <= 64:
        return name
    suffix = sha1(name.encode("utf-8")).hexdigest()[:8]
    return name[:55] + "_" + suffix
