"""Parallel work, limits, and surviving bad files, stops and restarts."""
import json
import os
import threading
import time

from app import providers, scanner
from app.parallel import ProcessWorkers, pmap
from app.scanner import Run


def test_pmap_pulls_lazily_and_stops():
    pulled, stop = [], threading.Event()

    def source():
        for i in range(10_000):
            pulled.append(i)
            yield i

    got = []
    for r in pmap(lambda x: x * 2, source(), 4, stop):
        got.append(r)
        if len(got) == 20:
            stop.set()
    assert len(pulled) <= 40 and len(got) <= len(pulled)
    assert sorted(pmap(lambda x: x, range(500), 8)) == list(range(500))


def _reader(kind):
    if kind == "crash":
        os._exit(3)
    if kind == "hang":
        time.sleep(600)
    return kind.upper()


def test_a_file_that_crashes_or_hangs_its_reader():
    w = ProcessWorkers(_reader, timeout=30)
    try:
        assert w.call("ok", on_timeout="slow", on_crash="dead") == "OK"
        assert w.call("crash", on_timeout="slow", on_crash="dead") == "dead"
        assert w.call("ok", on_timeout="slow", on_crash="dead") == "OK"      # a fresh reader took over
        w.timeout = 1
        assert w.call("hang", on_timeout="slow", on_crash="dead") == "slow"
        w.timeout = 30
        assert w.call("ok", on_timeout="slow", on_crash="dead") == "OK"
        stop = threading.Event()
        threading.Timer(0.5, stop.set).start()
        assert w.call("hang", on_timeout="slow", on_crash="dead", stop=stop) is None
    finally:
        w.close()


def test_large_duplicates_need_a_full_match(tmp_path):
    root = tmp_path / "d"
    root.mkdir()
    base = bytearray(os.urandom(400_000))
    (root / "a.txt").write_bytes(base)
    (root / "b.txt").write_bytes(base)
    base[200_000] ^= 1                                   # same size, same ends, different middle
    (root / "c.txt").write_bytes(base)
    run = Run(str(root), ["text"], "balanced", str(tmp_path / "r.sqlite"))
    run._scan()
    run._dedup()
    assert run.states["pending"] == 2 and run.reasons[("excluded", "duplicate")] == 1
    kept = {r[0] for r in run.db.read("SELECT name FROM files WHERE state='pending'")}
    assert "c.txt" in kept
    keep, dup = run.db.read("SELECT f.id,d.dup_of FROM files d JOIN files f ON f.id=d.dup_of WHERE d.reason='duplicate'")[0]
    assert keep == dup


def _tree(root, n, per=100):
    for i in range(n):
        d = root / f"area{i // per}"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"file {i}.txt").write_text(f"document number {i} with enough words to be considered a real document", encoding="utf-8")


def fake(model, body):
    cards = json.loads(body["contents"][0]["parts"][0]["text"])
    if not isinstance(cards, list):
        out = {"collections": [], "mapping": [], "children": []}
    else:
        out = [{"id": c["id"], "decision": "unsure" if c["id"] % 10 == 0 and model == "f" else "keep", "confidence": 0.95,
                "topic": "t", "subtopic": "s"} for c in cards]
    return {"candidates": [{"content": {"parts": [{"text": json.dumps(out)}]}}]}


class Gcs:
    def __init__(self, fail=None):
        self.objects, self.lock, self.fail = {}, threading.Lock(), fail

    def upload_file(self, bucket, name, path, size):
        if self.fail:
            self.fail(name)
        with open(path, "rb") as f, self.lock:
            self.objects[name] = f.read()

    put_text = lambda self, bucket, name, text: self.objects.__setitem__(name, text)


CFG = {"model_fast": "f", "model_strong": "s", "ai_workers": 6, "bucket": "gs://b/x"}


def test_stop_close_and_continue(tmp_path, monkeypatch):
    monkeypatch.setattr(scanner, "SHARD", 400)
    root = tmp_path / "share"
    _tree(root, 1000)
    db, tax = str(tmp_path / "r.sqlite"), str(tmp_path / "t.json")
    run = Run(str(root), ["text"], "balanced", db, "", None, tax)
    run.start(); run._thread.join(60)
    assert run.status()["pending"] == 1000

    def slow(model, body):
        time.sleep(0.02)
        if run.ai["done"] > 200:
            run.stop()
        return fake(model, body)

    run.start_ai(CFG, providers.gemini_function(slow, CFG)); run._thread.join(60)
    assert run.phase == "stopped" and 200 < run.ai["done"] < 1000
    done = run.ai["done"]
    run.db.close()

    # the app was closed here
    info = Run.saved(db)
    assert info["scanned"] == 1000 and info["pending"] == 1000
    again = Run.resume(db, "", tax)
    s = again.status()
    assert s["phase"] == "done" and s["scanned"] == 1000 and s["ai"]["done"] == done
    seen = []

    def counted(model, body):
        cards = json.loads(body["contents"][0]["parts"][0]["text"])
        if isinstance(cards, list) and model == "f":
            seen.extend(c["id"] for c in cards)
        return fake(model, body)

    again.start_ai(CFG, providers.gemini_function(counted, CFG)); again._thread.join(60)
    assert again.ai["done"] == 1000 and again.ai_error is None
    assert len(seen) == len(set(seen)) and len(seen) <= 1000 - done      # nothing already decided was asked again
    again.approve_structure()

    # one file always fails, and the service is busy now and then
    hits = {}

    def trouble(name):
        hits[name] = hits.get(name, 0) + 1
        if name.endswith("file 7.txt"):
            raise PermissionError("locked")
        if name.endswith("5.txt") and hits[name] == 1:
            ex = RuntimeError("503")
            ex.busy, ex.wait = True, 0
            raise ex

    gcs = Gcs(trouble)
    again.start_upload(CFG, gcs); again._thread.join(60)
    s = again.status()
    assert s["error"] is None and s["upload"]["done"] == 999 and s["upload"]["failed"] == 1
    shards = sorted(n for n in gcs.objects if "/documents-" in n)
    assert len(shards) == 3 and sum(gcs.objects[n].count(b"\n") for n in shards) == 999
    assert again.delivery["documents"] == 999
    # the failed file alone is retried
    gcs.fail = None
    again.start_upload(CFG, gcs); again._thread.join(60)
    assert again.status()["upload"]["done"] == 1000 and again.up["failed"] == 0


def test_upload_without_permission_stops_early(tmp_path):
    root = tmp_path / "share"
    _tree(root, 300)
    run = Run(str(root), ["text"], "balanced", str(tmp_path / "r.sqlite"))
    run.start(); run._thread.join(60)
    run.build_collections(); run.approve_structure()

    def denied(name):
        raise RuntimeError("403: no access")

    run.start_upload(CFG, Gcs(denied)); run._thread.join(60)
    assert "403" in run.error and run.up["failed"] < 100 and run.phase == "done"


def test_file_names_a_database_cannot_store(tmp_path):
    if os.name == "nt":
        return
    root = tmp_path / "share"
    _tree(root, 5)
    open(os.fsencode(str(root)) + b"/bad\xff name.txt", "w").write("x" * 100)
    run = Run(str(root), ["text"], "balanced", str(tmp_path / "r.sqlite"))
    run.start(); run._thread.join(60)
    s = run.status()
    assert s["phase"] == "done" and s["scanned"] == 6 and s["failed"] == 1
    assert run.db.read("SELECT reason FROM files WHERE state='failed'") == [("bad_name",)]


def test_settings_move_to_the_new_name(tmp_path, monkeypatch):
    from app import server
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    (tmp_path / "drive-ingest-tool" / "runs").mkdir(parents=True)
    (tmp_path / "drive-ingest-tool" / "config.json").write_text("{}")
    assert server.data_dir() == str(tmp_path / "siftgrove" / "runs")
    assert (tmp_path / "siftgrove" / "config.json").exists() and not (tmp_path / "drive-ingest-tool").exists()
    server.data_dir()
