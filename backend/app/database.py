"""Engine/session setup. SQLite for dev by default; set DATABASE_URL to a
PostgreSQL DSN for production (schema is portable — no SQLite-specific SQL).
WAL mode keeps reads non-blocking while the ingestion loop writes."""
import logging

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker, declarative_base

from .config import DATABASE_URL, DB_MAX_OVERFLOW, DB_POOL_SIZE

if DATABASE_URL.startswith("sqlite"):
    engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False}, pool_pre_ping=True)
else:
    # Hosted Postgres (Supabase / Railway / Neon): small pool, recycle connections before the
    # pooler drops idle ones, fail fast instead of hanging when the database is unreachable.
    engine = create_engine(DATABASE_URL, pool_pre_ping=True, pool_size=DB_POOL_SIZE,
                           max_overflow=DB_MAX_OVERFLOW, pool_recycle=300, pool_timeout=30,
                           connect_args={"connect_timeout": 10,
                                         "application_name": "memecoin-radar-api"})

if DATABASE_URL.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

log = logging.getLogger("radar.db")
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
Base = declarative_base()


# Columns added after their table first shipped: {table: [(name, postgres type, sqlite type)]}.
_ADDED_COLUMNS = {
    "verdict_outcomes": [("ret_12h", "DOUBLE PRECISION", "FLOAT"), ("judge_h", "INTEGER", "INTEGER"),
                         ("ret_judge", "DOUBLE PRECISION", "FLOAT"), ("max_up_judge", "DOUBLE PRECISION", "FLOAT"),
                         ("max_dd_judge", "DOUBLE PRECISION", "FLOAT"),
                         ("liq_change_judge", "DOUBLE PRECISION", "FLOAT")],
    "token_risk_checks": [("top1_wallet_pct", "DOUBLE PRECISION", "FLOAT"),
                          ("top10_wallet_pct", "DOUBLE PRECISION", "FLOAT"),
                          ("excluded_pct", "DOUBLE PRECISION", "FLOAT"),
                          ("token_extensions", "VARCHAR(200)", "VARCHAR(200)"),
                          ("transfer_fee_bps", "INTEGER", "INTEGER"),
                          ("transfer_fee_mutable", "BOOLEAN", "BOOLEAN"),
                          ("exit_sol_in", "DOUBLE PRECISION", "FLOAT"),
                          ("exit_buy_route", "BOOLEAN", "BOOLEAN"),
                          ("exit_sell_route", "BOOLEAN", "BOOLEAN"),
                          ("exit_round_trip_loss_pct", "DOUBLE PRECISION", "FLOAT"),
                          ("exit_route", "VARCHAR(120)", "VARCHAR(120)"),
                          ("exit_error", "VARCHAR(200)", "VARCHAR(200)")],
    "paper_positions": [("trough_price", "DOUBLE PRECISION", "FLOAT")],
    "strategy_proposals": [("origin", "VARCHAR(8)", "VARCHAR(8)"),
                           ("decided_by", "VARCHAR(8)", "VARCHAR(8)"),
                           ("grok_json", "JSON", "JSON")],
    "demo_accounts": [("halt_until", "INTEGER", "INTEGER"),
                      ("halt_reason", "VARCHAR(16)", "VARCHAR(16)"),
                      ("strategy_key", "VARCHAR(32)", "VARCHAR(32)")],
    "risk_events": [("telegram_sent", "BOOLEAN", "BOOLEAN"),
                    ("ai_note", "VARCHAR(600)", "VARCHAR(600)")],
    "tokens": [("discovery_source", "VARCHAR(16)", "VARCHAR(16)"),
               ("launch_alert", "VARCHAR(8)", "VARCHAR(8)")],
}

# create_all() never adds indexes to tables that already exist.
_ADDED_INDEXES = [
    # paper retention checks "does any timeline event still point at this signal?" each tick
    ("paper_trade_events", "ix_paper_trade_events_signal_id",
     "CREATE INDEX IF NOT EXISTS ix_paper_trade_events_signal_id ON paper_trade_events (signal_id)"),
]
# Columns fixed or added directly (not via _ADDED_COLUMNS): {table: [(name, postgres type)]}
_PG_EXTRA_COLUMNS = {"token_risk_checks": [("holders_count", "INTEGER"),
                                           ("holders_capped", "BOOLEAN DEFAULT FALSE")]}


def _add_indexes(conn) -> None:
    from sqlalchemy import inspect, text
    insp = inspect(conn)
    for table, _name, ddl in _ADDED_INDEXES:
        if insp.has_table(table):            # create_all() makes it with the index when missing
            conn.execute(text(ddl))


def migrate_postgres() -> None:
    """create_all() never alters tables that already exist. Fix columns that were
    created too narrow in earlier versions and add newer columns (idempotent).
    On SQLite only the added columns are handled."""
    from sqlalchemy import inspect
    if engine.dialect.name == "sqlite":
        insp = inspect(engine)
        with engine.begin() as conn:
            for table, cols in _ADDED_COLUMNS.items():
                if not insp.has_table(table):
                    continue
                have = {c["name"] for c in insp.get_columns(table)}
                for name, _, sqlite_type in cols:
                    if name not in have:
                        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {sqlite_type}"))
            _add_indexes(conn)
        return
    if engine.dialect.name != "postgresql":
        return
    with engine.connect() as conn:          # catalog reads only: no table locks
        cols = {}
        for table, column, dtype in conn.execute(text(
                "SELECT table_name, column_name, data_type FROM information_schema.columns "
                "WHERE table_schema = current_schema()")):
            cols.setdefault(table, {})[column] = dtype
        indexes = {r[0] for r in conn.execute(text(
            "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()"))}
    todo = postgres_ddl_needed(cols, indexes)
    if not todo:
        return                              # the usual deploy: nothing to change, no locks taken
    log.info("schema: %d change(s) to apply", len(todo))
    for ddl in todo:
        run_ddl_with_retry(ddl)


def postgres_ddl_needed(cols: dict[str, dict[str, str]], indexes: set[str]) -> list[str]:
    """The schema changes still missing, given the live columns {table: {column: data_type}} and
    index names. ALTER TABLE takes the strongest table lock even when it has nothing to do, and
    the previous server is still reading those tables during a deploy, so running every ALTER
    on every start deadlocked the two. Only what is actually missing is returned."""
    todo = []
    created = (cols.get("tokens") or {}).get("token_created_at")
    if created is not None and created != "bigint":
        # epoch-milliseconds (~1.7e12) overflows a 32-bit INTEGER on Postgres
        todo.append("ALTER TABLE tokens ALTER COLUMN token_created_at TYPE BIGINT")
    wanted = {t: [(n, pg) for n, pg, _ in c] for t, c in _ADDED_COLUMNS.items()}
    for table, extra in _PG_EXTRA_COLUMNS.items():
        wanted.setdefault(table, []).extend(extra)
    for table, columns in wanted.items():
        have = cols.get(table)
        if have is None:                    # create_all() makes missing tables complete
            continue
        for name, pg_type in columns:
            if name not in have:
                todo.append(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {name} {pg_type}")
    for table, name, ddl in _ADDED_INDEXES:
        if table in cols and name not in indexes:
            todo.append(ddl)
    return todo


DDL_LOCK_TIMEOUT = "5s"
DDL_TRIES = 6


def run_ddl_with_retry(ddl: str, tries: int = DDL_TRIES, sleep=None, eng=None) -> None:
    """One schema change in its own short transaction. It waits at most DDL_LOCK_TIMEOUT for its
    lock instead of queueing behind (and in front of) the old server's queries, and retries a
    lock timeout or deadlock with a growing pause. Other errors are raised at once."""
    import time
    from sqlalchemy.exc import OperationalError
    sleep = sleep or time.sleep
    eng = eng or engine
    for attempt in range(1, tries + 1):
        try:
            with eng.begin() as conn:
                conn.execute(text(f"SET LOCAL lock_timeout = '{DDL_LOCK_TIMEOUT}'"))
                conn.execute(text(ddl))
            log.info("schema: applied %s", ddl)
            return
        except OperationalError as exc:
            code = getattr(getattr(exc, "orig", None), "pgcode", None)
            if code not in ("55P03", "40P01") or attempt == tries:   # lock_not_available, deadlock
                raise
            log.warning("schema: %s waiting for a lock (try %d/%d)", ddl[:60], attempt, tries)
            sleep(min(30, 2 * attempt))


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
