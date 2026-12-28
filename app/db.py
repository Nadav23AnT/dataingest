import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
  id INTEGER PRIMARY KEY, path TEXT NOT NULL, name TEXT NOT NULL, ext TEXT,
  size INTEGER, mtime REAL, state TEXT NOT NULL, reason TEXT, layer TEXT,
  sha256 TEXT, dup_of INTEGER, approved INTEGER DEFAULT 0, snippet TEXT,
  ai_decision TEXT, ai_conf REAL, ai_reason TEXT, doc_type TEXT, topic TEXT, subtopic TEXT,
  source INTEGER DEFAULT 0, collection_id TEXT, uploaded INTEGER, gcs_uri TEXT, upload_error TEXT
);
CREATE INDEX IF NOT EXISTS files_state ON files(state, reason);
CREATE INDEX IF NOT EXISTS files_size ON files(size);
CREATE TABLE IF NOT EXISTS skipped_dirs (path TEXT NOT NULL, reason TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


class RunDB:
    def __init__(self, path: str):
        self.path = path
        self.lock = threading.Lock()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)

    def write(self, sql: str, rows):
        with self.lock:
            self.conn.executemany(sql, rows)
            self.conn.commit()

    def read(self, sql: str, args=()):
        with self.lock:
            return self.conn.execute(sql, args).fetchall()

    def close(self):
        with self.lock:
            self.conn.close()
