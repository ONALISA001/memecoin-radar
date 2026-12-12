"""FastAPI application entry point.

- Serves the REST API on :8000 (bind 0.0.0.0 — the Next.js dev server proxies
  /api/* here server-side; the browser never reaches this process directly).
- Runs the ingestion scheduler from FastAPI lifespan (production: lift tick()
  into a Celery beat worker — see docs/ARCHITECTURE.md).
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware

from .config import (CORS_ORIGINS, DATABASE_URL_SAFE, DEMO_MODE, INGEST_INTERVAL_SECONDS,
                     JWT_SECRET_IS_EPHEMERAL, KEEP_AWAKE, KEEP_AWAKE_MINUTES, KEEP_AWAKE_URL, OWNER_KEY,
                     STALE_AFTER_MIN, WATCHDOG, WATCHDOG_RESTART_MIN)
from .database import Base, SessionLocal, engine, migrate_postgres
from .routers import data_api, paper_api, user_api
from .security import hash_password
from .services import ingestion

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("main")
# httpx logs every request URL at INFO, and provider URLs carry API keys (Helius puts
# ?api-key=... in the URL). Keep only its warnings so keys never reach the host's logs.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

# monotonic time of the last finished scheduler tick (crashed or not); the watchdog reads it
LAST_TICK_DONE = time.monotonic()


def _ensure_column(table: str, column: str, ddl: str):
    """Idempotent column add for live SQLite DBs (dev migrations)."""
    from sqlalchemy import text
    if engine.dialect.name != "sqlite":      # PRAGMA is SQLite-only; Postgres tables are created complete
        return
    with engine.begin() as conn:
        cols = {r[1] for r in conn.execute(text(f"PRAGMA table_info({table})"))}
        if column not in cols:
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {ddl}"))
            log.info("migrated: %s.%s added", table, column)


def ensure_schema_and_demo_user():
    from .models import User
    Base.metadata.create_all(engine)
    migrate_postgres()
    try:
        _ensure_column("trend_scores", "kind", "kind VARCHAR(8) DEFAULT 'live'")
        # v3 intelligence events (additive, idempotent)
        for col, ddl in [
            ("category", "category VARCHAR(16)"), ("importance", "importance VARCHAR(8)"),
            ("importance_score", "importance_score INTEGER DEFAULT 0"),
            ("confidence", "confidence INTEGER DEFAULT 0"),
            ("signal_text", "signal_text VARCHAR(300)"), ("why_json", "why_json JSON"),
            ("concern", "concern VARCHAR(300)"), ("chain_json", "chain_json JSON"),
            ("checklist_json", "checklist_json JSON"),
        ]:
            _ensure_column("signal_events", col, ddl)
        _ensure_column("tokens", "new_token_evented", "new_token_evented BOOLEAN DEFAULT 0")
        _ensure_column("token_risk_checks", "holders_count", "holders_count INTEGER")
        _ensure_column("token_risk_checks", "holders_capped", "holders_capped BOOLEAN DEFAULT 0")
    except Exception as exc:
        log.warning("column migration failed (non-fatal): %s", exc)
    with SessionLocal() as db:
        from sqlalchemy import select
        exists = db.execute(select(User).where(User.email == "demo@memecoin.radar")).scalar_one_or_none()
        if not exists:
            db.add(User(email="demo@memecoin.radar",
                        password_hash=hash_password("radar-demo-2026"),
                        api_token="demo"))
            db.commit()
            log.info("demo user created")


async def keep_awake_loop():
    """Free web services (Render) sleep after ~15 min without inbound requests, which would
    stop the ingestion loop. Ping our own public URL so the service keeps collecting data.
    Uses only a cheap GET / (no database). Off when KEEP_AWAKE=0 or no public URL is known."""
    if not (KEEP_AWAKE and KEEP_AWAKE_URL):
        return
    import httpx
    log.info("keep-awake: pinging %s every %g min", KEEP_AWAKE_URL, KEEP_AWAKE_MINUTES)
    async with httpx.AsyncClient(timeout=20) as client:
        while True:
            await asyncio.sleep(KEEP_AWAKE_MINUTES * 60)
            try:
                r = await client.get(KEEP_AWAKE_URL + "/")
                if r.status_code >= 400:
                    log.warning("keep-awake ping returned %s", r.status_code)
            except Exception as exc:  # noqa: BLE001  a failed ping must never stop the app
                log.warning("keep-awake ping failed: %s", exc)


async def scheduler_loop():
    # first tick happens immediately so fresh data appears right after boot
    global LAST_TICK_DONE
    from .services.backfill_scores import run_retro_backfill
    ticks = 0
    while True:
        try:
            stats = await ingestion.tick()
            log.info("tick: %s", stats)
            ticks += 1
            if ticks == 2:
                # bootstrap the calibration window once, off the hot path
                try:
                    res = await asyncio.to_thread(run_retro_backfill)
                    log.info("retro backfill: %s", res)
                except Exception:
                    log.exception("retro backfill failed")
        except Exception:
            log.exception("tick crashed")
        LAST_TICK_DONE = time.monotonic()
        await asyncio.sleep(INGEST_INTERVAL_SECONDS)


async def watchdog_loop():
    """If no scheduler tick has finished for WATCHDOG_RESTART_MIN minutes the loop is stuck
    (a hung request, a dead task). Exit so the host restarts the service, instead of
    serving old data for days. On by default on Railway/Render, off locally."""
    if not WATCHDOG:
        return
    limit = WATCHDOG_RESTART_MIN * 60
    while True:
        await asyncio.sleep(60)
        idle = time.monotonic() - LAST_TICK_DONE
        if idle > limit:
            log.error("watchdog: no scheduler tick for %.0f min; exiting so the host restarts us",
                      idle / 60)
            logging.shutdown()
            os._exit(1)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if JWT_SECRET_IS_EPHEMERAL:
        log.warning("JWT_SECRET not set: using a random per-process secret "
                    "(logins reset on restart). Set JWT_SECRET in Railway > Variables.")
    if not OWNER_KEY:
        log.warning("OWNER_KEY not set: nobody can log in as owner, so the app is read-only.")
    log.info("database: %s", DATABASE_URL_SAFE)       # password masked
    log.info("access: visitors=%s, owner login=%s",
             "read-only" if DEMO_MODE else "off", "on" if OWNER_KEY else "off")
    ensure_schema_and_demo_user()
    task = asyncio.create_task(scheduler_loop())
    awake = asyncio.create_task(keep_awake_loop())
    dog = asyncio.create_task(watchdog_loop())
    from .services import launch_radar
    radar = [asyncio.create_task(launch_radar.stream_loop()), asyncio.create_task(launch_radar.enrich_loop())]
    from .config import TREND_PAPER_ENABLED
    if TREND_PAPER_ENABLED:
        from .paper import trend
        radar.append(asyncio.create_task(trend.loop(SessionLocal)))
    yield
    task.cancel()
    awake.cancel()
    dog.cancel()
    for t in radar:
        t.cancel()


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """§22 secure headers on every response."""
    async def dispatch(self, request, call_next):
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Cache-Control"] = "no-store"
        return resp


app = FastAPI(title="MemeCoin Radar API", version="0.1.0", lifespan=lifespan,
              docs_url="/docs" if True else None)

# CORS: the Next.js frontend proxies /api/* server-side, so browsers never call
# this API cross-origin. Only origins listed in CORS_ORIGINS are allowed.
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(SecurityHeadersMiddleware)

app.include_router(data_api.router, prefix="/api", tags=["data"])
app.include_router(user_api.router, prefix="/api", tags=["user"])
app.include_router(paper_api.router, prefix="/api", tags=["paper"])


@app.get("/")
def root():
    return {"ok": True, "service": "memecoin-radar-api", "docs": "/docs"}


@app.get("/health")
def health():
    """Deploy health: database reachable, data freshness and database size (free plans are
    small: Supabase 500 MB). Not used by keep-awake pings, which hit the cheaper GET /."""
    import time as _t
    from sqlalchemy import func, select, text
    from .models import TrendScore
    out: dict = {"ok": True}
    try:
        with SessionLocal() as db:
            latest = db.execute(select(func.max(TrendScore.ts))).scalar()
            age = None if latest is None else int(_t.time()) - int(latest)
            out["last_score_age_s"] = age
            # stale = the radar is not collecting; the API still answers, so ok stays a
            # database check and "stale" tells a monitor that the data has stopped.
            out["stale"] = age is None or age > STALE_AFTER_MIN * 60
            if engine.dialect.name == "postgresql":
                size = db.execute(text("SELECT pg_database_size(current_database())")).scalar()
                out["db_size_mb"] = round((size or 0) / 1e6, 1)
            out["db"] = engine.dialect.name
    except Exception as exc:  # noqa: BLE001
        log.warning("health check: database error: %s", exc)
        out.update(ok=False, error=f"database unreachable ({type(exc).__name__})")
    return out
