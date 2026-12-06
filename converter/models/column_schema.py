"""Column schema metadata."""

from dataclasses import dataclass
from enum import Enum


class SqlType(Enum):
    INTEGER = "INTEGER"
    BIGINT = "BIGINT"
    DECIMAL = "DECIMAL"
    BOOLEAN = "BOOLEAN"
    TIMESTAMP = "TIMESTAMP"
    VARCHAR = "VARCHAR(255)"
    TEXT = "TEXT"
    MEDIUMTEXT = "MEDIUMTEXT"
    LONGTEXT = "LONGTEXT"


@dataclass
class ColumnSchema:
    name: str
    sql_type: SqlType
    nullable: bool = True
    is_primary_key: bool = False
    is_foreign_key: bool = False
    references: str | None = None
    varchar_length: int | None = None
    decimal_precision: int | None = None
    decimal_scale: int | None = None
    on_delete: str | None = None
    on_update: str | None = None


@dataclass(frozen=True)
class CheckConstraint:
    name: str
    column: str
    operator: str
    value: str | int | float | bool


@dataclass(frozen=True)
class IndexSchema:
    name: str
    columns: tuple[str, ...]
    unique: bool = False


@dataclass(frozen=True)
class ForeignKeyConstraint:
    name: str
    columns: tuple[str, ...]
    referenced_table: str
    referenced_columns: tuple[str, ...]
    on_delete: str | None = None
    on_update: str | None = None
