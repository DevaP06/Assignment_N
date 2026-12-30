"""SQLite: one connection per transaction, write lock taken before the first read."""
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS drafts(
  id TEXT PRIMARY KEY, blueprint_json TEXT NOT NULL, source TEXT NOT NULL, model_id TEXT,
  prompt_version TEXT, latency_ms INTEGER, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS mocks(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, blueprint_json TEXT NOT NULL, source TEXT NOT NULL,
  model_id TEXT, prompt_version TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS records(
  mock_id TEXT NOT NULL REFERENCES mocks(id), resource TEXT NOT NULL, id TEXT NOT NULL,
  data_json TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  PRIMARY KEY (mock_id, resource, id));
CREATE TABLE IF NOT EXISTS logs(
  id INTEGER PRIMARY KEY, mock_id TEXT NOT NULL REFERENCES mocks(id), method TEXT NOT NULL,
  path TEXT NOT NULL, status_code INTEGER NOT NULL, elapsed_ms REAL NOT NULL,
  error_code TEXT, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS logs_by_mock ON logs(mock_id, id);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            yield db
        finally:
            db.close()

    @contextmanager
    def _transaction(self, begin: str):
        with self._connect() as db:
            db.execute(begin)
            try:
                yield db
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise

    def read(self):
        return self._transaction("BEGIN")

    def write(self):
        return self._transaction("BEGIN IMMEDIATE")

    def one(self, sql: str, args=()) -> sqlite3.Row | None:
        with self.read() as db:
            return db.execute(sql, args).fetchone()

    def all(self, sql: str, args=()) -> list[sqlite3.Row]:
        with self.read() as db:
            return db.execute(sql, args).fetchall()
