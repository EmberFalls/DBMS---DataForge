"""Safety tests for the MySQL staging publisher using a connector fake."""

import re

import pytest
import mysql.connector

from database.db_loader import TableConflictError, load_mysql
from models.column_schema import ColumnSchema, ForeignKeyConstraint, SqlType
from models.relational_schema import RelationalSchema
from models.table_schema import TableSchema


class FakeCursor:
    def __init__(self, connection, *, existing=(), fail_insert=False):
        self.connection = connection
        self.existing = set(existing)
        self.tables = set(existing)
        self.row_counts = {}
        self.fail_insert = fail_insert
        self.statements = []
        self.insert_order = []
        self.dropped = []
        self.last_rows = None
        self.closed = False

    def execute(self, statement, params=None):
        self.statements.append(statement)
        if statement == "SHOW TABLES":
            self.last_rows = [(name,) for name in sorted(self.tables)]
            return
        if statement.startswith("CREATE TABLE "):
            name = re.search(r"CREATE TABLE `([^`]+)`", statement).group(1)
            self.tables.add(name)
            self.row_counts[name] = 0
            return
        if statement.startswith("SELECT COUNT(*) FROM "):
            name = re.search(r"FROM `([^`]+)`", statement).group(1)
            self.last_rows = [(self.row_counts[name],)]
            return
        if statement.startswith("RENAME TABLE "):
            for old_name, new_name in re.findall(r"`([^`]+)`\s+TO\s+`([^`]+)`", statement):
                assert old_name in self.tables
                assert new_name not in self.tables
                self.tables.remove(old_name)
                self.tables.add(new_name)
                self.row_counts[new_name] = self.row_counts.pop(old_name)
            return
        if statement.startswith("DROP TABLE "):
            name = re.search(r"DROP TABLE `([^`]+)`", statement).group(1)
            self.dropped.append(name)
            self.tables.discard(name)
            self.row_counts.pop(name, None)

    def executemany(self, statement, rows):
        if self.fail_insert:
            raise RuntimeError("simulated insert failure")
        name = re.search(r"INSERT INTO `([^`]+)`", statement).group(1)
        self.insert_order.append(name)
        self.row_counts[name] += len(rows)

    def fetchall(self):
        return self.last_rows

    def fetchone(self):
        return self.last_rows[0]

    def close(self):
        self.closed = True


class FakeConnection:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.fake_cursor = FakeCursor(self)
        self.commits = 0
        self.rollbacks = 0
        self.closed = False

    def cursor(self):
        return self.fake_cursor

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True


def _schema_and_data():
    schema = RelationalSchema()
    parent = TableSchema(
        name="students",
        columns=[ColumnSchema("id", SqlType.INTEGER, nullable=False)],
        primary_key=("id",),
    )
    child = TableSchema(
        name="students_orders",
        columns=[
            ColumnSchema("order_id", SqlType.INTEGER, nullable=False),
            ColumnSchema("students_id", SqlType.INTEGER, nullable=False, is_foreign_key=True,
                         references="students(id)"),
        ],
        primary_key=("order_id",),
        foreign_keys=[ForeignKeyConstraint(
            "fk_students_orders_students", ("students_id",), "students", ("id",)
        )],
    )
    schema.add_table(parent)
    schema.add_table(child)
    # Deliberately pass the child first to check the loader's dependency ordering.
    data = {
        "students_orders": [{"order_id": 20, "students_id": 2}],
        "students": [{"id": 2}],
    }
    return schema, data


def _install_connection(monkeypatch, connection):
    monkeypatch.setattr(mysql.connector, "connect", lambda **kwargs: connection)


def test_load_uses_staging_verifies_rows_and_publishes_in_parent_order(monkeypatch):
    schema, data = _schema_and_data()
    connection = FakeConnection()
    _install_connection(monkeypatch, connection)

    result = load_mysql(
        schema, data, host="localhost", port=3306, user="test_user",
        password="secret", database="dataforge",
    )

    assert result.created_tables == ("students", "students_orders")
    assert result.row_counts == {"students": 1, "students_orders": 1}
    assert result.verified is True
    cursor = connection.fake_cursor
    rename_statement = next(s for s in cursor.statements if s.startswith("RENAME TABLE"))
    staged_to_final = {
        stage: final
        for stage, final in re.findall(r"`([^`]+)`\s+TO\s+`([^`]+)`", rename_statement)
    }
    assert [staged_to_final[name] for name in cursor.insert_order] == [
        "students", "students_orders",
    ]
    assert cursor.tables.issuperset({"students", "students_orders"})
    assert not any(name.startswith("dfstage_") for name in cursor.tables)
    alter_statements = [s for s in cursor.statements if s.startswith("ALTER TABLE")]
    assert len(alter_statements) == 1
    assert "REFERENCES `dfstage_" in alter_statements[0]
    assert cursor.statements.index(alter_statements[0]) > cursor.statements.index(
        next(s for s in cursor.statements if s.startswith("SELECT COUNT(*)"))
    )
    rename_statements = [s for s in cursor.statements if s.startswith("RENAME TABLE")]
    assert len(rename_statements) == 1
    assert connection.closed


def test_existing_destination_table_fails_without_dropping_it(monkeypatch):
    schema, data = _schema_and_data()
    connection = FakeConnection()
    connection.fake_cursor.tables.add("students")
    _install_connection(monkeypatch, connection)

    with pytest.raises(TableConflictError, match="already exist"):
        load_mysql(
            schema, data, host="localhost", port=3306, user="test_user",
            password="secret", database="dataforge",
        )

    assert connection.fake_cursor.tables == {"students"}
    assert connection.fake_cursor.dropped == []
    assert not any(s.startswith("CREATE TABLE") for s in connection.fake_cursor.statements)


def test_destination_conflict_check_is_case_insensitive(monkeypatch):
    schema, data = _schema_and_data()
    connection = FakeConnection()
    connection.fake_cursor.tables.add("Students")
    _install_connection(monkeypatch, connection)

    with pytest.raises(TableConflictError, match="students"):
        load_mysql(
            schema, data, host="localhost", port=3306, user="test_user",
            password="secret", database="dataforge",
        )

    assert connection.fake_cursor.tables == {"Students"}
    assert connection.fake_cursor.dropped == []


def test_failed_insert_cleans_only_staging_tables(monkeypatch):
    schema, data = _schema_and_data()
    connection = FakeConnection()
    connection.fake_cursor.tables.add("unrelated_user_table")
    connection.fake_cursor.fail_insert = True
    _install_connection(monkeypatch, connection)

    with pytest.raises(RuntimeError, match="simulated insert failure"):
        load_mysql(
            schema, data, host="localhost", port=3306, user="test_user",
            password="secret", database="dataforge",
        )

    assert connection.fake_cursor.tables == {"unrelated_user_table"}
    assert len(connection.fake_cursor.dropped) == 2
    assert all(name.startswith("dfstage_") for name in connection.fake_cursor.dropped)
    assert connection.rollbacks == 1
    assert connection.closed


def test_composite_foreign_key_is_added_as_one_constraint(monkeypatch):
    schema = RelationalSchema()
    schema.add_table(TableSchema(
        name="departments",
        columns=[
            ColumnSchema("tenant_id", SqlType.INTEGER, nullable=False),
            ColumnSchema("department_id", SqlType.INTEGER, nullable=False),
        ],
        primary_key=("tenant_id", "department_id"),
    ))
    schema.add_table(TableSchema(
        name="employees",
        columns=[
            ColumnSchema("employee_id", SqlType.INTEGER, nullable=False),
            ColumnSchema("tenant_id", SqlType.INTEGER, nullable=False, is_foreign_key=True),
            ColumnSchema("department_id", SqlType.INTEGER, nullable=False, is_foreign_key=True),
        ],
        primary_key=("employee_id",),
        foreign_keys=[ForeignKeyConstraint(
            "fk_employee_department", ("tenant_id", "department_id"),
            "departments", ("tenant_id", "department_id"),
        )],
    ))
    data = {
        "departments": [{"tenant_id": 5, "department_id": 12}],
        "employees": [{"employee_id": 9, "tenant_id": 5, "department_id": 12}],
    }
    connection = FakeConnection()
    _install_connection(monkeypatch, connection)

    result = load_mysql(
        schema, data, host="localhost", port=3306, user="test_user",
        password="secret", database="dataforge",
    )

    assert result.verified
    alter = next(s for s in connection.fake_cursor.statements if s.startswith("ALTER TABLE"))
    assert "FOREIGN KEY (`tenant_id`, `department_id`)" in alter
    assert "REFERENCES `dfstage_" in alter
    assert "(`tenant_id`, `department_id`)" in alter
