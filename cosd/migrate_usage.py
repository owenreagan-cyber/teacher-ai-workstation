"""Usage schema (P1-S3b-1): mission limits, model prices and the usage ledger (storage only).

The tables live in the same SQLite file as the task tables and are versioned by their own key in
``schema_meta`` (``usage_schema_version``), the way the device tables are. The global
``schema_version`` stays at 3, so nothing that pins schema version 3 is touched.

The whole migration is one explicit ``BEGIN IMMEDIATE`` transaction of single ``execute`` calls and
the version key is written by the last statement of that same transaction. A failure anywhere rolls
the file back to exactly what it was. It never uses ``executescript``. Every statement is idempotent,
so a re-run does nothing.

Decisions that shape this DDL (P1-S3b spec, accepted by Owen):

* Money is an integer number of micro-dollars. No floats anywhere.
* Every foreign key is ``ON DELETE RESTRICT``: history cannot be deleted by removing a parent.
* ``mission_limits``, ``model_prices`` and ``usage_ledger`` are append-only. UPDATE and DELETE are
  rejected by triggers, and so is ``INSERT OR REPLACE`` (which would skip the DELETE trigger).
* Every limit is NOT NULL with a CHECK greater than zero and a sane upper bound, so blank, zero,
  negative and "unlimited" are refused by the database itself, not only by the repository.
* A limit raise is a new revision of ``mission_limits`` and must name a sealed approval (D-018).
  This slice writes revision 1 only.
* A reservation cannot exist without mission limits, and a settlement or release must close a
  reservation of the same mission exactly once.
"""
from __future__ import annotations

import sqlite3

USAGE_SCHEMA_VERSION = 1
USAGE_SCHEMA_KEY = "usage_schema_version"

USAGE_STEPS: tuple[tuple[str | None, str], ...] = (
    # --- mission_limits ---------------------------------------------------------------------
    (
        None,
        """CREATE TABLE IF NOT EXISTS mission_limits (
    mission_id TEXT NOT NULL REFERENCES missions(mission_id) ON DELETE RESTRICT,
    revision INTEGER NOT NULL CHECK(typeof(revision) = 'integer' AND revision >= 1),
    preset TEXT NOT NULL CHECK(preset IN ('small','standard','large','custom')),
    max_cost_microusd INTEGER NOT NULL
        CHECK(typeof(max_cost_microusd) = 'integer' AND max_cost_microusd BETWEEN 1 AND 100000000000),
    max_tokens INTEGER NOT NULL
        CHECK(typeof(max_tokens) = 'integer' AND max_tokens BETWEEN 1 AND 10000000000),
    max_runtime_seconds INTEGER NOT NULL
        CHECK(typeof(max_runtime_seconds) = 'integer' AND max_runtime_seconds BETWEEN 1 AND 2592000),
    max_attempts INTEGER NOT NULL
        CHECK(typeof(max_attempts) = 'integer' AND max_attempts BETWEEN 1 AND 10000),
    deadline_at TEXT NOT NULL CHECK(typeof(deadline_at) = 'text' AND length(deadline_at) BETWEEN 20 AND 40),
    billing_mode TEXT NOT NULL CHECK(billing_mode IN ('subscription','api','local')),
    pool TEXT CHECK(pool IS NULL OR (typeof(pool) = 'text' AND length(pool) BETWEEN 1 AND 64)),
    pool_share_limit_pct INTEGER
        CHECK(pool_share_limit_pct IS NULL OR (typeof(pool_share_limit_pct) = 'integer' AND pool_share_limit_pct BETWEEN 1 AND 100)),
    reason TEXT NOT NULL DEFAULT '' CHECK(typeof(reason) = 'text' AND length(reason) <= 2000),
    approval_id TEXT REFERENCES approval_packets(approval_id) ON DELETE RESTRICT,
    created_by TEXT NOT NULL CHECK(typeof(created_by) = 'text' AND length(created_by) BETWEEN 1 AND 200),
    created_at TEXT NOT NULL CHECK(typeof(created_at) = 'text' AND length(created_at) BETWEEN 20 AND 40),
    PRIMARY KEY (mission_id, revision),
    CHECK(revision = 1 OR approval_id IS NOT NULL)
)""",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_mission_limits_no_update BEFORE UPDATE ON mission_limits "
        "BEGIN SELECT RAISE(ABORT, 'mission_limits are append-only'); END",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_mission_limits_no_delete BEFORE DELETE ON mission_limits "
        "BEGIN SELECT RAISE(ABORT, 'mission_limits are append-only'); END",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_mission_limits_no_replace BEFORE INSERT ON mission_limits "
        "WHEN EXISTS (SELECT 1 FROM mission_limits WHERE mission_id = NEW.mission_id AND revision = NEW.revision) "
        "BEGIN SELECT RAISE(ABORT, 'mission_limits are append-only'); END",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_mission_limits_revision_advances BEFORE INSERT ON mission_limits "
        "WHEN NEW.revision != COALESCE((SELECT MAX(revision) FROM mission_limits WHERE mission_id = NEW.mission_id), 0) + 1 "
        "BEGIN SELECT RAISE(ABORT, 'a limits revision must advance by one'); END",
    ),
    (
        None,
        "CREATE VIEW IF NOT EXISTS mission_limits_current AS "
        "SELECT l.* FROM mission_limits l "
        "WHERE l.revision = (SELECT MAX(x.revision) FROM mission_limits x WHERE x.mission_id = l.mission_id)",
    ),
    # --- model_prices -----------------------------------------------------------------------
    (
        None,
        """CREATE TABLE IF NOT EXISTS model_prices (
    price_id TEXT PRIMARY KEY CHECK(typeof(price_id) = 'text' AND length(price_id) BETWEEN 1 AND 128),
    provider TEXT NOT NULL CHECK(typeof(provider) = 'text' AND length(provider) BETWEEN 1 AND 120),
    model TEXT NOT NULL CHECK(typeof(model) = 'text' AND length(model) BETWEEN 1 AND 200),
    input_microusd_per_mtok INTEGER NOT NULL
        CHECK(typeof(input_microusd_per_mtok) = 'integer' AND input_microusd_per_mtok BETWEEN 0 AND 10000000000),
    output_microusd_per_mtok INTEGER NOT NULL
        CHECK(typeof(output_microusd_per_mtok) = 'integer' AND output_microusd_per_mtok BETWEEN 0 AND 10000000000),
    effective_from TEXT NOT NULL CHECK(typeof(effective_from) = 'text' AND length(effective_from) BETWEEN 20 AND 40),
    source TEXT NOT NULL CHECK(typeof(source) = 'text' AND length(source) BETWEEN 1 AND 500),
    created_by TEXT NOT NULL CHECK(typeof(created_by) = 'text' AND length(created_by) BETWEEN 1 AND 200),
    created_at TEXT NOT NULL CHECK(typeof(created_at) = 'text' AND length(created_at) BETWEEN 20 AND 40),
    UNIQUE (provider, model, effective_from)
)""",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_model_prices_no_update BEFORE UPDATE ON model_prices "
        "BEGIN SELECT RAISE(ABORT, 'model_prices are append-only'); END",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_model_prices_no_delete BEFORE DELETE ON model_prices "
        "BEGIN SELECT RAISE(ABORT, 'model_prices are append-only'); END",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_model_prices_no_replace BEFORE INSERT ON model_prices "
        "WHEN EXISTS (SELECT 1 FROM model_prices WHERE price_id = NEW.price_id "
        "OR (provider = NEW.provider AND model = NEW.model AND effective_from = NEW.effective_from)) "
        "BEGIN SELECT RAISE(ABORT, 'model_prices are append-only'); END",
    ),
    # --- usage_ledger -----------------------------------------------------------------------
    (
        None,
        """CREATE TABLE IF NOT EXISTS usage_ledger (
    entry_id TEXT PRIMARY KEY CHECK(typeof(entry_id) = 'text' AND length(entry_id) BETWEEN 1 AND 128),
    kind TEXT NOT NULL CHECK(kind IN ('reservation','settlement','release')),
    reservation_id TEXT REFERENCES usage_ledger(entry_id) ON DELETE RESTRICT,
    mission_id TEXT NOT NULL REFERENCES missions(mission_id) ON DELETE RESTRICT,
    task_id TEXT REFERENCES tasks(id) ON DELETE RESTRICT,
    attempt_id TEXT CHECK(attempt_id IS NULL OR (typeof(attempt_id) = 'text' AND length(attempt_id) BETWEEN 1 AND 128)),
    agent_slug TEXT NOT NULL CHECK(typeof(agent_slug) = 'text' AND length(agent_slug) BETWEEN 1 AND 64),
    provider TEXT NOT NULL CHECK(typeof(provider) = 'text' AND length(provider) BETWEEN 1 AND 120),
    model TEXT NOT NULL CHECK(typeof(model) = 'text' AND length(model) BETWEEN 1 AND 200),
    billing_mode TEXT NOT NULL CHECK(billing_mode IN ('subscription','api','local')),
    price_id TEXT REFERENCES model_prices(price_id) ON DELETE RESTRICT,
    tokens_in INTEGER NOT NULL CHECK(typeof(tokens_in) = 'integer' AND tokens_in BETWEEN 0 AND 100000000000),
    tokens_out INTEGER NOT NULL CHECK(typeof(tokens_out) = 'integer' AND tokens_out BETWEEN 0 AND 100000000000),
    cost_microusd INTEGER NOT NULL
        CHECK(typeof(cost_microusd) = 'integer' AND cost_microusd BETWEEN 0 AND 1000000000000),
    cost_confidence TEXT NOT NULL CHECK(cost_confidence IN ('measured','estimated','unknown')),
    elapsed_seconds INTEGER NOT NULL
        CHECK(typeof(elapsed_seconds) = 'integer' AND elapsed_seconds BETWEEN 0 AND 2592000),
    started_at TEXT CHECK(started_at IS NULL OR (typeof(started_at) = 'text' AND length(started_at) BETWEEN 20 AND 40)),
    ended_at TEXT CHECK(ended_at IS NULL OR (typeof(ended_at) = 'text' AND length(ended_at) BETWEEN 20 AND 40)),
    outcome TEXT NOT NULL DEFAULT '' CHECK(typeof(outcome) = 'text' AND length(outcome) <= 64),
    overrun INTEGER NOT NULL DEFAULT 0 CHECK(overrun IN (0, 1)),
    created_at TEXT NOT NULL CHECK(typeof(created_at) = 'text' AND length(created_at) BETWEEN 20 AND 40),
    CHECK((kind = 'reservation' AND reservation_id IS NULL) OR (kind != 'reservation' AND reservation_id IS NOT NULL)),
    CHECK(kind != 'release' OR (tokens_in = 0 AND tokens_out = 0 AND cost_microusd = 0)),
    CHECK(overrun = 0 OR kind = 'settlement')
)""",
    ),
    (
        None,
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_usage_ledger_closed_once ON usage_ledger(reservation_id) "
        "WHERE kind IN ('settlement','release')",
    ),
    (None, "CREATE INDEX IF NOT EXISTS idx_usage_ledger_mission ON usage_ledger(mission_id, kind)"),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_usage_ledger_no_update BEFORE UPDATE ON usage_ledger "
        "BEGIN SELECT RAISE(ABORT, 'usage_ledger is append-only'); END",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_usage_ledger_no_delete BEFORE DELETE ON usage_ledger "
        "BEGIN SELECT RAISE(ABORT, 'usage_ledger is append-only'); END",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_usage_ledger_no_replace BEFORE INSERT ON usage_ledger "
        "WHEN EXISTS (SELECT 1 FROM usage_ledger WHERE entry_id = NEW.entry_id) "
        "BEGIN SELECT RAISE(ABORT, 'usage_ledger is append-only'); END",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_usage_ledger_needs_limits BEFORE INSERT ON usage_ledger "
        "WHEN NEW.kind = 'reservation' "
        "AND NOT EXISTS (SELECT 1 FROM mission_limits WHERE mission_id = NEW.mission_id) "
        "BEGIN SELECT RAISE(ABORT, 'a reservation needs mission limits'); END",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_usage_ledger_closes_a_reservation BEFORE INSERT ON usage_ledger "
        "WHEN NEW.kind != 'reservation' AND NOT EXISTS ("
        "SELECT 1 FROM usage_ledger r WHERE r.entry_id = NEW.reservation_id "
        "AND r.kind = 'reservation' AND r.mission_id = NEW.mission_id) "
        "BEGIN SELECT RAISE(ABORT, 'a settlement or release must close a reservation of the same mission'); END",
    ),
    # --- derived totals (never stored, so they cannot drift) ---------------------------------
    (
        None,
        """CREATE VIEW IF NOT EXISTS mission_usage_totals AS
SELECT m.mission_id AS mission_id,
  COALESCE((SELECT SUM(e.cost_microusd) FROM usage_ledger e
            WHERE e.mission_id = m.mission_id AND e.kind = 'settlement'), 0) AS settled_cost_microusd,
  COALESCE((SELECT SUM(e.tokens_in + e.tokens_out) FROM usage_ledger e
            WHERE e.mission_id = m.mission_id AND e.kind = 'settlement'), 0) AS settled_tokens,
  COALESCE((SELECT SUM(e.elapsed_seconds) FROM usage_ledger e
            WHERE e.mission_id = m.mission_id AND e.kind = 'settlement'), 0) AS settled_runtime_seconds,
  COALESCE((SELECT SUM(r.cost_microusd) FROM usage_ledger r
            WHERE r.mission_id = m.mission_id AND r.kind = 'reservation'
              AND NOT EXISTS (SELECT 1 FROM usage_ledger c WHERE c.reservation_id = r.entry_id)), 0) AS reserved_cost_microusd,
  COALESCE((SELECT SUM(r.tokens_in + r.tokens_out) FROM usage_ledger r
            WHERE r.mission_id = m.mission_id AND r.kind = 'reservation'
              AND NOT EXISTS (SELECT 1 FROM usage_ledger c WHERE c.reservation_id = r.entry_id)), 0) AS reserved_tokens,
  COALESCE((SELECT SUM(r.elapsed_seconds) FROM usage_ledger r
            WHERE r.mission_id = m.mission_id AND r.kind = 'reservation'
              AND NOT EXISTS (SELECT 1 FROM usage_ledger c WHERE c.reservation_id = r.entry_id)), 0) AS reserved_runtime_seconds,
  (SELECT COUNT(*) FROM usage_ledger r
   WHERE r.mission_id = m.mission_id AND r.kind = 'reservation'
     AND NOT EXISTS (SELECT 1 FROM usage_ledger c WHERE c.reservation_id = r.entry_id AND c.kind = 'release')) AS attempts_used,
  (SELECT COUNT(*) FROM usage_ledger e
   WHERE e.mission_id = m.mission_id AND e.kind = 'settlement' AND e.overrun = 1) AS overruns
FROM missions m""",
    ),
)


def apply_usage(conn: sqlite3.Connection) -> None:
    """Add the usage tables to a v3 database in one transaction, or leave it exactly as it was.

    The connection must not be inside a transaction. Re-running does nothing. A database written by
    a newer cosd (a higher usage schema version) is refused rather than touched.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT value FROM schema_meta WHERE key = ?", (USAGE_SCHEMA_KEY,)).fetchone()
        if row is not None:
            if int(row[0]) > USAGE_SCHEMA_VERSION:
                raise RuntimeError(f"usage schema {int(row[0])} newer than cosd {USAGE_SCHEMA_VERSION}")
            conn.rollback()  # already applied, possibly by another connection while this one waited
            return
        for _guard, sql in USAGE_STEPS:
            conn.execute(sql)
        conn.execute(
            "INSERT INTO schema_meta(key, value) VALUES (?, ?)", (USAGE_SCHEMA_KEY, str(USAGE_SCHEMA_VERSION))
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
