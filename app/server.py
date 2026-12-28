"""Local API. Bound to 127.0.0.1 and guarded by a per-launch token."""
import csv
import json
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

from . import accounts, ai, config, export, i18n, providers, rules, sources, targets
from .i18n import t
from .scanner import Run

LINKS = {"linkedin": "https://www.linkedin.com/in/nadavchen97",
         "github": "https://github.com/Nadav23AnT/siftgrove",
         "openrouter": "https://openrouter.ai/settings/keys"}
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
    model_fast: str | None = None
    model_strong: str | None = None
    bucket: str | None = None
    bq_dataset: str = ""
    split_ratio: float | None = None
    split_min: int | None = None
    provider_fast: str = ""
    provider_strong: str = ""
    base_url: str | None = None
    claude_location: str = ""
    ai_service: str = ""
    other_provider: str = ""
    target: str = ""
    aws_region: str = ""
    s3_bucket: str | None = None
    local_dir: str | None = None
    content_language: str | None = None
    scan_workers: int | None = None
    extract_workers: int | None = None
    ai_workers: int | None = None
    upload_workers: int | None = None


class Language(BaseModel):
    language: str


class ApiKey(BaseModel):
    provider: str
    key: str = ""                # empty removes the saved key


class GoogleFile(BaseModel):
    text: str


class AwsKeys(BaseModel):
    access_key: str = ""
    secret_key: str = ""
    session_token: str = ""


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
    home = os.path.join(base, "siftgrove")
    old = os.path.join(base, "drive-ingest-tool")         # the name used up to 0.3: keep settings, sources and runs
    if not os.path.exists(home) and os.path.isdir(old):
        try:
            os.rename(old, home)
        except OSError:                                   # in use by an older copy that is still open
            home = old
    d = os.path.join(home, "runs")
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
    app.state.engine = None      # tests inject fakes here
    app.state.gcs = None
    app.state.signin = accounts.GoogleSignIn()
    accounts.STORE["dir"] = os.path.dirname(data_dir())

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
            page = f.read()
        info = i18n.use(config.load(settings_path())["language"])
        texts = {"language": info["id"], "languages": i18n.languages(), "texts": i18n.catalog()}
        # "<" is escaped so that no text can close the script tag
        return (page.replace("__LANG__", info["id"]).replace("__DIR__", info["dir"]).replace("__TOKEN__", token)
                .replace("__I18N__", json.dumps(texts, ensure_ascii=False).replace("<", "\\u003c")))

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
            raise HTTPException(400, t("The path does not exist, or the user running the app has no access to it."))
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
            raise HTTPException(400, t("Choose at least one source."))
        for r in body.roots:
            if not os.path.isdir(r):
                raise HTTPException(400, t("No access to the source: {path}", path=r))
        if not body.types:
            raise HTTPException(400, t("Choose at least one file type."))
        old = app.state.run
        if old and old.phase in ("scanning", "dedup", "content", "ai", "upload"):
            raise HTTPException(409, t("A run is already active."))
        if old:
            old.db.close()
        db_path = os.path.join(data_dir(), time.strftime("run-%Y%m%d-%H%M%S.sqlite"))
        roots = sources.top_level(body.roots)
        saved = {os.path.normcase(it["path"]): it for it in sources.load(sources_path())}
        srcs = []
        for i, r in enumerate(roots):
            it = saved.get(os.path.normcase(r))
            srcs.append({"id": it["id"] if it else f"s{i + 1}", "name": it["name"] if it else r, "path": r})
        run = Run(roots, body.types, body.level, db_path, saved_file("folder-rules.json"), srcs,
                  saved_file("taxonomy.json"), config.load(settings_path()))
        app.state.run = run
        run.start()
        return run.status()

    def last_run_path():
        """The newest run on disk, if it can be continued."""
        folder = data_dir()
        names = sorted((n for n in os.listdir(folder) if n.startswith("run-") and n.endswith(".sqlite")), reverse=True)
        return os.path.join(folder, names[0]) if names else None

    @app.get("/api/last-run", dependencies=[Depends(auth)])
    def last_run():
        path = last_run_path()
        return {"run": Run.saved(path) if path and not app.state.run else None}

    @app.post("/api/run/resume", dependencies=[Depends(auth)])
    def resume():
        path = last_run_path()
        if app.state.run or not path:
            raise HTTPException(409, t("There is no earlier run to continue."))
        try:
            app.state.run = Run.resume(path, saved_file("folder-rules.json"), saved_file("taxonomy.json"),
                                       config.load(settings_path()))
        except ValueError as ex:
            raise HTTPException(400, str(ex))
        return app.state.run.status()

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
        return [{"ext": e or t("(no extension)"), "count": c} for e, c in rows]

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
            raise HTTPException(400, t("The file cannot be opened on this computer."))
        try:
            if hasattr(os, "startfile"):
                os.startfile(rows[0][0])
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", rows[0][0]])
        except OSError:
            raise HTTPException(400, t("The file cannot be opened on this computer."))
        return {"ok": True}

    def saved_file(name):
        return os.path.join(os.path.dirname(data_dir()), name)

    def settings_path():
        return saved_file("config.json")

    def engine(cfg):
        return app.state.engine or providers.Engine(cfg, saved_file("api-keys.json"))

    def icon(family):
        """A mark placed in static/providers/ replaces the built-in letter."""
        for ext in ("svg", "png"):
            if os.path.isfile(os.path.join(STATIC, "providers", f"{family}.{ext}")):
                return f"/static/providers/{family}.{ext}"
        return None

    @app.get("/api/google", dependencies=[Depends(auth)])
    def google_state():
        s = app.state.signin
        base = {"can_sign_in": accounts.google_client() is not None, "error": "" if s.running else s.error}
        if s.running:
            return {"state": "running", "account": "", "saved": False, **base}
        return {**accounts.google_status(), **base}

    @app.post("/api/google/signin", dependencies=[Depends(auth)])
    def google_signin():
        try:
            app.state.signin.start()
        except ValueError as ex:
            raise HTTPException(400, str(ex))
        return {"ok": True}

    @app.delete("/api/google/signin", dependencies=[Depends(auth)])
    def google_cancel():
        app.state.signin.cancel()
        return {"ok": True}

    @app.post("/api/google/file", dependencies=[Depends(auth)])
    def google_file(body: GoogleFile):
        try:
            return {"project": accounts.save_google_file(body.text)}
        except ValueError as ex:
            raise HTTPException(400, str(ex))

    @app.delete("/api/google", dependencies=[Depends(auth)])
    def google_out():
        accounts.google_forget()
        return {"ok": True}

    @app.get("/api/aws", dependencies=[Depends(auth)])
    def aws_state():
        return accounts.aws_status(config.load(settings_path()))

    @app.post("/api/aws", dependencies=[Depends(auth)])
    def aws_save(body: AwsKeys):
        try:
            accounts.save_aws(body.access_key, body.secret_key, body.session_token)
        except ValueError as ex:
            raise HTTPException(400, str(ex))
        return aws_state()

    @app.delete("/api/aws", dependencies=[Depends(auth)])
    def aws_out():
        accounts.aws_forget()
        return aws_state()

    @app.get("/api/providers", dependencies=[Depends(auth)])
    def list_providers():
        return [{**p, "icon": icon(p["family"])} for p in providers.describe(saved_file("api-keys.json"))]

    @app.post("/api/keys", dependencies=[Depends(auth)])
    def set_key(body: ApiKey):
        try:
            providers.save_key(saved_file("api-keys.json"), body.provider, body.key)
        except ValueError as ex:
            raise HTTPException(400, str(ex))
        return list_providers()

    @app.get("/api/models", dependencies=[Depends(auth)])
    def models():
        """The last list that was fetched, so the screen opens at once."""
        try:
            with open(saved_file("models.json"), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {"groups": [], "for": ""}

    @app.post("/api/models", dependencies=[Depends(auth)])
    def refresh_models(body: Settings):
        cfg = set_settings(body)
        out = {"groups": engine(cfg).catalog(config.SUGGESTED), "for": config.models_key(cfg)}
        cfg = config.save(settings_path(), config.recommend(cfg, out["groups"]))
        with open(saved_file("models.json"), "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False)
        return {**out, "settings": cfg}

    @app.get("/api/settings", dependencies=[Depends(auth)])
    def get_settings():
        cfg = config.load(settings_path())
        return {**cfg, "models_key": config.models_key(cfg)}

    @app.post("/api/settings", dependencies=[Depends(auth)])
    def set_settings(body: Settings):
        try:
            return config.save(settings_path(), body.model_dump())
        except ValueError as ex:
            raise HTTPException(400, str(ex))

    @app.post("/api/language", dependencies=[Depends(auth)])
    def set_language(body: Language):
        info = i18n.use(body.language)
        config.save(settings_path(), {"language": info["id"]})
        return info

    @app.post("/api/ai/check", dependencies=[Depends(auth)])
    def ai_check(body: Settings):
        try:
            cfg = config.save(settings_path(), body.model_dump())
        except ValueError as ex:
            raise HTTPException(400, str(ex))
        return {"stages": engine(cfg).check(), "settings": cfg}

    @app.get("/api/run/ai-estimate", dependencies=[Depends(auth)])
    def ai_estimate():
        files, chars = current().ai_waiting()
        return {"files": files, "tokens": ai.estimate_tokens(files, chars)}

    @app.post("/api/run/ai", dependencies=[Depends(auth)])
    def ai_start():
        cfg = config.load(settings_path())
        if not cfg["model_fast"] or not cfg["model_strong"]:
            raise HTTPException(400, t('No model was chosen. Choose one for each stage under "Connection and target".'))
        cfg["labels_in"] = i18n.english_name(cfg["content_language"])      # fixed for the whole step
        try:
            current().start_ai(cfg, engine(cfg), ai.Cache(saved_file("ai-cache.sqlite")))
        except ValueError as ex:
            raise HTTPException(400, str(ex))
        except Exception as ex:
            raise HTTPException(400, t("No connection to the AI. Check the connection screen. ({error})", error=ex))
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
            gcs = app.state.gcs or targets.open_target(cfg)
            current().start_upload(cfg, gcs)
        except ValueError as ex:
            raise HTTPException(400, str(ex))
        except Exception as ex:
            raise HTTPException(400, t("No connection to the target. Check the connection screen. ({error})", error=ex))
        return current().status()

    @app.get("/api/run/handoff", dependencies=[Depends(auth)])
    def handoff():
        run = current()
        if not run.delivery:
            raise HTTPException(404, t("Nothing has been uploaded yet."))
        cfg = config.load(settings_path())
        d = run.delivery
        return {"target": "google", **d, "run_id": run.run_id, "failed": run.up["failed"], "dataset": cfg["bq_dataset"],
                "forest": run.forest(limit=1000)["trees"],
                "sql": export.steps_for(d, cfg, run.run_id)}

    @app.post("/api/run/export", dependencies=[Depends(auth)])
    def export_report():
        run = current()
        folder = os.path.join(os.path.expanduser("~"), "Downloads")
        if not os.path.isdir(folder):
            folder = data_dir()
        out = os.path.join(folder, time.strftime("siftgrove-decisions-%Y%m%d-%H%M%S.csv"))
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
