import os
import time
import unicodedata

from app import rules
from app.scanner import Run

EXTS = {".pdf", ".docx", ".txt"}


def test_classify():
    assert rules.classify("~$report.docx", 10, 0, EXTS) == ("excluded", "temp_or_system")
    assert rules.classify("Thumbs.db", 10, 0, EXTS) == ("excluded", "temp_or_system")
    assert rules.classify("movie.mp4", 10, 0, EXTS) == ("excluded", "type_not_selected")
    assert rules.classify("noext", 10, 0, EXTS) == ("excluded", "type_not_selected")
    assert rules.classify("empty.pdf", 0, 0, EXTS) == ("excluded", "empty")
    assert rules.classify("cloud.pdf", 10, rules.ATTR_RECALL_ON_DATA_ACCESS, EXTS) == ("review", "cloud_only")
    assert rules.classify("נוהל רכש.PDF", 10, 0, EXTS) is None


def test_skip_dir():
    assert rules.skip_dir("$Recycle.Bin") == "system_dir"
    assert rules.skip_dir("node_modules") == "system_dir"
    assert rules.skip_dir("נהלים") is None


def test_shared_drive_metadata():
    for name in ("#recycle", "#RECYCLE", "@eaDir", "__MACOSX"):
        assert rules.skip_dir(name) == "system_dir"
    for name in ("recycle", "#recycled", "@eaDirectory", "__MACOSX notes"):
        assert rules.skip_dir(name) is None

    assert rules.classify("._report.pdf", 10, 0, EXTS) == ("excluded", "temp_or_system")
    for name in ("_report.pdf", ".report.pdf", "notes._report.pdf"):
        assert rules.classify(name, 10, 0, EXTS) is None


def test_run(tmp_path):
    root = tmp_path / "drive"
    (root / "a" / "node_modules").mkdir(parents=True)
    (root / "a" / "node_modules" / "x.txt").write_text("x")
    (root / "a" / "good.txt").write_text("the same long enough text in two files " * 2)
    (root / "a" / "copy.txt").write_text("the same long enough text in two files " * 2)
    (root / "a" / "fake.pdf").write_bytes(b"<html>not a pdf</html>")
    (root / "a" / "~$tmp.docx").write_bytes(b"zz")
    (root / "a" / "empty.txt").write_bytes(b"")
    (root / "a" / "notes.txt").write_text("שלום, זה מסמך הערות ארוך מספיק כדי להיחשב", encoding="utf-8")
    (root / "a" / "video.mp4").write_bytes(b"1234")
    run = Run(str(root), ["pdf", "word", "text"], "balanced", str(tmp_path / "run.sqlite"))
    run.start()
    for _ in range(100):
        if run.phase in ("done", "error"):
            break
        time.sleep(0.05)
    s = run.status()
    assert s["phase"] == "done", s
    assert s["scanned"] == 7
    assert s["skipped_dirs"] == 1
    assert s["pending"] == 2          # one of the two identical files + notes.txt
    assert s["review"] == 1           # fake.pdf
    assert s["excluded"] == 4         # duplicate, temp, empty, mp4
    assert s["scanned"] == s["pending"] + s["excluded"] + s["review"] + s["failed"]
    rows = dict(run.db.read("SELECT name,reason FROM files WHERE state!='pending'"))
    assert rows["fake.pdf"] == "header_mismatch"
    assert "duplicate" in rows.values()


def test_versions():
    from app import versions as v
    assert v.base_key("תכנית עבודה v3.docx") == v.base_key("תכנית עבודה סופי.docx") == "תכנית עבודה"
    assert v.base_key("report (2).pdf") == v.base_key("Copy of report.pdf") == "report"
    assert v.base_key("מפגש 12.pdf") != v.base_key("מפגש 13.pdf")
    assert v.is_draft("סיכום - לא סופי.docx") and not v.is_final("סיכום - לא סופי.docx")
    keep = v.pick_latest([(5, 1, "plan v2.docx"), (9, 2, "plan draft.docx"), (1, 3, "plan final.docx")])
    assert keep[1] == 3


def test_versions_other_languages():
    from app import versions as v
    nfd = unicodedata.normalize
    for name in ["informe borrador.docx", "rapport brouillon.docx", "Bericht_Entwurf.docx",
                 "отчёт черновик.docx", "تقرير - المسودة.docx", "\u200fمسودة التقرير.docx"]:
        assert v.is_draft(name), name
    for name in ["informe definitivo.docx", "rapport définitif.docx", nfd("NFD", "rapport définitif.docx"),
                 nfd("NFD", "Bericht endgültig.docx"), "отчёт окончательный.docx"]:
        assert v.is_final(name), name
    for name in ["plan versión 2.docx", nfd("NFD", "plan versión 2.docx"), "plan Version 3.docx",
                 "plan версия 2.docx", "plan - Copie.docx",
                 "plan - копия.docx", "plan borrador.docx", "plan Entwurf.docx"]:
        assert v.base_key(name) == "plan", name
    keep = v.pick_latest([(9, 1, "план черновик.docx"), (1, 2, "план окончательный.docx")])
    assert keep[1] == 2
    for name in ["отчёт окончательный.docx", "отчёт финальный.docx"]:
        assert v.base_key(nfd("NFD", name)) == v.base_key(nfd("NFD", "отчёт.docx")), name
    keep = v.pick_latest([(9, 1, nfd("NFD", "отчёт.docx")), (1, 2, nfd("NFD", "отчёт окончательный.docx"))])
    assert keep[1] == 2
    # Ordinary names that only look alike must not match.
    for name in ["Entwurfsplanung Halle 3.pdf", "копия паспорта.pdf", "Kopiervorlage.pdf",
                 "conversion 2.xlsx", "Versionen im Vergleich.docx", "the definitive guide.pdf",
                 "финал чемпионата.mp4", "Copia de DNI.pdf"]:
        assert not v.has_marker(name), name
    assert v.base_key("копия паспорта.pdf") != v.base_key("паспорта.pdf")


def test_stage2(tmp_path):
    from docx import Document
    root = tmp_path / "d"
    root.mkdir()
    for name, body in [("plan v1.docx", "first version of the plan, long enough to count"),
                       ("plan v2.docx", "second version of the plan, long enough to count"),
                       ("memo draft.docx", "a memo that is still a draft, long enough")]:
        doc = Document()
        doc.add_paragraph(body)
        doc.save(root / name)
    os.utime(root / "plan v1.docx", (1, 1))
    (root / "heb.txt").write_bytes("מסמך בעברית בקידוד ישן של חלונות, ארוך מספיק".encode("cp1255"))
    (root / "tiny.txt").write_text("hi")
    (root / "bad.pdf").write_bytes(b"%PDF-1.7 garbage")
    rules_path = str(tmp_path / "rules.json")
    run = Run(str(root), ["pdf", "word", "text"], "balanced", str(tmp_path / "r.sqlite"), rules_path)
    run.start()
    run._thread.join(20)
    s = run.status()
    assert s["phase"] == "done", s
    got = dict(run.db.read("SELECT name,reason FROM files WHERE state!='pending'"))
    assert got == {"plan v1.docx": "older_version", "memo draft.docx": "draft_suspect",
                   "tiny.txt": "no_text", "bad.pdf": "corrupt"}, got
    snip = run.db.read("SELECT snippet FROM files WHERE name='heb.txt'")[0][0]
    assert snip.startswith("מסמך בעברית")
    assert s["scanned"] == s["pending"] + s["excluded"] + s["review"] + s["failed"]
    n = run.decide("exclude", folder=str(root), save_rule=True)
    s = run.status()
    assert n == 3 and s["review"] == 0 and s["excluded"] == 4
    assert s["scanned"] == s["pending"] + s["excluded"] + s["review"] + s["failed"]
    run2 = Run(str(root), ["pdf", "word", "text"], "balanced", str(tmp_path / "r2.sqlite"), rules_path)
    run2.start()
    run2._thread.join(20)
    assert run2.status()["review"] == 0      # the saved folder rule answered for us


def test_sources(tmp_path):
    from app import sources
    store = str(tmp_path / "sources.json")
    a = tmp_path / "a"
    (a / "inner").mkdir(parents=True)
    b = tmp_path / "b"
    b.mkdir()
    sources.add(store, "A", str(a))
    try:
        sources.add(store, "again", str(a))
        assert False
    except ValueError:
        pass
    assert [s["name"] for s in sources.load(store)] == ["A"]
    assert sorted(sources.top_level([str(a / "inner"), str(a), str(b), str(a)])) == sorted([str(a), str(b)])
    (a / "x.txt").write_text("a long enough note in the first source folder")
    (b / "y.txt").write_text("another long enough note in the second folder")
    run = Run([str(a), str(b)], ["text"], "balanced", str(tmp_path / "r.sqlite"))
    run.start()
    run._thread.join(20)
    assert run.status()["scanned"] == 2 and run.status()["pending"] == 2


def test_ai_layer(tmp_path):
    import json
    from app import ai, providers
    root = tmp_path / "d"
    root.mkdir()
    texts = {"nohal.txt": "נוהל רכש מעודכן לשנת 2026 כולל סמכויות חתימה ולוחות זמנים",
             "junk.txt": "lorem ipsum test file please ignore this content entirely",
             "hmm.txt": "רשימה חלקית של נושאים לדיון, לא ברור אם זה מסמך רשמי",
             "weird.txt": "תוכן שהמודל הראשון לא בטוח לגביו וגם השני לא יודע"}
    for n, t in texts.items():
        (root / n).write_text(t, encoding="utf-8")
    run = Run(str(root), ["text"], "balanced", str(tmp_path / "r.sqlite"))
    run.start()
    run._thread.join(20)
    assert run.status()["pending"] == 4
    calls = []

    def fake(model, body):
        cards = json.loads(body["contents"][0]["parts"][0]["text"])
        calls.append((model, [c["name"] for c in cards]))
        out = []
        for c in cards:
            if c["name"] == "nohal.txt":
                d, conf = "keep", 0.95
            elif c["name"] == "junk.txt":
                d, conf = "drop", 0.9
            elif c["name"] == "hmm.txt":
                d, conf = ("unsure", 0.4) if model == "fast" else ("keep", 0.85)
            else:
                d, conf = "unsure", 0.3
            out.append({"id": c["id"], "decision": d, "confidence": conf, "reason": "סיבה", "doc_type": "נוהל", "topic": "רכש"})
        return {"candidates": [{"content": {"parts": [{"text": json.dumps(out)}]}}],
                "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 20}}

    cfg = {"model_fast": "fast", "model_strong": "strong", "batch_size": 30}
    cache = ai.Cache(str(tmp_path / "cache.sqlite"))
    assert run.ai_waiting()[0] == 4
    run.start_ai(cfg, providers.gemini_function(fake, cfg), cache)
    run._thread.join(20)
    s = run.status()
    assert s["phase"] == "done", s
    got = dict(run.db.read("SELECT name, state || ':' || COALESCE(reason,'') FROM files"))
    assert got == {"nohal.txt": "pending:", "junk.txt": "excluded:ai_irrelevant",
                   "hmm.txt": "pending:", "weird.txt": "review:ai_unsure"}, got
    assert [m for m, _ in calls] == ["fast", "strong"] and sorted(calls[1][1]) == ["hmm.txt", "weird.txt"]
    assert s["ai"]["tokens_in"] == 200 and s["ai"]["second_opinions"] == 2 and s["decided_ai"] == 2
    assert s["scanned"] == s["pending"] + s["excluded"] + s["review"] + s["failed"]
    assert run.db.read("SELECT topic, doc_type FROM files WHERE name='nohal.txt'") == [("רכש", "נוהל")]
    assert run.ai_waiting()[0] == 0
    # a second run over the same files answers from the cache, with no model calls
    run2 = Run(str(root), ["text"], "balanced", str(tmp_path / "r2.sqlite"))
    run2.start()
    run2._thread.join(20)
    run2.start_ai(cfg, providers.gemini_function(fake, cfg), ai.Cache(str(tmp_path / "cache.sqlite")))
    run2._thread.join(20)
    assert len(calls) == 2 and run2.status()["ai"]["cached"] == 4


def test_ai_settles_drafts_and_survives_errors(tmp_path):
    import json
    from app import ai, providers
    root = tmp_path / "d"
    root.mkdir()
    (root / "memo draft.txt").write_text("a memo that is clearly an early draft with open comments", encoding="utf-8")
    (root / "final plan.txt").write_text("the approved work plan for next year with all sections", encoding="utf-8")
    run = Run(str(root), ["text"], "balanced", str(tmp_path / "r.sqlite"))
    run.start()
    run._thread.join(20)
    assert run.status()["review"] == 1 and run.ai_waiting()[0] == 2

    def broken(model, body):
        raise providers.AiError("404: model not found in me-west1")

    cfg = {"model_fast": "fast", "model_strong": "strong", "batch_size": 30}
    run.start_ai(cfg, providers.gemini_function(broken, cfg))
    run._thread.join(20)
    s = run.status()
    assert s["phase"] == "done" and "404" in s["ai_error"] and s["error"] is None
    assert s["review"] == 1 and s["pending"] == 1          # nothing was lost

    def fake(model, body):
        cards = json.loads(body["contents"][0]["parts"][0]["text"])
        out = [{"id": c["id"], "decision": "drop" if "draft" in c["name"] else "keep", "confidence": 0.95,
                "reason": "x", "doc_type": "מזכר", "topic": "תכנון"} for c in cards]
        return {"candidates": [{"content": {"parts": [{"text": json.dumps(out)}]}}], "usageMetadata": {}}

    run.start_ai(cfg, providers.gemini_function(fake, cfg))
    run._thread.join(20)
    s = run.status()
    assert s["ai_error"] is None and s["review"] == 0 and s["excluded"] == 1 and s["pending"] == 1
    assert s["scanned"] == s["pending"] + s["excluded"] + s["review"] + s["failed"]


def _wait(run):
    run._thread.join(30)


def test_forest_upload_and_sql(tmp_path):
    import json
    from app import collections as coll, export, providers
    root = tmp_path / "share"
    (root / "rechesh").mkdir(parents=True)
    (root / "hasaot").mkdir()
    for i in range(6):
        (root / "rechesh" / f"michraz {i}.txt").write_text(f"מסמכי מכרז פומבי מספר {i} לאספקת ציוד לבתי הספר במחוז", encoding="utf-8")
    for i in range(5):
        (root / "rechesh" / f"heskem {i}.txt").write_text(f"הסכם התקשרות מספר {i} עם ספק שירותים לתקופה של שנה", encoding="utf-8")
    (root / "hasaot" / "maslulim.txt").write_text("טבלת מסלולי הסעות תלמידים לשנת הלימודים הקרובה", encoding="utf-8")
    tax_path = str(tmp_path / "taxonomy.json")
    src = [{"id": "ab12cd34", "name": "כונן רכש", "path": str(root)}]
    run = Run([str(root)], ["text"], "balanced", str(tmp_path / "r.sqlite"), "", src, tax_path)
    run.start(); _wait(run)
    asked = []

    def fake(model, body):
        payload = json.loads(body["contents"][0]["parts"][0]["text"])
        if isinstance(payload, dict) and "topics" in payload:           # roots
            out = {"collections": [{"id": "procurement", "name": "רכש והתקשרויות", "description": "מכרזים והסכמים."},
                                   {"id": "Bad Id!", "name": "x", "description": ""}],
                   "mapping": [{"topic": t, "collection_id": "procurement" if "רכש" in t else "nope"} for t, _ in payload["topics"]]}
        elif isinstance(payload, dict):                                    # split one branch
            asked.append(payload["node"]["name"])
            out = {"children": [{"id": "tenders", "name": "מכרזים", "description": "מכרזים פומביים."},
                                {"id": "contracts", "name": "הסכמים", "description": "הסכמי ספקים."}],
                   "mapping": [{"label": l, "child_id": "tenders" if "מכרז" in l else "contracts"} for l, _ in payload["labels"]]}
        else:
            out = [{"id": c["id"], "decision": "keep", "confidence": 0.95, "reason": "x", "doc_type": "מסמך",
                    "topic": "רכש" if "rechesh" in c["folder"] else "הסעות",
                    "subtopic": "מכרזים פומביים" if "michraz" in c["name"] else "הסכמי ספקים" if "heskem" in c["name"] else "מסלולים"}
                   for c in payload]
        return {"candidates": [{"content": {"parts": [{"text": json.dumps(out)}]}}], "usageMetadata": {}}

    cfg = {"model_fast": "f", "model_strong": "s", "batch_size": 30, "bucket": "gs://my-bucket/ingest",
           "project": "p", "location": "me-west1", "bq_dataset": "ingest", "split_ratio": 0.02, "split_min": 4, "max_depth": 4}
    run.start_ai(cfg, providers.gemini_function(fake, cfg)); _wait(run)
    assert asked == ["רכש והתקשרויות"]                                 # only the big branch was asked about
    rows = {c["collection_id"]: c for c in run.collections()}
    assert rows["procurement"]["document_count"] == 0 and rows["procurement"]["document_count_total"] == 11
    assert rows["procurement_tenders"]["document_count"] == 6 and rows["procurement_tenders"]["level"] == 2
    assert rows["procurement_contracts"]["path_ids"] == ["procurement", "procurement_contracts"]
    assert rows["procurement_contracts"]["path_names"] == "רכש והתקשרויות > הסכמים"
    assert rows["c01"]["name"] == "הסעות" and rows["c01"]["document_count_total"] == 1   # too small to split, fallback root id
    f = run.forest()
    assert f["total"] == 12 and f["needs_approval"] and f["new_count"] == 4
    assert [t["name"] for t in f["trees"]] == ["רכש והתקשרויות", "הסעות"]
    assert [(k["name"], k["count"]) for k in f["trees"][0]["kids"]] == [("מכרזים", 6), ("הסכמים", 5)]

    class FakeGcs:
        def __init__(self):
            self.objects = {}
        def upload_file(self, bucket, name, path, size):
            self.objects[f"{bucket}/{name}"] = open(path, "rb").read()
        def put_text(self, bucket, name, text):
            self.objects[f"{bucket}/{name}"] = text

    gcs = FakeGcs()
    try:
        run.start_upload(cfg, gcs); assert False
    except ValueError as ex:
        assert "Approve the structure" in str(ex)
    # the user edits before approving: rename a branch, merge the small root into the big one
    run.edit_structure("rename", "procurement_tenders", name="מכרזים פומביים")
    run.edit_structure("merge", "c01", target="procurement")
    try:
        run.edit_structure("move", "procurement", target="procurement_tenders"); assert False
    except ValueError:
        pass
    assert run.forest()["total"] == 12 and len(run.forest()["trees"]) == 1
    run.approve_structure()
    run.start_upload(cfg, gcs); _wait(run)
    assert run.status()["delivered"] and run.status()["upload"]["done"] == 12
    assert "my-bucket/ingest/raw/ab12cd34/rechesh/michraz 0.txt" in gcs.objects
    docs = [json.loads(l) for l in gcs.objects[f"my-bucket/ingest/manifest/run_id={run.run_id}/documents-00001.jsonl"].splitlines()]
    assert set(docs[0]) == {c for c, _, _ in export.DOCUMENT_COLUMNS}
    assert {d["collection_id"] for d in docs} == {"procurement_tenders", "procurement_contracts", "procurement"}
    crows = {c["collection_id"]: c for c in map(json.loads, gcs.objects[f"my-bucket/ingest/manifest/run_id={run.run_id}/collections.jsonl"].splitlines())}
    assert set(next(iter(crows.values()))) == {c for c, _, _ in export.COLLECTION_COLUMNS}
    assert crows["procurement"]["document_count"] == 1 and crows["procurement"]["document_count_total"] == 12
    assert crows["procurement_tenders"]["name"] == "מכרזים פומביים" and "c01" not in crows
    text = "\n".join(st["sql"] for st in export.sql_steps("p", "ingest", "me-west1", run.delivery["manifest"], run.delivery["raw"], run.delivery["collections"]))
    assert "PARTITION BY DATE(ingested_at)" in text and "MERGE `p.ingest.documents`" in text
    assert "`p.ingest.t_procurement`" in text and "'procurement' IN UNNEST(c.path_ids)" in text and "t_procurement_tenders" not in text
    assert "path_ids ARRAY<STRING>" in text and "c.path_ids[OFFSET(0)]" in text
    # a second run with the same topics adds nothing, so nothing waits for approval and nothing is re-asked
    run2 = Run([str(root)], ["text"], "balanced", str(tmp_path / "r2.sqlite"), "", src, tax_path)
    run2.start(); _wait(run2)
    asked.clear()
    run2.start_ai(cfg, providers.gemini_function(fake, cfg)); _wait(run2)
    assert not run2.forest()["needs_approval"] and run2.forest()["new_count"] == 0
    assert {c["collection_id"] for c in run2.collections()} == {"procurement_tenders", "procurement_contracts", "procurement"}


def test_split_threshold_scales_with_the_run():
    from app import collections as coll
    tax = coll.empty()
    pairs = {("רכש", f"נושא {i}"): 50 for i in range(10)}        # 500 documents on one branch
    pairs[("אחר", "x")] = 100000
    coll.assign_roots(tax, {"רכש": 500, "אחר": 100000})
    calls = []

    def split(node, made, labels):
        calls.append(node["name"])
        return {"children": [], "mapping": []}

    coll.split_pass(tax, pairs, split, ratio=0.02, min_docs=200)   # 2% of 100,500 is 2,010: 500 stays whole
    assert calls == ["אחר"] or calls == []                          # the big one has a single label, so it may not even be asked
    assert "רכש" not in calls
    calls.clear()
    del pairs[("אחר", "x")]
    coll.split_pass(tax, pairs, split, ratio=0.02, min_docs=200)   # alone, 500 > max(200, 10): asked, and it declines
    assert calls == ["רכש"] and len(tax["nodes"]) == 4              # declined split leaves the branch whole
    coll.split_pass(tax, pairs, split, ratio=0.02, min_docs=200)
    assert calls == ["רכש"]                                         # not asked again until it doubles
