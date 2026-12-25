PRAGMA foreign_keys = ON;
BEGIN IMMEDIATE;

CREATE TABLE accounts (
    id INTEGER PRIMARY KEY,
    provider TEXT NOT NULL,
    name TEXT NOT NULL,
    organization_ref TEXT,
    admin_key_enc BLOB,
    blocked_reason TEXT,
    blocked_until INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    UNIQUE(provider, name),
    UNIQUE(provider, organization_ref)
);
CREATE TABLE projects (
    id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    project_ref TEXT NOT NULL,
    name TEXT,
    blocked_reason TEXT,
    blocked_until INTEGER,
    UNIQUE(account_id, project_ref),
    UNIQUE(id, account_id)
);
CREATE TABLE credit_grants (
    id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    label TEXT NOT NULL,
    amount TEXT NOT NULL,
    currency TEXT NOT NULL DEFAULT 'USD',
    expires_at INTEGER,
    observed_at INTEGER NOT NULL,
    UNIQUE(account_id, label)
);
CREATE TABLE upstream_keys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider TEXT NOT NULL,
    name TEXT NOT NULL UNIQUE,
    account_id INTEGER REFERENCES accounts(id),
    project_id INTEGER,
    key_ref TEXT,
    encrypted_key BLOB NOT NULL,
    key_fingerprint TEXT NOT NULL UNIQUE,
    priority INTEGER NOT NULL DEFAULT 0,
    management_status TEXT NOT NULL DEFAULT 'enabled'
        CHECK(management_status IN ('enabled','disabled','archived')),
    health_status TEXT NOT NULL DEFAULT 'unknown'
        CHECK(health_status IN ('unknown','healthy','cooldown','exhausted',
                                'expired','invalid','quarantined')),
    verified INTEGER NOT NULL DEFAULT 0 CHECK(verified IN (0,1)),
    state_version INTEGER NOT NULL DEFAULT 0,
    restrictions_json TEXT NOT NULL DEFAULT '{}',
    expires_at INTEGER,
    cooldown_until INTEGER,
    last_used_at INTEGER,
    last_success_at INTEGER,
    last_error_at INTEGER,
    last_error_code TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    CHECK(project_id IS NULL OR account_id IS NOT NULL),
    FOREIGN KEY(project_id, account_id) REFERENCES projects(id, account_id),
    UNIQUE(account_id, key_ref)
);
CREATE INDEX idx_key_order ON upstream_keys
    (provider, management_status, priority DESC, id);

CREATE TABLE downstream_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    name TEXT NOT NULL,
    prefix TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    token_enc BLOB NOT NULL,
    created_at INTEGER NOT NULL,
    expires_at INTEGER,
    revoked_at INTEGER
);
CREATE UNIQUE INDEX idx_active_token_name ON downstream_tokens(user_id, name)
    WHERE revoked_at IS NULL;

CREATE TABLE request_logs (
    request_id TEXT PRIMARY KEY NOT NULL,
    user_id TEXT NOT NULL,
    downstream_token_id INTEGER NOT NULL REFERENCES downstream_tokens(id),
    upstream_key_id INTEGER REFERENCES upstream_keys(id),
    provider TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    model TEXT,
    stream INTEGER NOT NULL CHECK(stream IN (0,1)),
    status_code INTEGER,
    outcome TEXT NOT NULL,
    error_code TEXT,
    upstream_request_id TEXT,
    latency_ms INTEGER NOT NULL CHECK(latency_ms >= 0),
    input_tokens INTEGER,
    output_tokens INTEGER,
    total_tokens INTEGER,
    usage_json TEXT,
    created_at INTEGER NOT NULL
);
CREATE INDEX idx_request_time ON request_logs(created_at);
CREATE INDEX idx_request_user ON request_logs(user_id, created_at);

CREATE TABLE resource_bindings (
    provider TEXT NOT NULL,
    resource_type TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    upstream_key_id INTEGER NOT NULL REFERENCES upstream_keys(id),
    created_at INTEGER NOT NULL,
    expires_at INTEGER,
    PRIMARY KEY(provider, resource_type, resource_id)
);
CREATE INDEX idx_resource_expiry ON resource_bindings(expires_at);

CREATE TABLE official_usage (
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    report TEXT NOT NULL CHECK(report IN ('usage','costs')),
    bucket_start INTEGER NOT NULL,
    bucket_end INTEGER NOT NULL CHECK(bucket_end > bucket_start),
    dimensions_json TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    synced_at INTEGER NOT NULL,
    PRIMARY KEY(account_id, report, bucket_start, bucket_end, dimensions_json)
);

CREATE TABLE daily_usage (
    day_utc TEXT NOT NULL,
    user_id TEXT NOT NULL,
    downstream_token_id INTEGER NOT NULL REFERENCES downstream_tokens(id),
    key_group INTEGER NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    requests INTEGER NOT NULL DEFAULT 0,
    successes INTEGER NOT NULL DEFAULT 0,
    unknown_usage INTEGER NOT NULL DEFAULT 0,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(day_utc, user_id, downstream_token_id, key_group, provider, model)
);
CREATE INDEX idx_daily_key ON daily_usage(key_group, day_utc);
PRAGMA user_version = 1;
COMMIT;
