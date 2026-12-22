"""Schema v3: missions, agents, dependencies, approvals, reviews and evidence (storage only).

The whole migration is one explicit ``BEGIN IMMEDIATE`` transaction made of single ``execute`` calls,
and the ``schema_version`` bump is the last statement of that same transaction. A failure anywhere
rolls the file back to a clean v2. It never uses ``executescript``, which commits first and then runs
every statement on its own. Every statement is idempotent, so a re-run is a no-op.

Owner decisions that shape this DDL (P1-S2):

* Every foreign key of a v3 table is ``ON DELETE RESTRICT``. ``SET NULL`` is an UPDATE and would
  collide with the immutability triggers, and ``CASCADE`` would let history be deleted by removing a
  parent.
* Approval packets are sealed: they reject UPDATE and DELETE, and ``INSERT OR REPLACE`` (which skips
  DELETE triggers) is refused too. Approval status is not a column: the ``approval_status`` view
  derives it from the latest state-bearing row of ``approval_events``.
* ``approval_consumptions`` has ``UNIQUE(approval_id)``: an approval is single-use.
* No PAUSED mission state and no ``cancel_requested`` columns: a CANCELLED task row is the cancel signal.
"""
from __future__ import annotations

import sqlite3

TARGET_VERSION = 3

# (guard column, statement). A statement with a guard column is skipped when ``tasks`` already has
# that column, which is what makes ALTER TABLE ... ADD COLUMN idempotent. Every statement is a literal.
V3_STEPS: tuple[tuple[str | None, str], ...] = (
    # --- tables ---------------------------------------------------------------------------------
    (
        None,
        """CREATE TABLE IF NOT EXISTS projects (
    project_id TEXT PRIMARY KEY,
    name TEXT NOT NULL CHECK(length(name) BETWEEN 1 AND 200),
    description TEXT NOT NULL DEFAULT '' CHECK(length(description) <= 16384),
    root_ref TEXT,
    repo_ref TEXT,
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','paused','archived')),
    metadata_json TEXT NOT NULL DEFAULT '{}'
        CHECK(CASE WHEN json_valid(metadata_json) THEN json_type(metadata_json) = 'object' AND length(CAST(metadata_json AS BLOB)) <= 32768 ELSE 0 END),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)""",
    ),
    (
        None,
        """CREATE TABLE IF NOT EXISTS agents (
    agent_id TEXT PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE CHECK(length(slug) BETWEEN 1 AND 64),
    display_name TEXT NOT NULL CHECK(length(display_name) BETWEEN 1 AND 120),
    role TEXT NOT NULL CHECK(role IN ('coordinator','implementer','reviewer','scanner','general')),
    provider TEXT NOT NULL CHECK(length(provider) BETWEEN 1 AND 120),
    model TEXT NOT NULL CHECK(length(model) BETWEEN 1 AND 200),
    model_family TEXT NOT NULL CHECK(typeof(model_family) = 'text' AND length(model_family) BETWEEN 1 AND 64
        AND length(CAST(model_family AS BLOB)) = length(model_family) AND model_family NOT GLOB '*[^a-z0-9._-]*'),
    handler_kind TEXT,
    status TEXT NOT NULL DEFAULT 'enabled' CHECK(status IN ('enabled','disabled','unavailable')),
    capabilities_json TEXT NOT NULL DEFAULT '[]'
        CHECK(CASE WHEN json_valid(capabilities_json) THEN json_type(capabilities_json) = 'array' AND length(CAST(capabilities_json AS BLOB)) <= 32768 ELSE 0 END),
    allowed_tools_json TEXT NOT NULL DEFAULT '[]'
        CHECK(CASE WHEN json_valid(allowed_tools_json) THEN json_type(allowed_tools_json) = 'array' AND length(CAST(allowed_tools_json AS BLOB)) <= 32768 ELSE 0 END),
    allowed_handlers_json TEXT NOT NULL DEFAULT '[]'
        CHECK(CASE WHEN json_valid(allowed_handlers_json) THEN json_type(allowed_handlers_json) = 'array' AND length(CAST(allowed_handlers_json AS BLOB)) <= 32768 ELSE 0 END),
    data_classes_json TEXT NOT NULL DEFAULT '["public","internal"]'
        CHECK(CASE WHEN json_valid(data_classes_json) THEN json_type(data_classes_json) = 'array' AND length(CAST(data_classes_json AS BLOB)) <= 32768 ELSE 0 END),
    permission_ceiling_json TEXT NOT NULL DEFAULT '[]'
        CHECK(CASE WHEN json_valid(permission_ceiling_json) THEN json_type(permission_ceiling_json) = 'array' AND length(CAST(permission_ceiling_json AS BLOB)) <= 32768 ELSE 0 END),
    max_concurrency INTEGER NOT NULL DEFAULT 1 CHECK(max_concurrency BETWEEN 1 AND 16),
    metadata_json TEXT NOT NULL DEFAULT '{}'
        CHECK(CASE WHEN json_valid(metadata_json) THEN json_type(metadata_json) = 'object' AND length(CAST(metadata_json AS BLOB)) <= 32768 ELSE 0 END),
    config_version INTEGER NOT NULL DEFAULT 1 CHECK(config_version >= 1),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)""",
    ),
    (
        None,
        """CREATE TABLE IF NOT EXISTS missions (
    mission_id TEXT PRIMARY KEY,
    title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 500),
    objective TEXT NOT NULL CHECK(length(objective) BETWEEN 1 AND 16384),
    scope_json TEXT NOT NULL DEFAULT '{}'
        CHECK(CASE WHEN json_valid(scope_json) THEN json_type(scope_json) = 'object' AND length(CAST(scope_json AS BLOB)) <= 32768 ELSE 0 END),
    project_id TEXT REFERENCES projects(project_id) ON DELETE RESTRICT,
    owner TEXT NOT NULL CHECK(length(owner) BETWEEN 1 AND 200),
    priority INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL CHECK(state IN ('DRAFT','PLANNED','READY','ACTIVE','BLOCKED','IN_REVIEW','COMPLETED','FAILED','CANCELLED')),
    state_reason TEXT NOT NULL DEFAULT '' CHECK(length(state_reason) <= 2000),
    deadline_at TEXT,
    completion_criteria_json TEXT NOT NULL DEFAULT '{}'
        CHECK(CASE WHEN json_valid(completion_criteria_json) THEN json_type(completion_criteria_json) = 'object' AND length(CAST(completion_criteria_json AS BLOB)) <= 32768 ELSE 0 END),
    authority_json TEXT NOT NULL DEFAULT '{}'
        CHECK(CASE WHEN json_valid(authority_json) THEN json_type(authority_json) = 'object' AND length(CAST(authority_json AS BLOB)) <= 32768 ELSE 0 END),
    data_class TEXT NOT NULL DEFAULT 'internal' CHECK(data_class IN ('public','internal','sensitive')),
    content_fingerprint TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1 CHECK(version >= 1),
    created_by TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'api',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT,
    cancelled_at TEXT
)""",
    ),
    # --- new columns on tasks (nullable or defaulted; legacy rows keep mission_id NULL) -------------
    (
        "mission_id",
        "ALTER TABLE tasks ADD COLUMN mission_id TEXT REFERENCES missions(mission_id) ON DELETE RESTRICT",
    ),
    (
        "agent_id",
        "ALTER TABLE tasks ADD COLUMN agent_id TEXT REFERENCES agents(agent_id) ON DELETE RESTRICT",
    ),
    (
        "role",
        "ALTER TABLE tasks ADD COLUMN role TEXT NOT NULL DEFAULT 'general' "
        "CHECK(role IN ('coordinator','implementer','reviewer','scanner','general'))",
    ),
    (
        "task_key",
        "ALTER TABLE tasks ADD COLUMN task_key TEXT CHECK(task_key IS NULL OR length(task_key) BETWEEN 1 AND 64)",
    ),
    (
        "contract_json",
        "ALTER TABLE tasks ADD COLUMN contract_json TEXT NOT NULL DEFAULT '{}' "
        "CHECK(CASE WHEN json_valid(contract_json) THEN json_type(contract_json) = 'object' AND length(CAST(contract_json AS BLOB)) <= 32768 ELSE 0 END)",
    ),
    ("contract_hash", "ALTER TABLE tasks ADD COLUMN contract_hash TEXT"),
    (
        "parent_task_id",
        "ALTER TABLE tasks ADD COLUMN parent_task_id TEXT REFERENCES tasks(id) ON DELETE RESTRICT",
    ),
    ("due_at", "ALTER TABLE tasks ADD COLUMN due_at TEXT"),
    (
        None,
        """CREATE TABLE IF NOT EXISTS task_dependencies (
    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE RESTRICT,
    depends_on_task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE RESTRICT,
    dependency_kind TEXT NOT NULL DEFAULT 'finish_to_start' CHECK(dependency_kind IN ('finish_to_start','evidence_required')),
    created_at TEXT NOT NULL,
    PRIMARY KEY (task_id, depends_on_task_id),
    CHECK(task_id != depends_on_task_id)
)""",
    ),
    (
        None,
        """CREATE TABLE IF NOT EXISTS approval_packets (
    approval_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN ('task_dispatch','write_action','mission_completion')),
    subject_type TEXT NOT NULL CHECK(subject_type IN ('mission','task','action')),
    subject_id TEXT NOT NULL CHECK(length(subject_id) BETWEEN 1 AND 256),
    mission_id TEXT REFERENCES missions(mission_id) ON DELETE RESTRICT,
    task_id TEXT REFERENCES tasks(id) ON DELETE RESTRICT,
    packet_json TEXT NOT NULL
        CHECK(CASE WHEN json_valid(packet_json) THEN json_type(packet_json) = 'object' AND length(CAST(packet_json AS BLOB)) <= 32768 ELSE 0 END),
    canonical_hash TEXT NOT NULL UNIQUE CHECK(length(canonical_hash) = 64),
    plan_hash TEXT NOT NULL DEFAULT '',
    content_hash TEXT NOT NULL DEFAULT '',
    target_before_state_json TEXT NOT NULL DEFAULT '[]'
        CHECK(CASE WHEN json_valid(target_before_state_json) THEN json_type(target_before_state_json) = 'array' AND length(CAST(target_before_state_json AS BLOB)) <= 32768 ELSE 0 END),
    scope_json TEXT NOT NULL DEFAULT '{}'
        CHECK(CASE WHEN json_valid(scope_json) THEN json_type(scope_json) = 'object' AND length(CAST(scope_json AS BLOB)) <= 32768 ELSE 0 END),
    permissions_json TEXT NOT NULL DEFAULT '[]'
        CHECK(CASE WHEN json_valid(permissions_json) THEN json_type(permissions_json) = 'array' AND length(CAST(permissions_json AS BLOB)) <= 32768 ELSE 0 END),
    nonce TEXT NOT NULL UNIQUE,
    expires_at TEXT NOT NULL,
    created_by TEXT NOT NULL CHECK(length(created_by) BETWEEN 1 AND 200),
    created_at TEXT NOT NULL,
    requested_by_action TEXT NOT NULL DEFAULT ''
)""",
    ),
    (
        None,
        """CREATE TABLE IF NOT EXISTS approval_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    approval_id TEXT NOT NULL REFERENCES approval_packets(approval_id) ON DELETE RESTRICT,
    event_type TEXT NOT NULL CHECK(event_type IN ('created','submitted','approved','rejected','expired','revoked','consumed','consumption_denied')),
    actor TEXT NOT NULL DEFAULT '',
    actor_kind TEXT NOT NULL CHECK(actor_kind IN ('local_owner','device','system')),
    details_json TEXT NOT NULL DEFAULT '{}'
        CHECK(CASE WHEN json_valid(details_json) THEN json_type(details_json) = 'object' AND length(CAST(details_json AS BLOB)) <= 32768 ELSE 0 END),
    created_at TEXT NOT NULL
)""",
    ),
    (
        None,
        """CREATE TABLE IF NOT EXISTS approval_consumptions (
    consumption_id INTEGER PRIMARY KEY AUTOINCREMENT,
    approval_id TEXT NOT NULL UNIQUE REFERENCES approval_packets(approval_id) ON DELETE RESTRICT,
    consumer_type TEXT NOT NULL CHECK(consumer_type IN ('task_attempt','action')),
    consumer_id TEXT NOT NULL CHECK(length(consumer_id) BETWEEN 1 AND 128),
    consumed_by TEXT NOT NULL DEFAULT '',
    consumed_at TEXT NOT NULL
)""",
    ),
    (
        None,
        """CREATE TABLE IF NOT EXISTS reviews (
    review_id TEXT PRIMARY KEY,
    mission_id TEXT NOT NULL REFERENCES missions(mission_id) ON DELETE RESTRICT,
    subject_task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE RESTRICT,
    reviewer_agent_id TEXT NOT NULL REFERENCES agents(agent_id) ON DELETE RESTRICT,
    reviewer_task_id TEXT REFERENCES tasks(id) ON DELETE RESTRICT,
    state TEXT NOT NULL CHECK(state IN ('PENDING','IN_PROGRESS','ACCEPTED','CHANGES_REQUESTED','REJECTED','CANCELLED')),
    summary TEXT NOT NULL DEFAULT '' CHECK(length(summary) <= 8192),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    decided_at TEXT
)""",
    ),
    (
        None,
        """CREATE TABLE IF NOT EXISTS review_findings (
    finding_id TEXT PRIMARY KEY,
    review_id TEXT NOT NULL REFERENCES reviews(review_id) ON DELETE RESTRICT,
    severity TEXT NOT NULL CHECK(severity IN ('blocker','major','minor','info')),
    status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','resolved','accepted','deferred','wont_fix')),
    title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 300),
    evidence_json TEXT NOT NULL DEFAULT '[]'
        CHECK(CASE WHEN json_valid(evidence_json) THEN json_type(evidence_json) = 'array' AND length(CAST(evidence_json AS BLOB)) <= 32768 ELSE 0 END),
    resolution_task_id TEXT REFERENCES tasks(id) ON DELETE RESTRICT,
    resolved_by TEXT,
    resolution_note TEXT NOT NULL DEFAULT '' CHECK(length(resolution_note) <= 4096),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)""",
    ),
    (
        None,
        """CREATE TABLE IF NOT EXISTS mission_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mission_id TEXT NOT NULL REFERENCES missions(mission_id) ON DELETE RESTRICT,
    event_type TEXT NOT NULL CHECK(length(event_type) BETWEEN 1 AND 64),
    previous_state TEXT,
    new_state TEXT,
    actor TEXT NOT NULL DEFAULT '',
    details_json TEXT NOT NULL DEFAULT '{}'
        CHECK(CASE WHEN json_valid(details_json) THEN json_type(details_json) = 'object' AND length(CAST(details_json AS BLOB)) <= 32768 ELSE 0 END),
    created_at TEXT NOT NULL
)""",
    ),
    (
        None,
        """CREATE TABLE IF NOT EXISTS task_evidence (
    evidence_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE RESTRICT,
    attempt_id INTEGER REFERENCES execution_attempts(id) ON DELETE RESTRICT,
    kind TEXT NOT NULL CHECK(length(kind) BETWEEN 1 AND 64),
    summary TEXT NOT NULL DEFAULT '' CHECK(length(summary) <= 4096),
    payload_json TEXT NOT NULL DEFAULT '{}'
        CHECK(CASE WHEN json_valid(payload_json) THEN json_type(payload_json) = 'object' AND length(CAST(payload_json AS BLOB)) <= 32768 ELSE 0 END),
    content_hash TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
)""",
    ),
    # --- indexes --------------------------------------------------------------------------------
    (
        None,
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_tasks_mission_key ON tasks(mission_id, task_key) "
        "WHERE mission_id IS NOT NULL AND task_key IS NOT NULL",
    ),
    (None, "CREATE INDEX IF NOT EXISTS idx_tasks_mission ON tasks(mission_id)"),
    (None, "CREATE INDEX IF NOT EXISTS idx_tasks_agent ON tasks(agent_id)"),
    (None, "CREATE INDEX IF NOT EXISTS idx_missions_state_priority ON missions(state, priority)"),
    (None, "CREATE INDEX IF NOT EXISTS idx_missions_project ON missions(project_id)"),
    (None, "CREATE INDEX IF NOT EXISTS idx_dependencies_depends_on ON task_dependencies(depends_on_task_id)"),
    (None, "CREATE INDEX IF NOT EXISTS idx_approval_packets_subject ON approval_packets(subject_type, subject_id)"),
    (None, "CREATE INDEX IF NOT EXISTS idx_approval_packets_expiry ON approval_packets(expires_at)"),
    (None, "CREATE INDEX IF NOT EXISTS idx_approval_events_approval ON approval_events(approval_id, id)"),
    (None, "CREATE INDEX IF NOT EXISTS idx_reviews_mission ON reviews(mission_id)"),
    (None, "CREATE INDEX IF NOT EXISTS idx_reviews_subject ON reviews(subject_task_id)"),
    (None, "CREATE INDEX IF NOT EXISTS idx_reviews_state ON reviews(state)"),
    (None, "CREATE INDEX IF NOT EXISTS idx_findings_review ON review_findings(review_id)"),
    (None, "CREATE INDEX IF NOT EXISTS idx_findings_status ON review_findings(status)"),
    (None, "CREATE INDEX IF NOT EXISTS idx_mission_events_mission ON mission_events(mission_id, id)"),
    (None, "CREATE INDEX IF NOT EXISTS idx_task_evidence_task ON task_evidence(task_id)"),
    # --- view: approval status is derived, never stored ----------------------------------------------
    (
        None,
        """CREATE VIEW IF NOT EXISTS approval_status AS
SELECT
    p.approval_id AS approval_id,
    p.kind AS kind,
    p.subject_type AS subject_type,
    p.subject_id AS subject_id,
    p.mission_id AS mission_id,
    p.task_id AS task_id,
    p.canonical_hash AS canonical_hash,
    p.expires_at AS expires_at,
    (SELECT e.id FROM approval_events e
      WHERE e.approval_id = p.approval_id AND e.event_type <> 'consumption_denied'
      ORDER BY e.id DESC LIMIT 1) AS last_event_id,
    (SELECT CASE e.event_type
                WHEN 'created' THEN 'PENDING'
                WHEN 'submitted' THEN 'SUBMITTED'
                WHEN 'approved' THEN 'APPROVED'
                WHEN 'rejected' THEN 'REJECTED'
                WHEN 'expired' THEN 'EXPIRED'
                WHEN 'revoked' THEN 'REVOKED'
                WHEN 'consumed' THEN 'CONSUMED'
            END
       FROM approval_events e
      WHERE e.approval_id = p.approval_id AND e.event_type <> 'consumption_denied'
      ORDER BY e.id DESC LIMIT 1) AS status
FROM approval_packets p""",
    ),
    # --- triggers: append-only history ----------------------------------------------------------------
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_task_events_no_update BEFORE UPDATE ON task_events "
        "BEGIN SELECT RAISE(ABORT, 'task_events are append-only'); END",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_task_events_no_delete BEFORE DELETE ON task_events "
        "BEGIN SELECT RAISE(ABORT, 'task_events are append-only'); END",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_task_events_no_replace BEFORE INSERT ON task_events "
        "WHEN NEW.id IS NOT NULL AND EXISTS (SELECT 1 FROM task_events WHERE id = NEW.id) "
        "BEGIN SELECT RAISE(ABORT, 'task_events are append-only'); END",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_mission_events_no_update BEFORE UPDATE ON mission_events "
        "BEGIN SELECT RAISE(ABORT, 'mission_events are append-only'); END",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_mission_events_no_delete BEFORE DELETE ON mission_events "
        "BEGIN SELECT RAISE(ABORT, 'mission_events are append-only'); END",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_mission_events_no_replace BEFORE INSERT ON mission_events "
        "WHEN NEW.id IS NOT NULL AND EXISTS (SELECT 1 FROM mission_events WHERE id = NEW.id) "
        "BEGIN SELECT RAISE(ABORT, 'mission_events are append-only'); END",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_approval_packets_no_update BEFORE UPDATE ON approval_packets "
        "BEGIN SELECT RAISE(ABORT, 'approval_packets are immutable'); END",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_approval_packets_no_delete BEFORE DELETE ON approval_packets "
        "BEGIN SELECT RAISE(ABORT, 'approval_packets are immutable'); END",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_approval_packets_no_replace BEFORE INSERT ON approval_packets "
        "WHEN EXISTS (SELECT 1 FROM approval_packets WHERE approval_id = NEW.approval_id "
        "OR canonical_hash = NEW.canonical_hash OR nonce = NEW.nonce) "
        "BEGIN SELECT RAISE(ABORT, 'approval_packets are immutable'); END",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_approval_events_no_update BEFORE UPDATE ON approval_events "
        "BEGIN SELECT RAISE(ABORT, 'approval_events are append-only'); END",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_approval_events_no_delete BEFORE DELETE ON approval_events "
        "BEGIN SELECT RAISE(ABORT, 'approval_events are append-only'); END",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_approval_events_no_replace BEFORE INSERT ON approval_events "
        "WHEN NEW.id IS NOT NULL AND EXISTS (SELECT 1 FROM approval_events WHERE id = NEW.id) "
        "BEGIN SELECT RAISE(ABORT, 'approval_events are append-only'); END",
    ),
    (
        None,
        """CREATE TRIGGER IF NOT EXISTS trg_approval_events_transition BEFORE INSERT ON approval_events
WHEN NEW.event_type <> 'consumption_denied' AND NOT COALESCE(
    CASE NEW.event_type
        WHEN 'created' THEN NOT EXISTS (SELECT 1 FROM approval_events e WHERE e.approval_id = NEW.approval_id)
        WHEN 'submitted' THEN COALESCE((SELECT status FROM approval_status WHERE approval_id = NEW.approval_id), '') IN ('PENDING')
        WHEN 'approved' THEN COALESCE((SELECT status FROM approval_status WHERE approval_id = NEW.approval_id), '') IN ('PENDING','SUBMITTED')
            AND NEW.actor_kind IN ('local_owner','device') AND length(trim(NEW.actor)) > 0
        WHEN 'rejected' THEN COALESCE((SELECT status FROM approval_status WHERE approval_id = NEW.approval_id), '') IN ('PENDING','SUBMITTED')
        WHEN 'revoked' THEN COALESCE((SELECT status FROM approval_status WHERE approval_id = NEW.approval_id), '') IN ('PENDING','SUBMITTED','APPROVED')
        WHEN 'expired' THEN COALESCE((SELECT status FROM approval_status WHERE approval_id = NEW.approval_id), '') IN ('PENDING','SUBMITTED','APPROVED')
        WHEN 'consumed' THEN COALESCE((SELECT status FROM approval_status WHERE approval_id = NEW.approval_id), '') IN ('APPROVED')
        ELSE 0
    END, 0)
BEGIN SELECT RAISE(ABORT, 'invalid approval transition'); END""",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_approval_consumptions_no_update BEFORE UPDATE ON approval_consumptions "
        "BEGIN SELECT RAISE(ABORT, 'approval_consumptions are insert-only'); END",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_approval_consumptions_no_delete BEFORE DELETE ON approval_consumptions "
        "BEGIN SELECT RAISE(ABORT, 'approval_consumptions are insert-only'); END",
    ),
    (
        None,
        """CREATE TRIGGER IF NOT EXISTS trg_approval_consumptions_requires_approved BEFORE INSERT ON approval_consumptions
WHEN COALESCE((SELECT status FROM approval_status WHERE approval_id = NEW.approval_id), '') <> 'APPROVED'
  OR typeof(NEW.consumed_at) <> 'text'
  OR length(CAST(NEW.consumed_at AS BLOB)) <> 29  -- the repository's shape, so text order is time order
  OR NEW.consumed_at NOT GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].[0-9][0-9][0-9]+00:00'
  OR COALESCE((SELECT expires_at FROM approval_packets WHERE approval_id = NEW.approval_id), '') <= NEW.consumed_at
BEGIN SELECT RAISE(ABORT, 'approval is not consumable'); END""",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_task_evidence_no_update BEFORE UPDATE ON task_evidence "
        "BEGIN SELECT RAISE(ABORT, 'task_evidence is append-only'); END",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_task_evidence_no_delete BEFORE DELETE ON task_evidence "
        "BEGIN SELECT RAISE(ABORT, 'task_evidence is append-only'); END",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_task_evidence_no_replace BEFORE INSERT ON task_evidence "
        "WHEN EXISTS (SELECT 1 FROM task_evidence WHERE evidence_id = NEW.evidence_id) "
        "BEGIN SELECT RAISE(ABORT, 'task_evidence is append-only'); END",
    ),
    # --- triggers: missions ---------------------------------------------------------------------------
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_missions_insert_draft BEFORE INSERT ON missions "
        "WHEN NEW.state <> 'DRAFT' OR NEW.version <> 1 "
        "OR EXISTS (SELECT 1 FROM missions WHERE mission_id = NEW.mission_id) "
        "BEGIN SELECT RAISE(ABORT, 'a mission starts as DRAFT at version 1 and is never replaced'); END",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_missions_no_delete BEFORE DELETE ON missions "
        "BEGIN SELECT RAISE(ABORT, 'missions are never deleted'); END",
    ),
    (
        None,
        """CREATE TRIGGER IF NOT EXISTS trg_missions_guard BEFORE UPDATE ON missions
WHEN NEW.version <> OLD.version + 1
  OR NEW.mission_id IS NOT OLD.mission_id
  OR NEW.title IS NOT OLD.title
  OR NEW.objective IS NOT OLD.objective
  OR NEW.scope_json IS NOT OLD.scope_json
  OR NEW.project_id IS NOT OLD.project_id
  OR NEW.owner IS NOT OLD.owner
  OR NEW.priority IS NOT OLD.priority
  OR NEW.deadline_at IS NOT OLD.deadline_at
  OR NEW.completion_criteria_json IS NOT OLD.completion_criteria_json
  OR NEW.authority_json IS NOT OLD.authority_json
  OR NEW.data_class IS NOT OLD.data_class
  OR NEW.content_fingerprint IS NOT OLD.content_fingerprint
  OR NEW.created_by IS NOT OLD.created_by
  OR NEW.source IS NOT OLD.source
  OR NEW.created_at IS NOT OLD.created_at
BEGIN SELECT RAISE(ABORT, 'mission version must advance by one and identity fields are immutable'); END""",
    ),
    (
        None,
        """CREATE TRIGGER IF NOT EXISTS trg_missions_state_move BEFORE UPDATE OF state ON missions
WHEN NEW.state <> OLD.state AND (OLD.state, NEW.state) NOT IN (VALUES
    ('DRAFT','PLANNED'), ('DRAFT','CANCELLED'),
    ('PLANNED','READY'), ('PLANNED','DRAFT'), ('PLANNED','CANCELLED'),
    ('READY','ACTIVE'), ('READY','CANCELLED'),
    ('ACTIVE','IN_REVIEW'), ('ACTIVE','BLOCKED'), ('ACTIVE','FAILED'), ('ACTIVE','CANCELLED'),
    ('BLOCKED','ACTIVE'), ('BLOCKED','FAILED'), ('BLOCKED','CANCELLED'),
    ('IN_REVIEW','COMPLETED'), ('IN_REVIEW','ACTIVE'), ('IN_REVIEW','FAILED'), ('IN_REVIEW','CANCELLED'))
BEGIN SELECT RAISE(ABORT, 'mission state move is not allowed'); END""",
    ),
    # A second check against naive DML, not a security boundary: a raw writer can forge the event, and
    # one with DDL rights can drop any trigger (audit S2-7). The repository evaluates in-transaction.
    (
        None,
        """CREATE TRIGGER IF NOT EXISTS trg_missions_complete_requires_evaluation BEFORE UPDATE OF state ON missions
WHEN NEW.state = 'COMPLETED' AND OLD.state <> 'COMPLETED'
  AND COALESCE((SELECT e.event_type FROM mission_events e WHERE e.mission_id = NEW.mission_id ORDER BY e.id DESC LIMIT 1), '') <> 'completion_evaluated'
  OR NEW.state = 'COMPLETED' AND OLD.state <> 'COMPLETED'
  AND COALESCE((SELECT json_extract(e.details_json, '$.met') FROM mission_events e WHERE e.mission_id = NEW.mission_id ORDER BY e.id DESC LIMIT 1), 0) <> 1
BEGIN SELECT RAISE(ABORT, 'COMPLETED requires a passing completion evaluation in the same transaction'); END""",
    ),
    # --- triggers: tasks and dependencies -------------------------------------------------------------
    (
        None,
        """CREATE TRIGGER IF NOT EXISTS trg_tasks_mission_fields_immutable
BEFORE UPDATE OF mission_id, agent_id, role, task_key, contract_json, contract_hash, parent_task_id ON tasks
WHEN NEW.mission_id IS NOT OLD.mission_id
  OR NEW.agent_id IS NOT OLD.agent_id
  OR NEW.role IS NOT OLD.role
  OR NEW.task_key IS NOT OLD.task_key
  OR NEW.contract_json IS NOT OLD.contract_json
  OR NEW.contract_hash IS NOT OLD.contract_hash
  OR NEW.parent_task_id IS NOT OLD.parent_task_id
BEGIN SELECT RAISE(ABORT, 'task mission binding and contract are immutable'); END""",
    ),
    (
        None,
        # The insert guard for mission membership: the size bound, and parent and child in one mission
        # (two tasks with no mission match).
        """CREATE TRIGGER IF NOT EXISTS trg_tasks_mission_task_limit BEFORE INSERT ON tasks
BEGIN
    SELECT RAISE(ABORT, 'a mission holds at most 500 tasks')
    WHERE NEW.mission_id IS NOT NULL AND (SELECT COUNT(*) FROM tasks WHERE mission_id = NEW.mission_id) >= 500;
    SELECT RAISE(ABORT, 'a parent task must belong to the same mission as its child')
    WHERE EXISTS (SELECT 1 FROM tasks WHERE id = NEW.parent_task_id AND mission_id IS NOT NEW.mission_id);
END""",
    ),
    (
        None,
        """CREATE TRIGGER IF NOT EXISTS trg_dependencies_same_mission BEFORE INSERT ON task_dependencies
WHEN (SELECT mission_id FROM tasks WHERE id = NEW.task_id) IS NULL
  OR (SELECT mission_id FROM tasks WHERE id = NEW.depends_on_task_id) IS NULL
  OR (SELECT mission_id FROM tasks WHERE id = NEW.task_id) <> (SELECT mission_id FROM tasks WHERE id = NEW.depends_on_task_id)
BEGIN SELECT RAISE(ABORT, 'a dependency must join two tasks of the same mission'); END""",
    ),
    (
        None,
        """CREATE TRIGGER IF NOT EXISTS trg_dependencies_acyclic BEFORE INSERT ON task_dependencies
WHEN EXISTS (
    WITH RECURSIVE reach(id) AS (
        SELECT NEW.depends_on_task_id
        UNION
        SELECT d.depends_on_task_id FROM task_dependencies d JOIN reach r ON d.task_id = r.id
    )
    SELECT 1 FROM reach WHERE id = NEW.task_id)
BEGIN SELECT RAISE(ABORT, 'a dependency may not create a cycle'); END""",
    ),
    # --- triggers: reviews and findings ---------------------------------------------------------------
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_reviews_no_delete BEFORE DELETE ON reviews "
        "BEGIN SELECT RAISE(ABORT, 'reviews are never deleted'); END",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_reviews_no_replace BEFORE INSERT ON reviews "
        "WHEN EXISTS (SELECT 1 FROM reviews WHERE review_id = NEW.review_id) "
        "BEGIN SELECT RAISE(ABORT, 'reviews are never replaced'); END",
    ),
    (
        None,
        """CREATE TRIGGER IF NOT EXISTS trg_reviews_family_separation BEFORE INSERT ON reviews
BEGIN
    SELECT RAISE(ABORT, 'the reviewer must come from a different model family than the implementer')
    WHERE (SELECT a.model_family
             FROM tasks t JOIN agents a ON a.agent_id = t.agent_id WHERE t.id = NEW.subject_task_id) IS NULL
       OR (SELECT a.model_family
             FROM tasks t JOIN agents a ON a.agent_id = t.agent_id WHERE t.id = NEW.subject_task_id)
        = (SELECT a.model_family FROM agents a WHERE a.agent_id = NEW.reviewer_agent_id);
    SELECT RAISE(ABORT, 'a review belongs to the mission of its subject task')
    WHERE (SELECT mission_id FROM tasks WHERE id = NEW.subject_task_id) IS NOT NEW.mission_id;
END""",
    ),
    (
        None,
        """CREATE TRIGGER IF NOT EXISTS trg_reviews_guard BEFORE UPDATE ON reviews
WHEN OLD.state IN ('ACCEPTED','CHANGES_REQUESTED','REJECTED','CANCELLED')
  OR NEW.review_id IS NOT OLD.review_id
  OR NEW.mission_id IS NOT OLD.mission_id
  OR NEW.subject_task_id IS NOT OLD.subject_task_id
  OR NEW.reviewer_agent_id IS NOT OLD.reviewer_agent_id
  OR NEW.created_at IS NOT OLD.created_at
  OR (NEW.state <> OLD.state AND (OLD.state, NEW.state) NOT IN (VALUES
        ('PENDING','IN_PROGRESS'), ('PENDING','CANCELLED'),
        ('IN_PROGRESS','ACCEPTED'), ('IN_PROGRESS','CHANGES_REQUESTED'), ('IN_PROGRESS','REJECTED'), ('IN_PROGRESS','CANCELLED')))
BEGIN SELECT RAISE(ABORT, 'a decided review is immutable and its identity never changes'); END""",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_findings_no_delete BEFORE DELETE ON review_findings "
        "BEGIN SELECT RAISE(ABORT, 'review findings are never deleted'); END",
    ),
    (
        None,
        "CREATE TRIGGER IF NOT EXISTS trg_findings_no_replace BEFORE INSERT ON review_findings "
        "WHEN EXISTS (SELECT 1 FROM review_findings WHERE finding_id = NEW.finding_id) "
        "BEGIN SELECT RAISE(ABORT, 'review findings are never replaced'); END",
    ),
    (
        None,
        """CREATE TRIGGER IF NOT EXISTS trg_findings_guard BEFORE UPDATE ON review_findings
WHEN OLD.status <> 'open'
  OR NEW.finding_id IS NOT OLD.finding_id
  OR NEW.review_id IS NOT OLD.review_id
  OR NEW.severity IS NOT OLD.severity
  OR NEW.title IS NOT OLD.title
  OR NEW.evidence_json IS NOT OLD.evidence_json
  OR NEW.created_at IS NOT OLD.created_at
BEGIN SELECT RAISE(ABORT, 'a finding is resolved once, and its content never changes'); END""",
    ),
)


def apply_v3(conn: sqlite3.Connection) -> None:
    """Bring a v2 database to v3 in one transaction, or leave it exactly as it was.

    The connection must not be inside a transaction. Re-running on a v3 database does nothing.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT value FROM schema_meta WHERE key = 'schema_version'").fetchone()
        if row is not None and int(row[0]) >= TARGET_VERSION:
            conn.rollback()  # another connection finished the job while this one waited for the lock
            return
        columns = {r[1] for r in conn.execute("PRAGMA table_info(tasks)").fetchall()}
        for guard, sql in V3_STEPS:
            if guard is not None and guard in columns:
                continue
            conn.execute(sql)
        conn.execute("UPDATE schema_meta SET value = ? WHERE key = 'schema_version'", (str(TARGET_VERSION),))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
