"""One run: metadata scan -> local rules -> exact-duplicate detection."""
import hashlib
import os
import threading
import time
from collections import Counter, deque

from . import ai, collections as coll, export, extract, rules, userrules, versions
from .db import RunDB

INSERT = ("INSERT INTO files(path,name,ext,size,mtime,state,reason,layer,source) "
          "VALUES(?,?,?,?,?,?,?,?,?)")
BUSY = ("scanning", "dedup", "content", "ai", "upload")
UP_KEYS = ("id", "path", "name", "ext", "size", "mtime", "sha256", "no_text", "approved", "ai_decision",
           "doc_type", "topic", "subtopic", "collection_id", "source")
UP_COLS = ("id,path,name,ext,size,mtime,sha256,snippet IS NULL,approved,ai_decision,doc_type,topic,subtopic,"
           "collection_id,source")


def long_path(p: str) -> str:
    """Windows: lift the 260-character limit."""
    if os.name != "nt" or p.startswith("\\\\?\\"):
        return p
    p = os.path.abspath(p)
    if p.startswith("\\\\"):
        return "\\\\?\\UNC\\" + p[2:]
    return "\\\\?\\" + p


class Run:
    def __init__(self, root, types: list, level: str, db_path: str, rules_path: str = "", sources=None, taxonomy_path=""):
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
        stack = [(r, i) for i, r in enumerate(self.roots)]
        rows, skipped = [], []

        def flush():
            if rows:
                self.db.write(INSERT, rows)
                rows.clear()
            if skipped:
                self.db.write("INSERT INTO skipped_dirs VALUES(?,?)", skipped)
                skipped.clear()

        while stack and not self._stop.is_set():
            d, src = stack.pop()
            self.current = d
            try:
                it = os.scandir(long_path(d))
            except OSError:
                skipped.append((d, "no_access"))
                self.skipped_dirs += 1
                continue
            with it:
                for e in it:
                    path = os.path.join(d, e.name)
                    try:
                        st = e.stat(follow_symlinks=False)
                        attrs = getattr(st, "st_file_attributes", 0)
                        is_link = e.is_symlink() or (hasattr(e, "is_junction") and e.is_junction())
                        if e.is_dir(follow_symlinks=False):
                            why = "link" if is_link else rules.skip_dir(e.name, attrs)
                            if why:
                                skipped.append((path, why))
                                self.skipped_dirs += 1
                            else:
                                stack.append((path, src))
                            continue
                        if is_link:
                            decision, layer = ("excluded", "link"), "rules"
                        else:
                            decision, layer = rules.classify(e.name, st.st_size, attrs, self.exts), "rules"
                        ext = os.path.splitext(e.name)[1].lower()
                        if decision is None:
                            decision = rules.check_header(long_path(path), ext)
                        state, reason = decision or ("pending", None)
                        if state == "failed":
                            layer = "scan"
                        rows.append((path, e.name, ext, st.st_size, st.st_mtime, state, reason,
                                     layer if state != "pending" else None, src))
                    except OSError:
                        state, reason, layer = "failed", "unreadable", "scan"
                        rows.append((path, e.name, "", None, None, state, reason, layer, src))
                    self.scanned += 1
                    self._decide(e.name, state, reason, layer)
                    if len(rows) >= 2000:
                        flush()
        flush()

    def _dedup(self):
        cand = self.db.read(
            "SELECT id,path,name,size,mtime FROM files WHERE state='pending' AND size IN "
            "(SELECT size FROM files WHERE state='pending' GROUP BY size HAVING COUNT(*)>1) "
            "ORDER BY size")
        self.hash_total = len(cand)
        groups, hashes, failed = {}, [], []
        for fid, path, name, size, mtime in cand:
            if self._stop.is_set():
                break
            self.current = path
            try:
                h = hashlib.sha256()
                with open(long_path(path), "rb") as f:
                    for chunk in iter(lambda: f.read(1 << 20), b""):
                        h.update(chunk)
                digest = h.hexdigest()
                hashes.append((digest, fid))
                groups.setdefault((size, digest), []).append((mtime or 0, fid, name))
            except OSError:
                failed.append((fid, name))
            self.hash_done += 1
        self.db.write("UPDATE files SET sha256=? WHERE id=?", hashes)
        dups = []
        for members in groups.values():
            if len(members) < 2:
                continue
            members.sort(reverse=True)  # keep the most recently modified copy
            keep = members[0][1]
            for _, fid, name in members[1:]:
                dups.append((keep, fid))
                self.states["pending"] -= 1
                self._decide(name, "excluded", "duplicate", "rules")
        self.db.write("UPDATE files SET state='excluded',reason='duplicate',layer='rules',dup_of=? WHERE id=?", dups)
        for fid, name in failed:
            self.states["pending"] -= 1
            self._decide(name, "failed", "unreadable", "scan")
        self.db.write("UPDATE files SET state='failed',reason='unreadable',layer='scan' WHERE id=?",
                      [(fid,) for fid, _ in failed])

    def _move(self, updates, fid, name, state, reason, layer="content"):
        """A pending file gets a decision."""
        self.states["pending"] -= 1
        self._decide(name, state, reason, layer)
        updates.append((state, reason, layer, fid))

    def _versions(self):
        rows = self.db.read("SELECT id,path,name,ext,mtime FROM files WHERE state='pending'")
        clusters = {}
        for fid, path, name, ext, mtime in rows:
            key = (os.path.dirname(path).casefold(), ext, versions.base_key(name))
            clusters.setdefault(key, []).append((mtime, fid, name))
        updates, settled = [], set()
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
            for fid, path, name, ext, mtime in rows:
                if fid not in settled and versions.is_draft(name):
                    if self.level == "strict":
                        self._move(updates, fid, name, "excluded", "draft")
                    else:
                        self._move(updates, fid, name, "review", "draft_suspect")
        self.db.write("UPDATE files SET state=?,reason=?,layer=? WHERE id=?", updates)

    def _extract(self):
        rows = self.db.read("SELECT id,path,name,ext FROM files WHERE state='pending'")
        self.extract_total = len(rows)
        updates, snippets = [], []
        for fid, path, name, ext in rows:
            if self._stop.is_set():
                break
            self.current = path
            text, problem = extract.extract(long_path(path), ext)
            if problem in ("no_access",):
                self._move(updates, fid, name, "failed", problem, "scan")
            elif problem:
                self._move(updates, fid, name, "review", problem)
            elif text:
                snippets.append((text, fid))
            self.extract_done += 1
            if len(updates) + len(snippets) >= 200:
                self.db.write("UPDATE files SET state=?,reason=?,layer=? WHERE id=?", updates)
                self.db.write("UPDATE files SET snippet=? WHERE id=?", snippets)
                updates.clear()
                snippets.clear()
        self.db.write("UPDATE files SET state=?,reason=?,layer=? WHERE id=?", updates)
        self.db.write("UPDATE files SET snippet=? WHERE id=?", snippets)

    def _apply_folder_rules(self):
        if not self.folder_rules:
            return
        for fid, path, name, reason in self.db.read("SELECT id,path,name,reason FROM files WHERE state='review'"):
            action = userrules.match(self.folder_rules, path)
            if action:
                self._settle(fid, name, reason, action, "user_rule")

    # ---- AI layer ---------------------------------------------------
    def ai_candidates(self):
        # undecided files, plus review items the AI can actually judge (it cannot read scans or locked files)
        rows = self.db.read("SELECT id,path,name,ext,size,mtime,snippet,approved,state,reason FROM files "
                            "WHERE ai_decision IS NULL AND (state='pending' OR "
                            "(state='review' AND reason IN ('draft_suspect','version_unclear')))")
        keys = ("id", "path", "name", "ext", "size", "mtime", "snippet", "approved", "state", "reason")
        out = []
        for r in rows:
            f = dict(zip(keys, r))
            f["modified"] = time.strftime("%Y-%m", time.localtime(f["mtime"])) if f["mtime"] else ""
            out.append(f)
        return out

    def start_ai(self, cfg, generate, cache=None):
        if self.phase in BUSY:
            raise ValueError("הריצה עדיין פעילה")
        files = self.ai_candidates()
        if not files:
            raise ValueError("אין קבצים שמחכים לסיווג")
        self._stop.clear()
        self.error = None
        self.ai_error = None
        self.finished = None
        self.phase = "ai"
        self.ai.update(total=self.ai["done"] + len(files), ran=True)
        self._thread = threading.Thread(target=self._ai_work, args=(files, cfg, generate, cache), daemon=True)
        self._thread.start()

    def _ai_work(self, files, cfg, generate, cache):
        meta, moves = [], []

        def flush():
            self.db.write("UPDATE files SET ai_decision=?,ai_conf=?,ai_reason=?,doc_type=?,topic=?,subtopic=? WHERE id=?", meta)
            self.db.write("UPDATE files SET state=?,reason=?,layer=? WHERE id=?", moves)
            meta.clear()
            moves.clear()

        try:
            for f, final, ans in ai.classify(files, generate, cfg, self.level, self.ai, self._stop, cache):
                ans = ans or {}
                if f["approved"]:
                    final = "keep"          # you already approved it; the AI only describes it
                meta.append((final, ans.get("confidence"), ans.get("reason"), ans.get("doc_type"), ans.get("topic"),
                             ans.get("subtopic"), f["id"]))
                self.current = f["path"]
                self.ai[final] += 1
                if f["state"] == "review":      # the AI settles it, or it stays in your queue as it was
                    if final != "ask":
                        self.states["review"] -= 1
                        self.reasons[("review", f["reason"])] -= 1
                        if final == "drop":
                            self._decide(f["name"], "excluded", "ai_irrelevant", "ai")
                            moves.append(("excluded", "ai_irrelevant", "ai", f["id"]))
                        else:
                            self.states["pending"] += 1
                            self.layers["ai"] += 1
                            moves.append(("pending", None, "ai", f["id"]))
                elif final == "drop":
                    self._move(moves, f["id"], f["name"], "excluded", "ai_irrelevant", "ai")
                elif final == "ask":
                    self._move(moves, f["id"], f["name"], "review", "ai_unsure", "ai")
                if len(meta) >= 100:
                    flush()
            flush()
            self._apply_folder_rules()
            if not self._stop.is_set():
                self.split = {"ratio": cfg.get("split_ratio", 0.02), "min_docs": cfg.get("split_min", 200),
                              "max_depth": cfg.get("max_depth", 4)}
                self.build_collections(ai.collection_proposer(generate, cfg["model_strong"], self.ai),
                                       ai.split_proposer(generate, cfg["model_strong"], self.ai))
            self.phase = "stopped" if self._stop.is_set() else "done"
        except Exception as ex:   # the local sorting is intact; only the AI step stopped
            flush()
            self.ai_error = str(ex)
            self.phase = "done"
        finally:
            self.finished = time.time()

    # ---- the topic forest ---------------------------------------------
    def _pairs(self, where="state='pending'", args=()):
        rows = self.db.read(f"SELECT topic, subtopic, COUNT(*) FROM files WHERE {where} AND topic IS NOT NULL "
                            "AND topic != '' GROUP BY topic, subtopic", args)
        return {(t, sub or ""): n for t, sub, n in rows}

    def _apply_taxonomy(self):
        """Write each kept file's node id from the current taxonomy."""
        pairs = self._pairs()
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
            raise ValueError("הריצה עדיין פעילה")
        if op == "rename":
            coll.rename(self.taxonomy, node_id, name)
        elif op == "move":
            coll.move(self.taxonomy, node_id, target or None)
        elif op == "merge":
            coll.merge(self.taxonomy, node_id, target)
            self.new_nodes.discard(node_id)
        else:
            raise ValueError("פעולה לא מוכרת")
        self.taxonomy["version"] += 1
        if self.taxonomy_path:
            coll.save(self.taxonomy_path, self.taxonomy)
        self._apply_taxonomy()

    def approve_structure(self):
        self.structure_ok = True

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
                            "path_names": " > ".join(nodes[i]["name"] for i in ids), "name": n["name"],
                            "description": n.get("description", ""), "document_count": direct[n["id"]],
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
            return {"id": n["id"], "name": n["name"], "description": n.get("description", ""), "count": total[n["id"]],
                    "new": n["id"] in self.new_nodes, "kids": [build(k) for k in below[:limit]],
                    "more": max(0, len(below) - limit)}

        roots = sorted((n for n in kids.get(None, []) if overall[n["id"]] or (n["id"] == coll.UNCLASSIFIED["id"] and total[n["id"]])),
                       key=lambda n: -overall[n["id"]])
        nodes = [{"id": n["id"], "name": " > ".join(coll.by_id(tax)[i]["name"] for i in coll.path_ids(tax, n["id"]))}
                 for n in tax["nodes"] if n["id"] != coll.UNCLASSIFIED["id"]]
        return {"sources": [x["name"] for x in self.sources], "trees": [build(r) for r in roots],
                "total": sum(total[r["id"]] for r in roots), "nodes": nodes,
                "new_count": len(self.new_nodes), "needs_approval": bool(self.new_nodes) and not self.structure_ok}

    # ---- upload ---------------------------------------------------------
    def upload_candidates(self):
        rows = self.db.read(f"SELECT {UP_COLS} FROM files WHERE state='pending' AND uploaded IS NULL")
        return [dict(zip(UP_KEYS, r)) for r in rows]

    def start_upload(self, cfg, gcs):
        if self.phase in BUSY:
            raise ValueError("הריצה עדיין פעילה")
        if self.states["review"] > 0:
            raise ValueError("יש עדיין קבצים בתור האישור. מעלים רק אחרי שכל קובץ קיבל החלטה.")
        if not cfg.get("bucket"):
            raise ValueError("לא הוגדר bucket יעד. להגדיר במסך \"חיבור ויעד\".")
        self.build_collections()            # no AI here: only fills what is still missing
        if self.new_nodes and not self.structure_ok:
            raise ValueError("נוספו ענפים חדשים ליער הנושאים. צריך לאשר את המבנה לפני ההעלאה.")
        files = self.upload_candidates()
        if not files and not self.up["ran"]:
            raise ValueError("אין קבצים להעלות")
        self._stop.clear()
        self.error = None
        self.finished = None
        self.phase = "upload"
        self.up.update(total=self.up["done"] + len(files), ran=True,
                       bytes_total=self.up["bytes_done"] + sum(f["size"] or 0 for f in files))
        self._thread = threading.Thread(target=self._upload_work, args=(files, cfg, gcs), daemon=True)
        self._thread.start()

    def _upload_work(self, files, cfg, gcs):
        bucket, prefix = export.split_bucket(cfg["bucket"])
        done = []
        try:
            for f in files:
                if self._stop.is_set():
                    break
                source = self.sources[f["source"]]
                rel = export.relative(f["path"], source["path"])
                name = export.object_name(prefix, source["id"], rel)
                self.current = f["path"]
                try:
                    gcs.upload_file(bucket, name, long_path(f["path"]), f["size"] or 0)
                    done.append((f"gs://{bucket}/{name}", f["id"]))
                    self.up["done"] += 1
                except Exception as ex:      # one bad file does not stop the rest; it stays listed with its error
                    self.up["failed"] += 1
                    self.db.write("UPDATE files SET upload_error=? WHERE id=?", [(str(ex)[:300], f["id"])])
                self.up["bytes_done"] += f["size"] or 0
                if len(done) >= 100:
                    self.db.write("UPDATE files SET uploaded=1,gcs_uri=?,upload_error=NULL WHERE id=?", done)
                    done.clear()
            self.db.write("UPDATE files SET uploaded=1,gcs_uri=?,upload_error=NULL WHERE id=?", done)
            if not self._stop.is_set():
                self._write_manifest(cfg, gcs, bucket, prefix)
            self.phase = "stopped" if self._stop.is_set() else "done"
        except Exception as ex:
            self.error = f"ההעלאה נעצרה: {ex}"
            self.phase = "done"
        finally:
            self.finished = time.time()

    def _write_manifest(self, cfg, gcs, bucket, prefix):
        rows = self.db.read(f"SELECT {UP_COLS} FROM files WHERE uploaded=1")
        now = time.time()
        docs = [export.document_row(dict(zip(UP_KEYS, r)), self.sources[r[-1]], self.run_id, cfg["bucket"], now) for r in rows]
        names = {k for k, _, _ in export.COLLECTION_COLUMNS}
        cols = [{k: v for k, v in c.items() if k in names} for c in self.collections("uploaded=1")]
        folder = f"{prefix}manifest/run_id={self.run_id}/"
        gcs.put_text(bucket, folder + "documents.jsonl", export.jsonl(docs))
        gcs.put_text(bucket, folder + "collections.jsonl", export.jsonl(cols))
        self.delivery = {"bucket": f"gs://{bucket}/{prefix}", "manifest": f"gs://{bucket}/{folder}",
                         "raw": f"gs://{bucket}/{prefix}raw/", "documents": len(docs),
                         "needs_ocr": sum(1 for d in docs if d["needs_ocr"]), "collections": cols,
                         "sources": [{"id": s["id"], "name": s["name"],
                                      "count": sum(1 for d in docs if d["source_id"] == s["id"])} for s in self.sources]}

    # ---- review queue -----------------------------------------------
    def _settle(self, fid, name, reason, action, why):
        self.states["review"] -= 1
        self.reasons[("review", reason)] -= 1
        if action == "exclude":
            self._decide(name, "excluded", why, "user")
            self.db.write("UPDATE files SET state='excluded',reason=?,layer='user' WHERE id=?", [(why, fid)])
        else:
            self.states["pending"] += 1
            self.layers["user"] += 1
            self.db.write("UPDATE files SET state='pending',approved=1,layer='user' WHERE id=?", [(fid,)])

    def decide(self, action: str, ids=None, reason=None, folder=None, save_rule=False):
        """User decision on review files: by ids, by a whole reason group, or by folder."""
        if action not in ("approve", "exclude"):
            raise ValueError("bad action")
        if self.phase in BUSY:
            raise ValueError("הריצה עדיין פעילה")
        rows = self.db.read("SELECT id,path,name,reason FROM files WHERE state='review'")
        if ids is not None:
            wanted = set(ids)
            rows = [r for r in rows if r[0] in wanted]
        elif folder:
            rows = [r for r in rows if userrules.match({folder: action}, r[1])]
        elif reason:
            rows = [r for r in rows if r[3] == reason]
        else:
            raise ValueError("nothing selected")
        for fid, path, name, why in rows:
            self._settle(fid, name, why, action, "user_excluded")
        if folder and save_rule and self.rules_path:
            self.folder_rules[folder] = action
            userrules.save(self.rules_path, self.folder_rules)
        return len(rows)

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
