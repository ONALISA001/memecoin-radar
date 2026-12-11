"""Startup schema changes on Postgres: only what is missing, each with a lock timeout and retries."""
import contextlib

import pytest
from sqlalchemy.exc import OperationalError

from app import database as D


def _full_schema() -> dict[str, dict[str, str]]:
    cols = {"tokens": {"token_created_at": "bigint"}}
    for table, columns in D._ADDED_COLUMNS.items():
        cols.setdefault(table, {}).update({n: "x" for n, _, _ in columns})
    for table, columns in D._PG_EXTRA_COLUMNS.items():
        cols.setdefault(table, {}).update({n: "x" for n, _ in columns})
    for table, _, _ in D._ADDED_INDEXES:
        cols.setdefault(table, {})
    return cols


def test_nothing_to_do_on_an_up_to_date_database():
    """The usual deploy: no ALTER TABLE at all, so no table locks to deadlock on."""
    indexes = {name for _, name, _ in D._ADDED_INDEXES}
    assert D.postgres_ddl_needed(_full_schema(), indexes) == []


def test_only_missing_changes_are_returned():
    cols = _full_schema()
    del cols["paper_positions"]["trough_price"]
    cols["tokens"]["token_created_at"] = "integer"
    del cols["strategy_proposals"]                     # table missing: create_all() makes it whole
    todo = D.postgres_ddl_needed(cols, set())
    assert todo == [
        "ALTER TABLE tokens ALTER COLUMN token_created_at TYPE BIGINT",
        "ALTER TABLE paper_positions ADD COLUMN IF NOT EXISTS trough_price DOUBLE PRECISION",
        D._ADDED_INDEXES[0][2],
    ]


class _Lock(Exception):
    def __init__(self, code):
        self.pgcode = code


class _Conn:
    def __init__(self, log):
        self.log = log

    def execute(self, stmt):
        self.log.append(str(stmt))


class _Engine:
    """begin() fails with the given pg error codes, in order, then succeeds."""

    def __init__(self, failures):
        self.failures, self.statements = list(failures), []

    @contextlib.contextmanager
    def begin(self):
        if self.failures:
            code = self.failures.pop(0)
            raise OperationalError("ddl", {}, _Lock(code))
        yield _Conn(self.statements)


def test_lock_timeouts_and_deadlocks_are_retried():
    eng, waits = _Engine(["55P03", "40P01"]), []
    D.run_ddl_with_retry("ALTER TABLE x ADD COLUMN y INTEGER", sleep=waits.append, eng=eng)
    assert waits == [2, 4]
    assert eng.statements == [f"SET LOCAL lock_timeout = '{D.DDL_LOCK_TIMEOUT}'",
                              "ALTER TABLE x ADD COLUMN y INTEGER"]


def test_other_errors_and_running_out_of_tries_raise():
    with pytest.raises(OperationalError):
        D.run_ddl_with_retry("ALTER TABLE x", sleep=lambda s: None, eng=_Engine(["42P01"]))   # not a lock error
    with pytest.raises(OperationalError):
        D.run_ddl_with_retry("ALTER TABLE x", tries=3, sleep=lambda s: None,
                             eng=_Engine(["55P03"] * 3))
