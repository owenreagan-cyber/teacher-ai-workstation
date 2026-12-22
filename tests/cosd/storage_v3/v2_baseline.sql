-- FROZEN v2 BASELINE. Do not edit by hand and do not regenerate from the code under test.
-- Dumped from the schema that commit 2c6dc7b (cosd schema_version 2, device schema 2) creates:
-- TaskDatabase(path) then DeviceDatabase(path), then sqlite_master in dependency order.
-- tests/cosd/storage_v3/v3_support.py builds the v2 test database from this file alone;
-- test_v3_migration.py pins its sha256, so any edit is a loud test failure.

CREATE TABLE schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE tasks (
    id TEXT PRIMARY KEY,
    idempotency_key TEXT UNIQUE,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 0,
    payload_json TEXT NOT NULL DEFAULT '{}',
    result_json TEXT,
    error_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT,
    cancelled_at TEXT,
    requested_by TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'api',
    schema_version INTEGER NOT NULL,
    content_fingerprint TEXT NOT NULL,
    data_class TEXT NOT NULL DEFAULT 'internal'
, retry_after_at TEXT);

CREATE TABLE task_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    previous_state TEXT,
    new_state TEXT,
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE task_metadata (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE execution_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    attempt_number INTEGER NOT NULL,
    worker_id TEXT NOT NULL,
    state TEXT NOT NULL,
    started_at TEXT NOT NULL,
    heartbeat_at TEXT NOT NULL,
    finished_at TEXT,
    error_json TEXT,
    result_json TEXT,
    UNIQUE(task_id, attempt_number)
);

CREATE TABLE worker_leases (
    lease_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL UNIQUE,
    worker_id TEXT NOT NULL,
    attempt_id INTEGER NOT NULL REFERENCES execution_attempts(id) ON DELETE CASCADE,
    acquired_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    heartbeat_at TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'active'
);

CREATE TABLE execution_checkpoints (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    attempt_id INTEGER NOT NULL REFERENCES execution_attempts(id) ON DELETE CASCADE,
    checkpoint_key TEXT NOT NULL,
    checkpoint_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(attempt_id, checkpoint_key)
);

CREATE TABLE devices (
    device_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL CHECK(length(display_name) BETWEEN 1 AND 80),
    device_type TEXT NOT NULL CHECK(device_type IN ('mac','iphone','ipad','other')),
    platform TEXT NOT NULL CHECK(platform IN ('macos','ios','ipados','unknown')),
    owner_id TEXT NOT NULL CHECK(length(owner_id) BETWEEN 1 AND 64),
    device_profile TEXT NOT NULL CHECK(device_profile IN
        ('owner','personal','partner','school','read_only','capture_only','revoked')),
    trust_level TEXT NOT NULL CHECK(trust_level IN
        ('owner','trusted','limited','restricted','untrusted')),
    status TEXT NOT NULL CHECK(status IN ('active','disabled','revoked','removed')),
    app_version TEXT NOT NULL DEFAULT '',
    registered_at TEXT NOT NULL,
    last_seen_at TEXT,
    updated_at TEXT NOT NULL,
    revoked_at TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    is_primary_owner INTEGER NOT NULL DEFAULT 0 CHECK(is_primary_owner IN (0,1))
, public_key_fingerprint TEXT);

CREATE TABLE device_credentials (
    credential_id TEXT PRIMARY KEY,
    device_id TEXT NOT NULL REFERENCES devices(device_id) ON DELETE CASCADE,
    credential_type TEXT NOT NULL CHECK(credential_type IN ('device_access')),
    keychain_ref TEXT NOT NULL,
    verifier TEXT NOT NULL,
    verifier_salt TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('active','rotated','expired','revoked')),
    created_at TEXT NOT NULL,
    expires_at TEXT,
    rotated_at TEXT,
    revoked_at TEXT
);

CREATE TABLE device_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id TEXT NOT NULL,
    display_name TEXT,
    event_type TEXT NOT NULL,
    result TEXT NOT NULL,
    profile TEXT,
    credential_id TEXT,
    actor TEXT,
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE credential_reservations (
    enrollment_id TEXT PRIMARY KEY,
    reservation_id TEXT NOT NULL UNIQUE,
    credential_id TEXT NOT NULL,
    delivery_ref TEXT NOT NULL,
    device_profile TEXT NOT NULL,
    public_key_fingerprint TEXT NOT NULL,
    expected_state TEXT NOT NULL,
    generation INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL CHECK(state IN ('pending','cleanup_failed')),
    reason TEXT
);

CREATE TABLE credential_rotation_reservations (
    credential_id TEXT PRIMARY KEY,
    reservation_id TEXT NOT NULL UNIQUE,
    new_credential_id TEXT NOT NULL,
    new_keychain_ref TEXT NOT NULL,
    device_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL CHECK(state IN ('pending','cleanup_failed')),
    reason TEXT
);

CREATE TABLE enrollment_requests (
    enrollment_id TEXT PRIMARY KEY,
    status TEXT NOT NULL CHECK(status IN
        ('PENDING','AWAITING_OWNER_APPROVAL','APPROVED','REJECTED','EXPIRED','COMPLETED','CANCELLED')),
    source TEXT NOT NULL DEFAULT 'owner_invitation',
    display_name TEXT NOT NULL CHECK(length(display_name) BETWEEN 1 AND 80),
    device_type TEXT NOT NULL CHECK(device_type IN ('mac','iphone','ipad','other')),
    platform TEXT NOT NULL CHECK(platform IN ('macos','ios','ipados','unknown')),
    app_version TEXT NOT NULL DEFAULT '',
    owner_id TEXT NOT NULL DEFAULT 'unassigned',
    requested_profile TEXT NOT NULL,
    approved_profile TEXT,
    requested_permissions_json TEXT NOT NULL DEFAULT '[]',
    approved_permissions_json TEXT,
    device_public_key TEXT,
    device_key_algorithm TEXT,
    device_nonce TEXT,
    public_key_fingerprint TEXT,
    protocol_version INTEGER NOT NULL DEFAULT 1,
    pairing_code_hash TEXT,
    pairing_code_salt TEXT,
    pairing_code_expires_at TEXT,
    request_token_hash TEXT,
    request_token_salt TEXT,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    reason TEXT,
    device_id TEXT,
    credential_id TEXT,
    delivery_ref TEXT,
    replaces_device_id TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    redeemed_at TEXT,
    approved_at TEXT,
    completed_at TEXT,
    rejected_at TEXT,
    cancelled_at TEXT,
    delivery_expires_at TEXT
);

CREATE TABLE pairing_rate_limits (
    bucket TEXT PRIMARY KEY,
    window_started_at TEXT NOT NULL,
    attempts INTEGER NOT NULL,
    blocked_until TEXT
);

CREATE INDEX idx_tasks_state ON tasks(state);

CREATE INDEX idx_tasks_created_at ON tasks(created_at);

CREATE INDEX idx_tasks_updated_at ON tasks(updated_at);

CREATE INDEX idx_tasks_kind ON tasks(kind);

CREATE INDEX idx_task_events_task_id ON task_events(task_id);

CREATE INDEX idx_task_events_created_at ON task_events(created_at);

CREATE INDEX idx_attempts_task_id ON execution_attempts(task_id);

CREATE INDEX idx_attempts_state ON execution_attempts(state);

CREATE INDEX idx_leases_expires ON worker_leases(expires_at);

CREATE INDEX idx_checkpoints_task ON execution_checkpoints(task_id);

CREATE UNIQUE INDEX idx_devices_single_primary_owner
    ON devices(is_primary_owner) WHERE is_primary_owner = 1;

CREATE INDEX idx_devices_status ON devices(status);

CREATE INDEX idx_devices_profile ON devices(device_profile);

CREATE INDEX idx_device_credentials_device
    ON device_credentials(device_id);

CREATE INDEX idx_device_credentials_status
    ON device_credentials(status);

CREATE INDEX idx_device_events_device
    ON device_events(device_id);

CREATE INDEX idx_device_events_created
    ON device_events(created_at);

CREATE INDEX idx_credential_reservations_expires
    ON credential_reservations(expires_at);

CREATE INDEX idx_enrollment_status ON enrollment_requests(status);

CREATE INDEX idx_enrollment_expires ON enrollment_requests(expires_at);

CREATE INDEX idx_enrollment_fingerprint
    ON enrollment_requests(public_key_fingerprint);

CREATE UNIQUE INDEX idx_devices_active_fingerprint ON devices(public_key_fingerprint) WHERE public_key_fingerprint IS NOT NULL AND status = 'active';

INSERT INTO schema_meta(key, value) VALUES ('device_schema_version', '2');
INSERT INTO schema_meta(key, value) VALUES ('schema_version', '2');
