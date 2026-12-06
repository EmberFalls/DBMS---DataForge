"""Table schema metadata."""

from dataclasses import dataclass, field

from models.column_schema import (
    CheckConstraint,
    ColumnSchema,
    ForeignKeyConstraint,
    IndexSchema,
)


@dataclass
class TableSchema:
    name: str
    columns: list[ColumnSchema] = field(default_factory=list)
    primary_key: tuple[str, ...] = ()
    candidate_keys: list[tuple[str, ...]] = field(default_factory=list)
    unique_constraints: list[tuple[str, ...]] = field(default_factory=list)
    check_constraints: list[CheckConstraint] = field(default_factory=list)
    indexes: list[IndexSchema] = field(default_factory=list)
    foreign_keys: list[ForeignKeyConstraint] = field(default_factory=list)

    def add_column(self, column: ColumnSchema) -> None:
        self.columns.append(column)

    def get_primary_key(self) -> ColumnSchema | None:
        if self.primary_key:
            return next((column for column in self.columns
                         if column.name == self.primary_key[0]), None)
        return next((column for column in self.columns if column.is_primary_key), None)

    def get_primary_key_columns(self) -> tuple[str, ...]:
        if self.primary_key:
            return self.primary_key
        return tuple(column.name for column in self.columns if column.is_primary_key)
