"""One run: scan -> local rules -> duplicates -> versions and text -> AI -> topic forest -> upload.

Built for millions of files: every step streams from the run's database in pages, workers run in
parallel, and one coordinator thread owns the counters and the writes. Memory follows the number of
workers and the size of one folder, not the number of files.
"""
import hashlib
import itertools
import json
import os
import queue
import tempfile
import threading
import time
from collections import Counter, deque

from . import ai, collections as coll, export, extract, rules, targets, userrules, versions
from .db import RunDB
from .i18n import t
from .parallel import ProcessWorkers, Throttle, pmap, pmap_chunks, retry

INSERT = ("INSERT INTO files(path,name,ext,size,mtime,state,reason,layer,source,dir) "
          "VALUES(?,?,?,?,?,?,?,?,?,?)")
SET_STATE = "UPDATE files SET state=?,reason=?,layer=? WHERE id=?"
SET_AI = "UPDATE files SET ai_decision=?,ai_conf=?,ai_reason=?,doc_type=?,topic=?,subtopic=? WHERE id=?"
AI_TODO = ("ai_decision IS NULL AND (state='pending' OR "
           "(state='review' AND reason IN ('draft_suspect','version_unclear')))")
AI_KEYS = ("id", "path", "name", "ext", "size", "mtime", "snippet", "approved", "state", "reason", "ai_first")
HEAD = 64 * 1024                # the quick fingerprint reads this much from each end of a file
PARSE_LIMIT = 200 * 1024 * 1024 # larger documents are not opened locally; you decide on them
PARSE_SECONDS = 60
SHARD = 100_000                 # documents per manifest file
LIMITS = {"scan_workers": 8, "extract_workers": 0, "upload_workers": 16}
BUSY = ("scanning", "dedup", "content", "ai", "upload")
UP_KEYS = ("id", "path", "name", "ext", "size", "mtime", "sha256", "no_text", "approved", "ai_decision",
           "doc_type", "topic", "subtopic", "collection_id", "source")
UP_COLS = ("path,name,ext,size,mtime,sha256,snippet IS NULL,approved,ai_decision,doc_type,topic,subtopic,"
           "collection_id,source")


def long_path(p: str) -> str:
    """Windows: lift the 260-character limit."""
    if os.name != "nt" or p.startswith("\\\\?\\"):
        return p
    p = os.path.abspath(p)
    if p.startswith("\\\\"):
        return "\\\\?\\UNC\\" + p[2:]
    return "\\\\?\\" + p


def _contains(folder: str, path: str) -> bool:
    """True when path is the folder itself or somewhere inside it."""
    a, b = (os.path.normcase(os.path.realpath(p)) for p in (folder, path))
    return b == a or b.startswith(a.rstrip(os.sep) + os.sep)


def storable(text: str) -> str:
    """File names and document text can hold broken Unicode that a database refuses."""
    return text.encode("utf-8", "replace").decode("utf-8")


def fingerprint(path: str, size: int):
    """(quick hash, full hash or None). Small files are read once and get both."""
    with open(long_path(path), "rb") as f:
        if size <= 2 * HEAD:
            full = hashlib.sha256(f.read()).hexdigest()
            return full, full
        h = hashlib.sha256(f.read(HEAD))
        f.seek(-HEAD, os.SEEK_END)
        h.update(f.read(HEAD))
        return h.hexdigest(), None


def full_hash(path: str, stop) -> str | None:
    h = hashlib.sha256()
    with open(long_path(path), "rb") as f:
        while chunk := f.read(1 << 20):
            if stop.is_set():
                return None
            h.update(chunk)
    return h.hexdigest()


class Run:
    def __init__(self, root, types: list, level: str, db_path: str, rules_path: str = "", sources=None, taxonomy_path="",
                 limits=None):
        self.limits = {**LIMITS, **{k: v for k, v in (limits or {}).items() if k in LIMITS}}
        self._decide_lock = threading.Lock()
        self.roots = [root] if isinstance(root, str) else list(root)
        # one entry per root: stable id, display name, path
        self.sources = sources or [{"id": f"s{i + 1}", "name": os.path.basename(r.rstrip("\\/")) or r, "path": r}
                                   for i, r in enumerate(self.roots)]
        self.taxonomy_path = taxonomy_path
        self.taxonomy = coll.load(taxonomy_path)
        self.new_nodes = set()        # nodes this run added; the structure waits for approval while any exist
        self.structure_ok = True
        self.split = {"ratio": 0.02, "min_docs": 200, "max_depth": 4}
        self.run_id = time.strftime("%Y%m%d-%H%M%S")
        self.up = {"total": 0, "done": 0, "bytes_total": 0, "bytes_done": 0, "failed": 0, "ran": False}
        self.delivery = None
        root = "  |  ".join(self.roots)
        self.rules_path = rules_path
        self.folder_rules = userrules.load(rules_path) if rules_path else {}
        self.layers = Counter()
        self.ai_error = None
        self.ai = {"total": 0, "done": 0, "calls": 0, "cached": 0, "second_opinions": 0,
                   "tokens_in": 0, "tokens_out": 0, "ran": False, "keep": 0, "drop": 0, "ask": 0}
        self.extract_total = 0
        self.extract_done = 0
        self.root = root
        self.types = types
        self.level = level
        self.exts = {e for t in types for e in rules.FILE_TYPES.get(t, [])}
        self.db = RunDB(db_path)
        self.phase = "scanning"
        self.error = None
        self.started = time.time()
        self.finished = None
        self.scanned = 0
        self.states = Counter()
        self.reasons = Counter()
        self.skipped_dirs = 0
        self.hash_total = 0
        self.hash_done = 0
        self.current = ""
        self.recent = deque(maxlen=8)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._work, daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop.set()

    # ---- continue after the app was closed -----------------------------
    def _save(self):
        """What the database rows do not say. Written after every finished step."""
        self.db.set_meta("run", json.dumps({
            "roots": self.roots, "types": self.types, "level": self.level, "sources": self.sources, "run_id": self.run_id,
            "scanned": self.scanned, "skipped_dirs": self.skipped_dirs, "elapsed": time.time() - self.started,
            "ai": {k: self.ai[k] for k in ("calls", "cached", "second_opinions", "tokens_in", "tokens_out")},
            "new_nodes": sorted(self.new_nodes), "structure_ok": self.structure_ok, "delivery": self.delivery}, ensure_ascii=False))

    @staticmethod
    def saved(db_path: str):
        """A short description of a run that can be continued, or None."""
        import sqlite3
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            try:
                m = json.loads(conn.execute("SELECT value FROM meta WHERE key='run'").fetchone()[0])
                left = dict(conn.execute("SELECT state,COUNT(*) FROM files WHERE state IN ('pending','review') GROUP BY state"))
                up = conn.execute("SELECT COUNT(*) FROM files WHERE uploaded=1").fetchone()[0]
            finally:
                conn.close()
            return {"run_id": m["run_id"], "roots": m["roots"], "scanned": m["scanned"], "delivered": bool(m["delivery"]),
                    "pending": left.get("pending", 0), "review": left.get("review", 0), "uploaded": up}
        except Exception:       # not a run of this version, or its sorting never finished
            return None

    @classmethod
    def resume(cls, db_path: str, rules_path: str = "", taxonomy_path="", limits=None):
        """Open a run whose sorting finished. The AI and upload steps continue from the files still waiting."""
        db = RunDB(db_path)
        raw = db.get_meta("run")
        db.close()
        if not raw:
            raise ValueError(t("This run cannot be continued, because its sorting did not finish."))
        m = json.loads(raw)
        run = cls(m["roots"], m["types"], m["level"], db_path, rules_path, m["sources"], taxonomy_path, limits)
        run.run_id, run.scanned, run.skipped_dirs = m["run_id"], m["scanned"], m["skipped_dirs"]
        run.new_nodes = {n for n in m["new_nodes"] if n in coll.by_id(run.taxonomy)}
        run.structure_ok, run.delivery = m["structure_ok"], m["delivery"]
        for state, reason, n in run.db.read("SELECT state,reason,COUNT(*) FROM files GROUP BY state,reason"):
            run.states[state] += n
            if reason:
                run.reasons[(state, reason)] += n
        for layer, n in run.db.read("SELECT layer,COUNT(*) FROM files WHERE layer IS NOT NULL GROUP BY layer"):
            run.layers[layer] += n
        run.ai.update(m["ai"])
        for decision, n in run.db.read("SELECT ai_decision,COUNT(*) FROM files WHERE ai_decision IS NOT NULL GROUP BY ai_decision"):
            run.ai[decision] += n
            run.ai["done"] += n
        run.ai["total"], run.ai["ran"] = run.ai["done"], run.ai["done"] > 0
        n, size = run.db.read("SELECT COUNT(*),COALESCE(SUM(size),0) FROM files WHERE uploaded=1")[0]
        run.up.update(done=n, total=n, bytes_done=size, bytes_total=size, ran=n > 0)
        run.phase, run.finished = "done", time.time()
        run.started = run.finished - m["elapsed"]
        return run

    # ---- worker -----------------------------------------------------
    def _work(self):
        try:
            self._scan()
            if not self._stop.is_set():
                self.phase = "dedup"
                self._dedup()
            if not self._stop.is_set():
                self.phase = "content"
                self._versions()
                self._extract()
            self._apply_folder_rules()
            if not self._stop.is_set():
                self._save()
            self.phase = "stopped" if self._stop.is_set() else "done"
        except Exception as ex:  # surfaced in the UI, never swallowed
            self.error = repr(ex)
            self.phase = "error"
        finally:
            self.finished = time.time()

    def _decide(self, name, state, reason, layer):
        self.states[state] += 1
        if reason:
            self.reasons[(state, reason)] += 1
        if state != "pending":
            self.layers[layer] += 1
            self.recent.appendleft({"name": name, "state": state, "reason": reason, "layer": layer})

    def _scan(self):
        """Folders are walked by several threads. They hand finished rows to this thread, which counts and stores them."""
        dirs, out = queue.LifoQueue(), queue.Queue(maxsize=64)
        lock, ids, abort = threading.Lock(), itertools.count(1), threading.Event()
        left = [len(self.roots)]

        def add(path, src):
            with lock:
                left[0] += 1
            dirs.put((path, src))

        def worker():
            while True:
                item = dirs.get()
                if item is None:
                    return
                try:
                    if not self._stop.is_set() and not abort.is_set():
                        self._scan_dir(*item, next(ids), add, out.put)
                except Exception as ex:
                    out.put(ex)
                with lock:
                    left[0] -= 1
                    last = left[0] == 0
                if last:
                    out.put(None)

        for i, r in enumerate(self.roots):
            dirs.put((r, i))
        threads = [threading.Thread(target=worker, daemon=True) for _ in range(max(1, self.limits["scan_workers"]))]
        for t in threads:
            t.start()
        try:
            while (item := out.get()) is not None:
                if isinstance(item, Exception):
                    raise item
                self.current, rows, skipped = item
                self.db.write_all([(INSERT, rows), ("INSERT INTO skipped_dirs VALUES(?,?)", skipped)])
                self.skipped_dirs += len(skipped)
                self.scanned += len(rows)
                for _, name, _, _, _, state, reason, layer, _, _ in rows:
                    self._decide(name, state, reason, layer)
        finally:
            abort.set()
            for _ in threads:
                dirs.put(None)
            while any(t.is_alive() for t in threads):       # never leave a worker blocked on a full queue
                try:
                    out.get(timeout=0.05)
                except queue.Empty:
                    pass

    def _scan_dir(self, d, src, dir_id, add, emit):
        rows, skipped = [], []
        try:
            it = os.scandir(long_path(d))
        except OSError:
            emit((storable(d), [], [(storable(d), "no_access")]))
            return
        with it:
            while not self._stop.is_set():
                try:
                    e = next(it)
                except StopIteration:
                    break
                except OSError:                              # the share went away in the middle of the folder
                    skipped.append((storable(d), "no_access"))
                    break
                path = os.path.join(d, e.name)
                safe, name = storable(path), storable(e.name)
                try:
                    st = e.stat(follow_symlinks=False)
                    attrs = getattr(st, "st_file_attributes", 0)
                    is_link = e.is_symlink() or (hasattr(e, "is_junction") and e.is_junction())
                    if e.is_dir(follow_symlinks=False):
                        why = "link" if is_link else rules.skip_dir(e.name, attrs)
                        if why:
                            skipped.append((safe, why))
                        else:
                            add(path, src)
                        continue
                    layer = "rules"
                    decision = ("excluded", "link") if is_link else rules.classify(e.name, st.st_size, attrs, self.exts)
                    ext = os.path.splitext(name)[1].lower()
                    if decision is None and safe != path:
                        decision = ("failed", "bad_name")    # the stored path could not find the file again
                    if decision is None:
                        decision = rules.check_header(long_path(path), ext)
                    state, reason = decision or ("pending", None)
                    if state == "failed":
                        layer = "scan"
                    rows.append((safe, name, ext, st.st_size, st.st_mtime, state, reason,
                                 layer if state != "pending" else None, src, dir_id))
                except OSError:
                    rows.append((safe, name, "", None, None, "failed", "unreadable", "scan", src, dir_id))
                if len(rows) >= 2000:
                    emit((storable(d), rows, skipped))
                    rows, skipped = [], []
        if rows or skipped:
            emit((storable(d), rows, skipped))

    def _dedup(self):
        """Exact duplicates. Same size, then same first and last 64 KB, and only then a full read."""
        workers = self.limits["scan_workers"]
        self.db.run("CREATE INDEX IF NOT EXISTS files_size ON files(size)")
        self.hash_total = self.db.snapshot(
            "SELECT id,NULL FROM files WHERE state='pending' AND size IN "
            "(SELECT size FROM files WHERE state='pending' GROUP BY size HAVING COUNT(*)>1)")

        def quick(row):
            try:
                return row, fingerprint(row[1], row[3] or 0)
            except OSError:
                return row, None

        def full(row):
            try:
                return row, (None, full_hash(row[1], self._stop))
            except OSError:
                return row, None

        def consume(fn, sql, values):
            hashes, failed = [], []

            def flush():
                self.db.write_all([(sql, hashes), (SET_STATE, failed)])
                hashes.clear()
                failed.clear()

            for (fid, path, name, _), found in pmap_chunks(fn, self.db.rows("path,name,size"), workers, self._stop):
                self.current = path
                self.hash_done += 1
                if found is None:
                    self._move(failed, fid, name, "failed", "unreadable", "scan")
                else:
                    hashes.append((*values(found), fid))
                if len(hashes) + len(failed) >= 500:
                    flush()
            flush()

        consume(quick, "UPDATE files SET qhash=?,sha256=? WHERE id=?", lambda h: h)
        if self._stop.is_set():
            return
        self.db.run("CREATE INDEX IF NOT EXISTS files_quick ON files(size,qhash) WHERE qhash IS NOT NULL")
        self.hash_total += self.db.snapshot(
            "SELECT id,NULL FROM files WHERE state='pending' AND sha256 IS NULL AND qhash IS NOT NULL AND (size,qhash) IN "
            "(SELECT size,qhash FROM files WHERE state='pending' AND qhash IS NOT NULL GROUP BY size,qhash HAVING COUNT(*)>1)")
        consume(full, "UPDATE files SET sha256=? WHERE id=?", lambda h: (h[1],))
        if self._stop.is_set():
            return
        # keep the most recently modified copy of each
        self.db.snapshot("SELECT id,keep FROM (SELECT id, FIRST_VALUE(id) OVER (PARTITION BY size,sha256 ORDER BY mtime DESC,id DESC) AS keep "
                         "FROM files WHERE state='pending' AND sha256 IS NOT NULL) WHERE id!=keep")
        for page in self.db.pages("name,work.extra"):
            for _, name, _ in page:
                self.states["pending"] -= 1
                self._decide(name, "excluded", "duplicate", "rules")
            self.db.write("UPDATE files SET state='excluded',reason='duplicate',layer='rules',dup_of=? WHERE id=?",
                          [(keep, fid) for fid, _, keep in page])

    def _move(self, updates, fid, name, state, reason, layer="content"):
        """A pending file gets a decision."""
        self.states["pending"] -= 1
        self._decide(name, state, reason, layer)
        updates.append((state, reason, layer, fid))

    def _folders(self):
        """The undecided files, one folder at a time."""
        self.db.run("CREATE INDEX IF NOT EXISTS files_dir ON files(dir,id)")
        last, group, folder = (0, 0), [], None
        while True:
            rows = self.db.read("SELECT dir,id,name,ext,mtime FROM files WHERE (dir,id)>(?,?) AND state='pending' "
                                "ORDER BY dir,id LIMIT 5000", last)
            if not rows:
                break
            for r in rows:
                if r[0] != folder and group:
                    yield group
                    group = []
                folder = r[0]
                group.append(r[1:])
            last = rows[-1][:2]
        if group:
            yield group

    def _versions(self):
        updates = []
        for files in self._folders():
            if self._stop.is_set():
                break
            clusters, settled = {}, set()
            for fid, name, ext, mtime in files:
                clusters.setdefault((ext, versions.base_key(name)), []).append((mtime, fid, name))
            for members in clusters.values():
                if len(members) < 2 or not any(versions.has_marker(m[2]) for m in members):
                    continue
                keep = versions.pick_latest(members)
                settled.add(keep[1])
                for m in members:
                    if m is keep:
                        continue
                    settled.add(m[1])
                    if self.level == "conservative":
                        self._move(updates, m[1], m[2], "review", "version_unclear")
                    else:
                        self._move(updates, m[1], m[2], "excluded", "older_version")
            if self.level != "conservative":
                for fid, name, ext, mtime in files:
                    if fid not in settled and versions.is_draft(name):
                        if self.level == "strict":
                            self._move(updates, fid, name, "excluded", "draft")
                        else:
                            self._move(updates, fid, name, "review", "draft_suspect")
            if len(updates) >= 1000:
                self.db.write(SET_STATE, updates)
                updates.clear()
        self.db.write(SET_STATE, updates)

    def _extract(self):
        self.extract_total = self.db.snapshot("SELECT id,NULL FROM files WHERE state='pending'")
        cores = self.limits["extract_workers"] or min(8, os.cpu_count() or 2)
        workers = max(1, min(cores, self.extract_total // 25))       # a small run does not pay for many processes
        parsers = ProcessWorkers(extract.extract, PARSE_SECONDS)
        updates, snippets = [], []

        def read(row):
            _, path, _, ext, size = row
            if not extract.needs_parser(ext):
                return row, extract.extract(long_path(path), ext)
            if (size or 0) > PARSE_LIMIT:
                return row, (None, "too_large")
            return row, parsers.call(long_path(path), ext, stop=self._stop, on_timeout=(None, "too_slow"), on_crash=(None, "corrupt"))

        def flush():
            self.db.write_all([(SET_STATE, updates), ("UPDATE files SET snippet=? WHERE id=?", snippets)])
            updates.clear()
            snippets.clear()

        try:
            for (fid, path, name, _, _), result in pmap_chunks(read, self.db.rows("path,name,ext,size"), workers, self._stop):
                self.current = path
                if result is None:          # stopped in the middle of this file
                    continue
                text, problem = result
                if problem == "no_access":
                    self._move(updates, fid, name, "failed", problem, "scan")
                elif problem:
                    self._move(updates, fid, name, "review", problem)
                elif text:
                    snippets.append((storable(text), fid))
                self.extract_done += 1
                if len(updates) + len(snippets) >= 200:
                    flush()
        finally:
            parsers.close()
            flush()

    def _apply_folder_rules(self):
        if self.folder_rules:
            self._settle_where(lambda path: userrules.match(self.folder_rules, path), "user_rule")

    # ---- AI layer ---------------------------------------------------
    # Undecided files, plus review items the AI can actually judge (it cannot read scans or locked files).
    def ai_waiting(self):
        """(files, characters of text the cheap model would see)"""
        return self.db.read(f"SELECT COUNT(*), COALESCE(SUM(MIN(LENGTH(COALESCE(snippet,'')),{ai.FAST_CHARS})),0) "
                            f"FROM files WHERE {AI_TODO}")[0]

    def start_ai(self, cfg, engine, cache=None):
        if self.phase in BUSY:
            raise ValueError(t("The run is still active."))
        waiting = self.ai_waiting()[0]
        if not waiting:
            raise ValueError(t("No files are waiting for classification."))
        self._stop.clear()
        engine.stop = self._stop
        self.error = None
        self.ai_error = None
        self.finished = None
        self.phase = "ai"
        self.ai.update(total=self.ai["done"] + waiting, ran=True)
        self._thread = threading.Thread(target=self._ai_work, args=(cfg, engine, cache), daemon=True)
        self._thread.start()

    def _ai_files(self, where):
        self.db.snapshot(f"SELECT id,NULL FROM files WHERE {AI_TODO} AND {where}")
        for r in self.db.rows("path,name,ext,size,mtime,snippet,approved,state,reason,ai_first", 500):
            f = dict(zip(AI_KEYS, r))
            f["modified"] = time.strftime("%Y-%m", time.localtime(f["mtime"])) if f["mtime"] else ""
            yield f

    def _ai_work(self, cfg, engine, cache):
        meta, moves, firsts, answers = [], [], [], []
        workers = max(1, int(cfg.get("ai_workers") or 8))

        def flush():
            self.db.write_all([(SET_AI, meta), (SET_STATE, moves), ("UPDATE files SET ai_first=? WHERE id=?", firsts)])
            if cache and answers:
                cache.put(answers)
            for buf in (meta, moves, firsts, answers):
                buf.clear()

        def settle(f, verdict, ans, remember=True):
            if remember and cache:
                answers.append((ai.Cache.key(f, cfg, self.level), {"final": verdict, "answer": ans}))
            self._ai_settle(f, verdict, ans or {}, meta, moves)
            if len(meta) + len(firsts) >= 500:
                flush()

        def batches(files, size, use_cache):
            batch = []
            for f in files:
                hit = cache.get(ai.Cache.key(f, cfg, self.level)) if use_cache and cache else None
                if hit:
                    self.ai["cached"] += 1
                    settle(f, hit["final"], hit["answer"], remember=False)
                    continue
                batch.append(f)
                if len(batch) == size:
                    yield batch
                    batch = []
            if batch:
                yield batch

        def ask(which):
            return lambda batch: (batch, ai.judge(engine, which, batch))

        def count(result):
            _, calls, tin, tout = result
            self.ai["calls"] += calls
            self.ai["tokens_in"] += tin
            self.ai["tokens_out"] += tout

        try:
            # the cheap model sees everything; what it cannot decide is kept in the database for the strong one
            size = max(5, int(cfg.get("batch_size") or 30))
            for batch, result in pmap(ask("fast"), batches(self._ai_files("ai_first IS NULL"), size, True), workers, self._stop):
                count(result)
                for f in batch:
                    ans = result[0].get(f["id"])
                    verdict = ai.final(ans, self.level)
                    if verdict == "ask":
                        firsts.append((json.dumps(ans or {}, ensure_ascii=False), f["id"]))
                    else:
                        settle(f, verdict, ans)
            flush()
            strong = batches(self._ai_files("ai_first IS NOT NULL"), ai.STRONG_BATCH, False) if not self._stop.is_set() else ()
            for batch, result in pmap(ask("strong"), strong, workers, self._stop):
                count(result)
                self.ai["second_opinions"] += len(batch)
                for f in batch:
                    ans = result[0].get(f["id"]) or json.loads(f["ai_first"]) or {
                        "decision": "unsure", "confidence": 0, "reason": t("The model returned no answer for this file.")}
                    settle(f, ai.final(ans, self.level), ans)
            flush()
            self._apply_folder_rules()
            if not self._stop.is_set():
                self.split = {"ratio": cfg.get("split_ratio", 0.02), "min_docs": cfg.get("split_min", 200),
                              "max_depth": cfg.get("max_depth", 4)}
                self.build_collections(ai.collection_proposer(engine, self.ai), ai.split_proposer(engine, self.ai))
            self._save()
            self.phase = "stopped" if self._stop.is_set() else "done"
        except Exception as ex:   # the local sorting is intact; only the AI step stopped, and it continues from here
            try:
                flush()
                self._save()
            except Exception as again:
                self.error = repr(again)
            stopped = self._stop.is_set()
            self.ai_error = None if stopped else str(ex)
            self.phase = "stopped" if stopped else "done"
        finally:
            if cache:
                cache.close()
            self.finished = time.time()

    def _ai_settle(self, f, verdict, ans, meta, moves):
        if f["approved"]:
            verdict = "keep"          # you already approved it; the AI only describes it

        def text(key):
            return storable(str(ans[key])) if ans.get(key) else None

        conf = ans.get("confidence")
        meta.append((verdict, conf if isinstance(conf, (int, float)) else None, text("reason"), text("doc_type"),
                     text("topic"), text("subtopic"), f["id"]))
        self.current = f["path"]
        self.ai["done"] += 1
        self.ai[verdict] += 1
        if f["state"] == "review":      # the AI settles it, or it stays in your queue as it was
            if verdict != "ask":
                self.states["review"] -= 1
                self.reasons[("review", f["reason"])] -= 1
                if verdict == "drop":
                    self._decide(f["name"], "excluded", "ai_irrelevant", "ai")
                    moves.append(("excluded", "ai_irrelevant", "ai", f["id"]))
                else:
                    self.states["pending"] += 1
                    self.layers["ai"] += 1
                    moves.append(("pending", None, "ai", f["id"]))
        elif verdict == "drop":
            self._move(moves, f["id"], f["name"], "excluded", "ai_irrelevant", "ai")
        elif verdict == "ask":
            self._move(moves, f["id"], f["name"], "review", "ai_unsure", "ai")

    # ---- the topic forest ---------------------------------------------
    def _pairs(self, where="state='pending'", args=()):
        rows = self.db.read(f"SELECT topic, subtopic, COUNT(*) FROM files WHERE {where} AND topic IS NOT NULL "
                            "AND topic != '' GROUP BY topic, subtopic", args)
        return {(t, sub or ""): n for t, sub, n in rows}

    def _apply_taxonomy(self):
        """Write each kept file's node id from the current taxonomy."""
        pairs = self._pairs()
        self.db.run("CREATE INDEX IF NOT EXISTS files_topic ON files(topic,COALESCE(subtopic,''))")
        self.db.write("UPDATE files SET collection_id=? WHERE state='pending' AND topic=? AND COALESCE(subtopic,'')=?",
                      [(coll.node_of(self.taxonomy, t, sub), t, sub) for t, sub in pairs])
        self.db.write("UPDATE files SET collection_id=? WHERE state='pending' AND (topic IS NULL OR topic='')",
                      [(coll.UNCLASSIFIED["id"],)])

    def build_collections(self, propose_roots=None, propose_split=None):
        """Place this run's topics in the saved forest. Only adds: existing nodes keep their ids and meaning."""
        before = {n["id"] for n in self.taxonomy["nodes"]}
        pairs = self._pairs()
        topics = Counter()
        for (t, _), n in pairs.items():
            topics[t] += n
        coll.assign_roots(self.taxonomy, dict(topics), propose_roots)
        coll.split_pass(self.taxonomy, pairs, propose_split, **self.split)
        added = {n["id"] for n in self.taxonomy["nodes"]} - before
        if added:
            self.taxonomy["version"] += 1
            self.new_nodes |= added
            self.structure_ok = False
        if self.taxonomy_path:
            coll.save(self.taxonomy_path, self.taxonomy)
        self._apply_taxonomy()

    def edit_structure(self, op, node_id, name=None, target=None):
        if self.phase in BUSY:
            raise ValueError(t("The run is still active."))
        if op == "rename":
            coll.rename(self.taxonomy, node_id, name)
        elif op == "move":
            coll.move(self.taxonomy, node_id, target or None)
        elif op == "merge":
            coll.merge(self.taxonomy, node_id, target)
            self.new_nodes.discard(node_id)
        else:
            raise ValueError("unknown action")
        self.taxonomy["version"] += 1
        if self.taxonomy_path:
            coll.save(self.taxonomy_path, self.taxonomy)
        self._apply_taxonomy()
        self._save()

    def approve_structure(self):
        self.structure_ok = True
        self._save()

    def collections(self, where="state='pending'"):
        """Every node that holds documents (directly or below it), as rows for the manifest and the handoff screen."""
        tax = self.taxonomy
        direct, total = coll.counts(tax, self._pairs(where))
        unclassified = self.db.read(f"SELECT COUNT(*) FROM files WHERE {where} AND (topic IS NULL OR topic='')")[0][0]
        if unclassified:
            direct[coll.UNCLASSIFIED["id"]] += unclassified
            total[coll.UNCLASSIFIED["id"]] += unclassified
        nodes = coll.by_id(tax)
        out = []
        for n in tax["nodes"]:
            if total[n["id"]]:
                ids = coll.path_ids(tax, n["id"])
                out.append({"collection_id": n["id"], "parent_id": n["parent_id"], "level": len(ids), "path_ids": ids,
                            "path_names": " > ".join(coll.label(nodes[i]) for i in ids), "name": coll.label(n),
                            "description": coll.about(n), "document_count": direct[n["id"]],
                            "document_count_total": total[n["id"]], "taxonomy_version": tax["version"]})
        return out

    def forest(self, source=None, limit=8):
        """The forest for the screen: nested nodes with roll-up counts, optionally for one source only."""
        where, args = "state='pending'", ()
        if source is not None:
            where, args = "state='pending' AND source=?", (source,)
        tax = self.taxonomy
        _, total = coll.counts(tax, self._pairs(where, args))
        unclassified = self.db.read(f"SELECT COUNT(*) FROM files WHERE {where} AND (topic IS NULL OR topic='')", args)[0][0]
        total[coll.UNCLASSIFIED["id"]] += unclassified
        _, overall = coll.counts(tax, self._pairs())
        kids = coll.children(tax)

        def build(n):
            below = sorted((k for k in kids.get(n["id"], []) if overall[k["id"]]), key=lambda k: -overall[k["id"]])
            return {"id": n["id"], "name": coll.label(n), "description": coll.about(n), "count": total[n["id"]],
                    "new": n["id"] in self.new_nodes, "kids": [build(k) for k in below[:limit]],
                    "more": max(0, len(below) - limit)}

        roots = sorted((n for n in kids.get(None, []) if overall[n["id"]] or (n["id"] == coll.UNCLASSIFIED["id"] and total[n["id"]])),
                       key=lambda n: -overall[n["id"]])
        nodes = [{"id": n["id"], "name": " > ".join(coll.label(coll.by_id(tax)[i]) for i in coll.path_ids(tax, n["id"]))}
                 for n in tax["nodes"] if n["id"] != coll.UNCLASSIFIED["id"]]
        return {"sources": [x["name"] for x in self.sources], "trees": [build(r) for r in roots],
                "total": sum(total[r["id"]] for r in roots), "nodes": nodes,
                "new_count": len(self.new_nodes), "needs_approval": bool(self.new_nodes) and not self.structure_ok}

    # ---- upload ---------------------------------------------------------
    def upload_waiting(self):
        return self.db.read("SELECT COUNT(*),COALESCE(SUM(size),0) FROM files WHERE state='pending' AND uploaded IS NULL")[0]

    def start_upload(self, cfg, gcs):
        if self.phase in BUSY:
            raise ValueError(t("The run is still active."))
        if self.states["review"] > 0:
            raise ValueError(t("There are still files in the review queue. Uploading starts only when every file has a decision."))
        place = targets.Place(cfg)
        if place.kind == "local":
            inside = [x["path"] for x in self.sources if _contains(x["path"], place.bucket) or _contains(place.bucket, x["path"])]
            if inside:
                raise ValueError(t("The target folder and the scanned folder {path} are inside each other. Choose a separate folder.", path=inside[0]))
        self.build_collections()            # no AI here: only fills what is still missing
        if self.new_nodes and not self.structure_ok:
            raise ValueError(t("New branches were added to the topic forest. Approve the structure before uploading."))
        waiting, size = self.upload_waiting()
        if not waiting and not self.up["ran"]:
            raise ValueError(t("There are no files to upload."))
        self._stop.clear()
        self.error = None
        self.finished = None
        self.phase = "upload"
        done_bytes = self.db.one("SELECT COALESCE(SUM(size),0) FROM files WHERE uploaded=1")
        self.up.update(total=self.up["done"] + waiting, ran=True, failed=0, bytes_done=done_bytes, bytes_total=done_bytes + size)
        self._thread = threading.Thread(target=self._upload_work, args=(cfg, gcs), daemon=True)
        self._thread.start()

    def _upload_work(self, cfg, gcs):
        place = targets.Place(cfg)
        bucket, prefix = place.bucket, place.prefix
        workers = max(1, self.limits["upload_workers"])
        throttle = Throttle(workers)
        done, failed = [], []
        good = 0

        def send(row):
            fid, path, size, source = row
            src = self.sources[source]
            name = export.object_name(prefix, src["id"], export.relative(path, src["path"]))
            try:
                retry(lambda: gcs.upload_file(bucket, name, long_path(path), size or 0), throttle, self._stop)
                return row, place.uri(name), None
            except Exception as ex:      # one bad file does not stop the rest; it stays listed with its error
                return row, None, ex

        def flush():
            self.db.write_all([("UPDATE files SET uploaded=1,gcs_uri=?,upload_error=NULL WHERE id=?", done),
                               ("UPDATE files SET upload_error=? WHERE id=?", failed)])
            done.clear()
            failed.clear()

        try:
            self.db.snapshot("SELECT id,NULL FROM files WHERE state='pending' AND uploaded IS NULL")
            for (fid, path, size, _), uri, ex in pmap(send, self.db.rows("path,size,source"), workers, self._stop):
                self.current = path
                if uri:
                    good += 1
                    self.up["done"] += 1
                    self.up["bytes_done"] += size or 0
                    done.append((uri, fid))
                elif not self._stop.is_set():
                    self.up["failed"] += 1
                    failed.append((storable(str(ex))[:300], fid))
                    if not good and self.up["failed"] >= 20:
                        raise RuntimeError(t("The first 20 files failed, probably because of a permission or a wrong bucket. {error}", error=ex))
                if len(done) + len(failed) >= 200:
                    flush()
            flush()
            if not self._stop.is_set():
                self._write_manifest(place, gcs, throttle)
            self._save()
            self.phase = "stopped" if self._stop.is_set() else "done"
        except Exception as ex:
            self.error = t("The upload stopped: {error}", error=ex)
            self.phase = "done"
            try:
                flush()
            except Exception:
                pass            # the uploaded files are sent again next time, to the same names
        finally:
            self.finished = time.time()

    def _write_manifest(self, place, gcs, throttle):
        """documents-00001.jsonl, documents-00002.jsonl, ... built on disk, one file at a time."""
        now = time.time()
        bucket, prefix = place.bucket, place.prefix
        folder = f"{prefix}manifest/run_id={self.run_id}/"
        names = {k for k, _, _ in export.COLLECTION_COLUMNS}
        cols = [{k: v for k, v in c.items() if k in names} for c in self.collections("uploaded=1")]
        total, needs_ocr, per_source = 0, 0, Counter()
        self.db.snapshot("SELECT id,NULL FROM files WHERE uploaded=1")
        rows = self.db.rows(UP_COLS)
        for shard in itertools.count(1):
            part = list(itertools.islice(rows, 1))
            if not part:
                break
            fd, tmp = tempfile.mkstemp(suffix=".jsonl")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as out:
                    for r in itertools.chain(part, itertools.islice(rows, SHARD - 1)):
                        doc = export.document_row(dict(zip(UP_KEYS, r)), self.sources[r[-1]], self.run_id, place, now)
                        out.write(export.jsonl([doc]))
                        total += 1
                        needs_ocr += doc["needs_ocr"]
                        per_source[r[-1]] += 1
                size = os.path.getsize(tmp)
                retry(lambda: gcs.upload_file(bucket, f"{folder}documents-{shard:05d}.jsonl", tmp, size), throttle, self._stop)
            finally:
                os.unlink(tmp)
        retry(lambda: gcs.put_text(bucket, folder + "collections.jsonl", export.jsonl(cols)), throttle, self._stop)
        if hasattr(gcs, "finish"):
            gcs.finish(bucket, folder)
        self.delivery = {"target": place.kind, "bucket": place.uri(prefix), "manifest": place.uri(folder),
                         "raw": place.uri(prefix + "raw/"), "documents": total, "needs_ocr": needs_ocr, "collections": cols,
                         "sources": [{"id": x["id"], "name": x["name"], "count": per_source[i]} for i, x in enumerate(self.sources)]}

    # ---- review queue -----------------------------------------------
    def _settle_where(self, choose, why, extra="", args=()):
        """Go over the review queue and settle every file for which choose(path) gives an action."""
        settled = 0
        self.db.snapshot(f"SELECT id,NULL FROM files WHERE state='review' {extra}", args)
        for page in self.db.pages("path,name,reason"):
            out, keep = [], []
            for fid, path, name, reason in page:
                action = choose(path)
                if not action:
                    continue
                settled += 1
                self.states["review"] -= 1
                self.reasons[("review", reason)] -= 1
                if action == "exclude":
                    self._decide(name, "excluded", why, "user")
                    out.append((why, fid))
                else:
                    self.states["pending"] += 1
                    self.layers["user"] += 1
                    keep.append((fid,))
            self.db.write_all([("UPDATE files SET state='excluded',reason=?,layer='user' WHERE id=?", out),
                               ("UPDATE files SET state='pending',reason=NULL,approved=1,layer='user' WHERE id=?", keep)])
        return settled

    def decide(self, action: str, ids=None, reason=None, folder=None, save_rule=False):
        """User decision on review files: by ids, by a whole reason group, or by folder."""
        if action not in ("approve", "exclude"):
            raise ValueError("bad action")
        with self._decide_lock:
            if self.phase in BUSY:
                raise ValueError(t("The run is still active."))
            if ids is not None:
                n = self._settle_where(lambda _: action, "user_excluded", "AND id IN (SELECT value FROM json_each(?))",
                                       (json.dumps([int(i) for i in ids]),))
            elif folder:
                n = self._settle_where(lambda path: userrules.match({folder: action}, path), "user_excluded")
            elif reason:
                n = self._settle_where(lambda _: action, "user_excluded", "AND reason=?", (reason,))
            else:
                raise ValueError("nothing selected")
        if folder and save_rule and self.rules_path:
            self.folder_rules[folder] = action
            userrules.save(self.rules_path, self.folder_rules)
        return n

    # ---- reporting --------------------------------------------------
    def status(self):
        s = self.states
        return {
            "root": self.root, "types": self.types, "level": self.level,
            "phase": self.phase, "error": self.error, "current": self.current,
            "elapsed": round((self.finished or time.time()) - self.started, 1),
            "scanned": self.scanned,
            "pending": s["pending"], "excluded": s["excluded"],
            "review": s["review"], "failed": s["failed"],
            "skipped_dirs": self.skipped_dirs,
            "hash_total": self.hash_total, "hash_done": self.hash_done,
            "extract_total": self.extract_total, "extract_done": self.extract_done,
            "decided_rules": self.layers["rules"] + self.layers["scan"],
            "decided_content": self.layers["content"],
            "decided_user": self.layers["user"],
            "decided_ai": self.layers["ai"], "ai": dict(self.ai), "ai_error": self.ai_error,
            "upload": dict(self.up), "delivered": self.delivery is not None, "run_id": self.run_id,
            "reasons": [{"state": st, "reason": r, "count": c}
                        for (st, r), c in self.reasons.most_common() if c > 0],
            "recent": list(self.recent),
        }
