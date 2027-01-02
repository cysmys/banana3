"""Versioned SQLite schema for Web accounts. Desktop databases are never opened."""

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

MIGRATIONS = (
    (
        """CREATE TABLE users (
            id TEXT PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','user')),
            enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
            created_at INTEGER NOT NULL, password_changed_at INTEGER NOT NULL
        )""",
        """CREATE TABLE sessions (
            token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            csrf_token TEXT NOT NULL, created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL
        )""",
        "CREATE INDEX sessions_user_idx ON sessions(user_id)",
        "CREATE INDEX sessions_expiry_idx ON sessions(expires_at)",
        """CREATE TABLE login_attempts (
            id INTEGER PRIMARY KEY, scope TEXT NOT NULL, created_at INTEGER NOT NULL
        )""",
        "CREATE INDEX login_attempts_scope_idx ON login_attempts(scope, created_at)",
        "CREATE INDEX login_attempts_time_idx ON login_attempts(created_at)",
    ),
    (
        """CREATE TABLE assets (
            id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id),
            kind TEXT NOT NULL CHECK(kind IN ('upload','mask','result')),
            width INTEGER NOT NULL, height INTEGER NOT NULL, size_bytes INTEGER NOT NULL,
            sha256 TEXT NOT NULL, created_at INTEGER NOT NULL, job_id TEXT
        )""",
        "CREATE INDEX assets_owner_idx ON assets(owner_id, created_at)",
        """CREATE TABLE generation_jobs (
            id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id),
            idempotency_key TEXT NOT NULL, fingerprint TEXT NOT NULL, request_json TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('queued','running','succeeded','failed','timed_out')),
            created_at INTEGER NOT NULL, started_at INTEGER, finished_at INTEGER,
            deadline INTEGER, run_token TEXT, dispatched_at INTEGER, error_code TEXT,
            usage_json TEXT, UNIQUE(owner_id, idempotency_key)
        )""",
        "CREATE INDEX jobs_queue_idx ON generation_jobs(status, created_at)",
        "CREATE INDEX jobs_owner_idx ON generation_jobs(owner_id, created_at)",
        "CREATE INDEX assets_job_idx ON assets(job_id)",
    ),
    (
        "ALTER TABLE generation_jobs ADD COLUMN analysis_json TEXT",
    ),
    (
        "ALTER TABLE generation_jobs ADD COLUMN duration_seconds REAL",
        "ALTER TABLE generation_jobs ADD COLUMN provider_origin TEXT",
        """CREATE TABLE history_metadata (
            asset_id TEXT PRIMARY KEY REFERENCES assets(id), metadata_json TEXT NOT NULL
        )""",
        """CREATE TABLE legacy_imports (
            source_key TEXT PRIMARY KEY, category TEXT NOT NULL, owner_id TEXT NOT NULL REFERENCES users(id),
            source_sha256 TEXT NOT NULL, target_id TEXT NOT NULL, imported_at INTEGER NOT NULL
        )""",
        """CREATE TABLE imported_usage (
            id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id), completed_at INTEGER NOT NULL,
            operation_type TEXT NOT NULL, succeeded INTEGER NOT NULL, duration_seconds REAL,
            provider_origin TEXT, actual_cost TEXT, actual_currency TEXT, actual_cost_cny TEXT,
            estimated_cost_cny TEXT, quota_consumed TEXT, quota_unit TEXT, quota_currency TEXT,
            source_metadata_json TEXT
        )""",
        """CREATE TABLE legacy_batches (
            id INTEGER PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id), fingerprint TEXT NOT NULL,
            report_json TEXT NOT NULL, result_json TEXT NOT NULL, imported_at INTEGER NOT NULL
        )""",
        "CREATE INDEX imported_usage_owner_time ON imported_usage(owner_id, completed_at)",
        "CREATE INDEX assets_history_idx ON assets(owner_id, created_at, id)",
    ),
    (
        """CREATE TABLE server_provider_config (
            id INTEGER PRIMARY KEY CHECK(id=1), base_url TEXT NOT NULL, model TEXT NOT NULL,
            vision_model TEXT NOT NULL, key_source TEXT NOT NULL CHECK(key_source IN ('env','stored','none')),
            encrypted_key TEXT, updated_at INTEGER NOT NULL
        )""",
        """CREATE TABLE user_preferences (
            user_id TEXT PRIMARY KEY REFERENCES users(id), low_quota_cny TEXT NOT NULL DEFAULT '20.00'
        )""",
    ),
    (
        """CREATE TABLE hidden_jobs (
            job_id TEXT PRIMARY KEY REFERENCES generation_jobs(id) ON DELETE CASCADE,
            owner_id TEXT NOT NULL REFERENCES users(id)
        )""",
    ),
    (
        """CREATE TABLE asset_annotations (
            asset_id TEXT PRIMARY KEY REFERENCES assets(id) ON DELETE CASCADE,
            owner_id TEXT NOT NULL REFERENCES users(id), annotations_json TEXT NOT NULL
        )""",
    ),
    (
        """CREATE TABLE user_provider_keys (
            user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            encrypted_key TEXT NOT NULL, base_origin TEXT NOT NULL
        )""",
    ),
    (
        "ALTER TABLE users ADD COLUMN admin_note TEXT NOT NULL DEFAULT ''",
    ),
    (
        """CREATE TABLE credit_wallets (user_id TEXT PRIMARY KEY REFERENCES users(id),
            balance_cents INTEGER NOT NULL CHECK(balance_cents >= 0))""",
        """CREATE TABLE credit_settings (id INTEGER PRIMARY KEY CHECK(id=1),
            price_cents INTEGER NOT NULL CHECK(price_cents > 0))""",
        "INSERT INTO credit_settings VALUES (1, 40)",
        """CREATE TABLE credit_ledger (id INTEGER PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
            kind TEXT NOT NULL CHECK(kind IN ('initial','topup','generation')), amount_cents INTEGER NOT NULL,
            balance_cents INTEGER NOT NULL, created_at INTEGER NOT NULL, actor_id TEXT REFERENCES users(id),
            job_id TEXT UNIQUE REFERENCES generation_jobs(id), request_key TEXT UNIQUE)""",
        "CREATE INDEX credit_ledger_user_time ON credit_ledger(user_id, created_at DESC, id DESC)",
        """CREATE TABLE job_credit (job_id TEXT PRIMARY KEY REFERENCES generation_jobs(id),
            price_cents INTEGER NOT NULL CHECK(price_cents > 0))""",
        "INSERT INTO credit_wallets SELECT id, 2000 FROM users",
        """INSERT INTO credit_ledger(user_id,kind,amount_cents,balance_cents,created_at)
            SELECT id,'initial',2000,2000,CAST(strftime('%s','now') AS INTEGER) FROM users""",
        """CREATE TRIGGER new_user_credit AFTER INSERT ON users BEGIN
            INSERT INTO credit_wallets VALUES (NEW.id,2000);
            INSERT INTO credit_ledger(user_id,kind,amount_cents,balance_cents,created_at)
            VALUES (NEW.id,'initial',2000,2000,NEW.created_at); END""",
    ),
    (
        """CREATE TABLE style_catalogs (
            kind TEXT PRIMARY KEY CHECK(kind IN ('prompt','preset'))
        )""",
        """CREATE TABLE web_styles (
            kind TEXT NOT NULL REFERENCES style_catalogs(kind),
            position INTEGER NOT NULL CHECK(position >= 0),
            name TEXT NOT NULL, category TEXT NOT NULL, prompt TEXT NOT NULL, preview BLOB,
            PRIMARY KEY (kind, position)
        )""",
    ),
    (
        """CREATE TABLE r2_asset_copies (
            asset_id TEXT PRIMARY KEY REFERENCES assets(id) ON DELETE CASCADE,
            target TEXT NOT NULL, ready INTEGER NOT NULL DEFAULT 0 CHECK(ready IN (0,1)),
            attempts INTEGER NOT NULL DEFAULT 0, retry_at INTEGER NOT NULL DEFAULT 0
        )""",
        "CREATE INDEX r2_pending_copies ON r2_asset_copies(target, ready, retry_at)",
    ),
    (
        """ALTER TABLE assets ADD COLUMN media_type TEXT NOT NULL DEFAULT 'image/png'
            CHECK(media_type IN ('image/png','image/jpeg','image/webp'))""",
    ),
    (
        """CREATE TABLE camera_prompt_settings (
            id INTEGER PRIMARY KEY CHECK(id=1), template TEXT NOT NULL
        )""",
    ),
    (
        """CREATE TABLE layout_prompt_settings (
            id INTEGER PRIMARY KEY CHECK(id=1), template TEXT NOT NULL
        )""",
    ),
    (
        """ALTER TABLE credit_settings ADD COLUMN initial_cents INTEGER NOT NULL DEFAULT 2000
            CHECK(initial_cents BETWEEN 0 AND 100000000)""",
        "DROP TRIGGER new_user_credit",
        """CREATE TRIGGER new_user_credit AFTER INSERT ON users BEGIN
            INSERT INTO credit_wallets(user_id,balance_cents)
            SELECT NEW.id,initial_cents FROM credit_settings WHERE id=1;
            INSERT INTO credit_ledger(user_id,kind,amount_cents,balance_cents,created_at)
            SELECT NEW.id,'initial',initial_cents,initial_cents,NEW.created_at FROM credit_settings WHERE id=1;
        END""",
    ),
    (
        "ALTER TABLE users ADD COLUMN issued_password BLOB",
    ),
    (
        """ALTER TABLE credit_settings ADD COLUMN low_quota_cents INTEGER NOT NULL DEFAULT 2000
            CHECK(low_quota_cents BETWEEN 0 AND 100000000)""",
    ),
    (
        """ALTER TABLE users ADD COLUMN guide_status TEXT NOT NULL DEFAULT 'new'
            CHECK(guide_status IN ('new','skipped','completed'))""",
    ),
    (
        """ALTER TABLE users ADD COLUMN annotation_lesson INTEGER NOT NULL DEFAULT 0
            CHECK(annotation_lesson BETWEEN 0 AND 3)""",
    ),
    (
        "ALTER TABLE users ADD COLUMN inpaint_lesson_done INTEGER NOT NULL DEFAULT 0 CHECK(inpaint_lesson_done IN (0,1))",
    ),
    (
        "ALTER TABLE users ADD COLUMN box_lesson_done INTEGER NOT NULL DEFAULT 0 CHECK(box_lesson_done IN (0,1))",
    ),
    (
        "ALTER TABLE assets ADD COLUMN unread INTEGER NOT NULL DEFAULT 0 CHECK(unread IN (0,1))",
    ),
    (
        """CREATE TABLE analysis_prompt_settings (
            id INTEGER PRIMARY KEY CHECK(id=1), template TEXT NOT NULL
        )""",
    ),
    (
        """CREATE TABLE help_settings (
            id INTEGER PRIMARY KEY CHECK(id=1), manual_url TEXT NOT NULL
        )""",
    ),
    (
        """CREATE TABLE credit_refunds (
            charge_id INTEGER PRIMARY KEY REFERENCES credit_ledger(id),
            actor_id TEXT NOT NULL REFERENCES users(id),
            amount_cents INTEGER NOT NULL CHECK(amount_cents > 0),
            balance_cents INTEGER NOT NULL CHECK(balance_cents >= 0),
            created_at INTEGER NOT NULL
        )""",
        """CREATE TRIGGER validate_credit_refund BEFORE INSERT ON credit_refunds
            WHEN NOT EXISTS (
                SELECT 1 FROM credit_ledger l JOIN generation_jobs j
                ON j.id=l.job_id AND j.owner_id=l.user_id
                WHERE l.id=NEW.charge_id AND l.kind='generation' AND j.status='succeeded'
                AND -l.amount_cents=NEW.amount_cents)
            BEGIN SELECT RAISE(ABORT, 'invalid refund'); END""",
    ),
    (
        "ALTER TABLE generation_jobs ADD COLUMN request_model TEXT",
        "ALTER TABLE generation_jobs ADD COLUMN upstream_status INTEGER",
        "ALTER TABLE generation_jobs ADD COLUMN upstream_id TEXT",
        "ALTER TABLE generation_jobs ADD COLUMN upstream_ms INTEGER",
        """CREATE INDEX generation_errors_time ON generation_jobs(finished_at DESC,id DESC)
           WHERE status IN ('failed','timed_out')""",
    ),
    (
        """CREATE TABLE task_limits (
            id INTEGER PRIMARY KEY CHECK(id=1),
            global_concurrency INTEGER NOT NULL CHECK(global_concurrency BETWEEN 1 AND 100),
            user_concurrency INTEGER NOT NULL CHECK(user_concurrency BETWEEN 1 AND global_concurrency),
            max_global_queue INTEGER NOT NULL CHECK(max_global_queue BETWEEN global_concurrency AND 500),
            max_user_queue INTEGER NOT NULL CHECK(max_user_queue BETWEEN user_concurrency AND max_global_queue)
        )""",
    ),
)


class Database:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA busy_timeout=10000")
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback()
                raise

    def migrate(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
        with self.transaction() as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version > len(MIGRATIONS):
                raise RuntimeError("账号数据库版本高于当前程序支持的版本")
            for index in range(version, len(MIGRATIONS)):
                for statement in MIGRATIONS[index]:
                    conn.execute(statement)
                conn.execute(f"PRAGMA user_version={index + 1}")
