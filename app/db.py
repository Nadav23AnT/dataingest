import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
  id INTEGER PRIMARY KEY, path TEXT NOT NULL, name TEXT NOT NULL, ext TEXT,
  size INTEGER, mtime REAL, state TEXT NOT NULL, reason TEXT, layer TEXT,
  sha256 TEXT, dup_of INTEGER, approved INTEGER DEFAULT 0, snippet TEXT,
  ai_decision TEXT, ai_conf REAL, ai_reason TEXT, doc_type TEXT, topic TEXT, subtopic TEXT,
  source INTEGER DEFAULT 0, collection_id TEXT, uploaded INTEGER, gcs_uri TEXT, upload_error TEXT,
  dir INTEGER, qhash TEXT, ai_first TEXT
);
CREATE INDEX IF NOT EXISTS files_state ON files(state, reason);
CREATE TABLE IF NOT EXISTS skipped_dirs (path TEXT NOT NULL, reason TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""
PAGE = 2000


class RunDB:
    def __init__(self, path: str):
        self.path = path
        self.lock = threading.Lock()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")      # safe against a crash of the app; WAL keeps the file consistent
        self.conn.executescript(SCHEMA)
        self.conn.execute("CREATE TEMP TABLE work (id INTEGER PRIMARY KEY, extra)")

    def write(self, sql: str, rows):
        self.write_all([(sql, rows)])

    def write_all(self, steps):
        """Several statements in one transaction."""
        with self.lock:
            try:
                for sql, rows in steps:
                    self.conn.executemany(sql, rows)
                self.conn.commit()
            except BaseException:
                self.conn.rollback()
                raise

    def run(self, sql: str, args=()):
        with self.lock:
            self.conn.execute(sql, args)
            self.conn.commit()

    def read(self, sql: str, args=()):
        with self.lock:
            return self.conn.execute(sql, args).fetchall()

    def one(self, sql: str, args=()):
        return self.read(sql, args)[0][0]

    def snapshot(self, sql: str, args=()) -> int:
        """Fix the list of rows a step will go through. `sql` selects (id, extra). Returns how many."""
        with self.lock:
            self.conn.execute("DELETE FROM work")
            n = self.conn.execute("INSERT INTO work " + sql, args).rowcount
            self.conn.commit()
        return n

    def pages(self, cols: str, size: int = PAGE):
        """The snapshot's rows, one page at a time, so memory does not grow with the number of files."""
        last = -1
        while True:
            rows = self.read(f"SELECT files.id,{cols} FROM work JOIN files ON files.id=work.id "
                             "WHERE work.id>? ORDER BY work.id LIMIT ?", (last, size))
            if not rows:
                return
            yield rows
            last = rows[-1][0]

    def rows(self, cols: str, size: int = PAGE):
        for page in self.pages(cols, size):
            yield from page

    def set_meta(self, key: str, value: str):
        self.write("INSERT OR REPLACE INTO meta VALUES(?,?)", [(key, value)])

    def get_meta(self, key: str):
        r = self.read("SELECT value FROM meta WHERE key=?", (key,))
        return r[0][0] if r else None

    def close(self):
        with self.lock:
            self.conn.close()
