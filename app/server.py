"""Local API. Bound to 127.0.0.1 and guarded by a per-launch token."""
import csv
import os
import shutil
import string
import subprocess
import sys
import tempfile
import time
import webbrowser

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import ai, config, export, rules, sources, upload
from .scanner import Run

LINKS = {"linkedin": "https://www.linkedin.com/in/nadavchen97",
         "github": "https://github.com/Nadav23AnT"}
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


class Decide(BaseModel):
    action: str
    ids: list[int] | None = None
    reason: str | None = None
    folder: str | None = None
    save_rule: bool = False


class Settings(BaseModel):
    project: str = ""
    location: str = ""
    model_fast: str = ""
    model_strong: str = ""
    bucket: str | None = None
    bq_dataset: str = ""
    split_ratio: float | None = None
    split_min: int | None = None


class StructureEdit(BaseModel):
    op: str                      # approve | rename | move | merge
    node_id: str = ""
    name: str | None = None
    target: str | None = None


class NewSource(BaseModel):
    name: str = ""
    path: str


class StartRun(BaseModel):
    roots: list[str]
    types: list[str]
    level: str = "balanced"


def data_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
    d = os.path.join(base, "drive-ingest-tool", "runs")
    os.makedirs(d, exist_ok=True)
    return d


def list_drives():
    out = []
    if os.name == "nt":
        for letter in string.ascii_uppercase:
            root = f"{letter}:\\"
            if os.path.exists(root):
                try:
                    u = shutil.disk_usage(root)
                    out.append({"path": root, "total": u.total, "free": u.free})
                except OSError:
                    out.append({"path": root, "total": None, "free": None})
    else:
        seen = [os.path.expanduser("~")]
        for base in ("/mnt", "/media", os.path.join("/media", os.environ.get("USER", "")), "/Volumes"):
            if os.path.isdir(base):
                try:
                    seen += [e.path for e in os.scandir(base) if e.is_dir(follow_symlinks=False)]
                except OSError:
                    pass
        for path in list(dict.fromkeys(seen))[:12]:
            try:
                u = shutil.disk_usage(path)
                out.append({"path": path, "total": u.total, "free": u.free})
            except OSError:
                pass
    return out


def create_app(token: str) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None)
    app.state.run = None
    app.state.window = None
    app.state.ai_client = None   # tests inject fakes here
    app.state.gcs = None

    def auth(x_token: str = Header(default="")):
        if x_token != token:
            raise HTTPException(401, "bad token")

    def current() -> Run:
        if app.state.run is None:
            raise HTTPException(404, "no run")
        return app.state.run

    @app.get("/", response_class=HTMLResponse)
    def index():
        with open(os.path.join(STATIC, "index.html"), encoding="utf-8") as f:
            return f.read().replace("__TOKEN__", token)

    @app.get("/api/config", dependencies=[Depends(auth)])
    def app_config():
        return {"drives": list_drives(), "types": rules.FILE_TYPES,
                "has_dialog": app.state.window is not None}

    @app.post("/api/open-link/{name}", dependencies=[Depends(auth)])
    def open_link(name: str):
        if name not in LINKS:
            raise HTTPException(404, "unknown link")
        webbrowser.open(LINKS[name])
        return {"ok": True}

    def sources_path():
        return os.path.join(os.path.dirname(data_dir()), "sources.json")

    def list_sources():
        return [{**it, "reachable": os.path.isdir(it["path"])} for it in sources.load(sources_path())]

    @app.get("/api/sources", dependencies=[Depends(auth)])
    def get_sources():
        return list_sources()

    @app.post("/api/sources", dependencies=[Depends(auth)])
    def add_source(body: NewSource):
        if not body.path.strip() or not os.path.isdir(body.path.strip()):
            raise HTTPException(400, "הנתיב לא קיים, או שלמשתמש שמריץ את האפליקציה אין גישה אליו")
        try:
            sources.add(sources_path(), body.name, body.path.strip())
        except ValueError as ex:
            raise HTTPException(400, str(ex))
        return list_sources()

    @app.delete("/api/sources/{sid}", dependencies=[Depends(auth)])
    def delete_source(sid: str):
        sources.remove(sources_path(), sid)
        return list_sources()

    @app.post("/api/pick-folder", dependencies=[Depends(auth)])
    def pick_folder():
        win = app.state.window
        if win is None:
            raise HTTPException(400, "no window")
        import webview
        kind = getattr(getattr(webview, "FileDialog", None), "FOLDER", None)
        if kind is None:
            kind = webview.FOLDER_DIALOG
        res = win.create_file_dialog(kind)
        return {"path": res[0] if res else None}

    @app.post("/api/run", dependencies=[Depends(auth)])
    def start(body: StartRun):
        if not body.roots:
            raise HTTPException(400, "יש לבחור לפחות מקור אחד")
        for r in body.roots:
            if not os.path.isdir(r):
                raise HTTPException(400, f"אין גישה למקור: {r}")
        if not body.types:
            raise HTTPException(400, "יש לבחור לפחות סוג קובץ אחד")
        old = app.state.run
        if old and old.phase in ("scanning", "dedup", "content", "ai", "upload"):
            raise HTTPException(409, "כבר יש ריצה פעילה")
        if old:
            old.db.close()
        db_path = os.path.join(data_dir(), time.strftime("run-%Y%m%d-%H%M%S.sqlite"))
        rules_path = os.path.join(os.path.dirname(data_dir()), "folder-rules.json")
        roots = sources.top_level(body.roots)
        saved = {os.path.normcase(it["path"]): it for it in sources.load(sources_path())}
        srcs = []
        for i, r in enumerate(roots):
            it = saved.get(os.path.normcase(r))
            srcs.append({"id": it["id"] if it else f"s{i + 1}", "name": it["name"] if it else r, "path": r})
        run = Run(roots, body.types, body.level, db_path, rules_path, srcs,
                  os.path.join(os.path.dirname(data_dir()), "taxonomy.json"))
        app.state.run = run
        run.start()
        return run.status()

    @app.get("/api/run", dependencies=[Depends(auth)])
    def status():
        return current().status()

    @app.post("/api/run/stop", dependencies=[Depends(auth)])
    def stop():
        current().stop()
        return {"ok": True}

    @app.get("/api/run/files", dependencies=[Depends(auth)])
    def files(state: str, reason: str | None = None, limit: int = 200):
        sql = "SELECT path,size,mtime,state,reason FROM files WHERE state=?"
        args = [state]
        if reason:
            sql += " AND reason=?"
            args.append(reason)
        rows = current().db.read(sql + " LIMIT ?", args + [min(limit, 1000)])
        return [dict(zip(("path", "size", "mtime", "state", "reason"), r)) for r in rows]

    @app.get("/api/run/excluded-types", dependencies=[Depends(auth)])
    def excluded_types():
        rows = current().db.read(
            "SELECT ext,COUNT(*) FROM files WHERE reason='type_not_selected' GROUP BY ext ORDER BY 2 DESC LIMIT 12")
        return [{"ext": e or "(ללא סיומת)", "count": c} for e, c in rows]

    @app.get("/api/run/review", dependencies=[Depends(auth)])
    def review(reason: str, limit: int = 300):
        rows = current().db.read(
            "SELECT id,path,name,size,mtime,substr(snippet,1,600),ai_reason FROM files "
            "WHERE state='review' AND reason=? ORDER BY path LIMIT ?", (reason, min(limit, 1000)))
        return [{"id": i, "folder": os.path.dirname(p), "name": n, "size": sz, "mtime": mt, "snippet": sn, "ai_reason": ar}
                for i, p, n, sz, mt, sn, ar in rows]

    @app.post("/api/run/review/decide", dependencies=[Depends(auth)])
    def decide(body: Decide):
        try:
            n = current().decide(body.action, body.ids, body.reason, body.folder, body.save_rule)
        except ValueError as ex:
            raise HTTPException(400, str(ex))
        return {"changed": n, "status": current().status()}

    @app.post("/api/run/open/{fid}", dependencies=[Depends(auth)])
    def open_file(fid: int):
        rows = current().db.read("SELECT path FROM files WHERE id=?", (fid,))
        if not rows:
            raise HTTPException(400, "לא ניתן לפתוח את הקובץ")
        try:
            if hasattr(os, "startfile"):
                os.startfile(rows[0][0])
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", rows[0][0]])
        except OSError:
            raise HTTPException(400, "לא ניתן לפתוח את הקובץ במחשב הזה")
        return {"ok": True}

    def settings_path():
        return os.path.join(os.path.dirname(data_dir()), "config.json")

    @app.get("/api/settings", dependencies=[Depends(auth)])
    def get_settings():
        return config.load(settings_path())

    @app.post("/api/settings", dependencies=[Depends(auth)])
    def set_settings(body: Settings):
        try:
            return config.save(settings_path(), body.model_dump())
        except ValueError as ex:
            raise HTTPException(400, str(ex))

    @app.post("/api/ai/check", dependencies=[Depends(auth)])
    def ai_check(body: Settings):
        try:
            cfg = config.save(settings_path(), body.model_dump())
        except ValueError as ex:
            raise HTTPException(400, str(ex))
        models = list(dict.fromkeys([cfg["model_fast"], cfg["model_strong"]] + config.CANDIDATES))
        return {**ai.check(cfg, models), "settings": cfg}

    @app.get("/api/run/ai-estimate", dependencies=[Depends(auth)])
    def ai_estimate():
        files = current().ai_candidates()
        return {"files": len(files), "tokens": ai.estimate_tokens(files) if files else 0}

    @app.post("/api/run/ai", dependencies=[Depends(auth)])
    def ai_start():
        cfg = config.load(settings_path())
        try:
            client = app.state.ai_client or ai.Vertex(cfg)
            cache = ai.Cache(os.path.join(os.path.dirname(data_dir()), "ai-cache.sqlite"))
            current().start_ai(cfg, client.generate, cache)
        except ValueError as ex:
            raise HTTPException(400, str(ex))
        except Exception as ex:
            raise HTTPException(400, f"אין חיבור ל-AI. לבדוק במסך החיבור. ({ex})")
        return current().status()

    @app.get("/api/run/context", dependencies=[Depends(auth)])
    def context(source: int | None = None):
        return current().forest(source)

    @app.post("/api/run/structure", dependencies=[Depends(auth)])
    def structure(body: StructureEdit):
        run = current()
        try:
            if body.op == "approve":
                run.approve_structure()
            else:
                run.edit_structure(body.op, body.node_id, body.name, body.target)
        except ValueError as ex:
            raise HTTPException(400, str(ex))
        return run.forest()

    @app.post("/api/run/upload", dependencies=[Depends(auth)])
    def upload_start():
        cfg = config.load(settings_path())
        try:
            gcs = app.state.gcs or upload.Gcs((app.state.ai_client or ai.Vertex(cfg)).session)
            current().start_upload(cfg, gcs)
        except ValueError as ex:
            raise HTTPException(400, str(ex))
        except Exception as ex:
            raise HTTPException(400, f"אין חיבור ל-Google Cloud. לבדוק במסך החיבור. ({ex})")
        return current().status()

    @app.get("/api/run/handoff", dependencies=[Depends(auth)])
    def handoff():
        run = current()
        if not run.delivery:
            raise HTTPException(404, "עדיין לא הועלה כלום")
        cfg = config.load(settings_path())
        d = run.delivery
        return {**d, "run_id": run.run_id, "failed": run.up["failed"], "dataset": cfg["bq_dataset"],
                "forest": run.forest(limit=1000)["trees"],
                "sql": export.sql_steps(cfg["project"] or "[PROJECT]", cfg["bq_dataset"], cfg["location"] or "[LOCATION]",
                                        d["manifest"], d["raw"], d["collections"])}

    @app.post("/api/run/export", dependencies=[Depends(auth)])
    def export_report():
        run = current()
        folder = os.path.join(os.path.expanduser("~"), "Downloads")
        if not os.path.isdir(folder):
            folder = data_dir()
        out = os.path.join(folder, time.strftime("drive-ingest-decisions-%Y%m%d-%H%M%S.csv"))
        with open(out, "w", newline="", encoding="utf-8-sig") as f:  # BOM so Excel reads Hebrew paths
            w = csv.writer(f)
            w.writerow(["kind", "path", "state", "reason", "layer", "size", "sha256"])
            w.writerows(run.db.read(
                "SELECT 'file',path,state,reason,layer,size,sha256 FROM files WHERE state!='pending'"))
            for path, reason in run.db.read("SELECT path,reason FROM skipped_dirs"):
                w.writerow(["folder", path, "skipped", reason, "scan", "", ""])
        return {"path": out}

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
