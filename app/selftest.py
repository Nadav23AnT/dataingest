"""DataIngest --selftest: proves that a build works on this machine, without a window and without a network.

Checks the parts a packaged build tends to break: bundled files, document parsers and worker processes.
Exit code 0 means it passed. On failure the reason is written to dataingest-selftest.txt in the current folder.
"""
import json
import os
import tempfile
import traceback


def run() -> int:
    try:
        _check()
        return 0
    except BaseException:
        with open("dataingest-selftest.txt", "w", encoding="utf-8") as f:
            f.write(traceback.format_exc())
        return 1


def _check():
    from docx import Document
    from openpyxl import Workbook
    from pptx import Presentation

    from . import i18n
    from .providers import gemini_function
    from .scanner import Run
    from .server import STATIC, create_app

    create_app("t")
    assert len(i18n.languages()) > 1, "language files are missing"
    for name in ("index.html", "app.js", "style.css"):
        assert os.path.getsize(os.path.join(STATIC, name)) > 0, name

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        root = os.path.join(tmp, "docs")
        os.mkdir(root)
        d = Document()
        d.add_paragraph("Updated purchasing procedure, with signing authority and dates for next year")
        d.save(os.path.join(root, "nohal.docx"))
        w = Workbook()
        w.active.append(["Supplier", "Amount"])
        w.save(os.path.join(root, "budget.xlsx"))
        p = Presentation()
        p.slides.add_slide(p.slide_layouts[0]).shapes.title.text = "Annual work plan: goals, budget and dates"
        p.save(os.path.join(root, "plan.pptx"))
        with open(os.path.join(root, "broken.docx"), "wb") as f:
            f.write(b"PK\x03\x04 not really a document")

        run = Run(root, ["word", "excel", "ppt"], "balanced", os.path.join(tmp, "run.sqlite"))
        run.start()
        run._thread.join(180)
        s = run.status()
        assert s["phase"] == "done", s
        assert (s["scanned"], s["pending"], s["review"]) == (4, 3, 1), s
        assert run.db.one("SELECT COUNT(*) FROM files WHERE snippet IS NOT NULL") == 3, "documents were not read"

        def model(name, body):
            cards = json.loads(body["contents"][0]["parts"][0]["text"])
            out = [{"id": c["id"], "decision": "keep", "confidence": 1, "topic": "Purchasing"} for c in cards] if isinstance(cards, list) else {}
            return {"candidates": [{"content": {"parts": [{"text": json.dumps(out)}]}}]}

        cfg = {"model_fast": "a", "model_strong": "b"}
        run.start_ai(cfg, gemini_function(model, cfg))
        run._thread.join(60)
        s = run.status()
        assert s["ai"]["keep"] == 3 and s["ai_error"] is None, s
        run.db.close()
