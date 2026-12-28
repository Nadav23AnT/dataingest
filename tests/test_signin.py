"""The sign-in button runs gcloud, reports how it ended, and can be cancelled."""
import os
import socket
import sys
import threading
import time

import pytest
import requests
import uvicorn

from app import signin
from app.server import create_app

H = {"X-Token": "t"}


def fake_gcloud(tmp_path, monkeypatch, body):
    script = tmp_path / "fake.py"
    script.write_text(body)
    if sys.platform == "win32":
        exe = tmp_path / "gcloud.cmd"
        exe.write_text(f'@"{sys.executable}" "{script}" %*\n')
    else:
        exe = tmp_path / "gcloud"
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
        exe.chmod(0o755)
    monkeypatch.setattr(signin, "find_gcloud", lambda: str(exe))


def wait(s, seconds=20):
    end = time.time() + seconds
    while s.running and time.time() < end:
        time.sleep(0.05)
    assert not s.running


def test_success_runs_the_right_command(tmp_path, monkeypatch):
    out = tmp_path / "args.txt"
    fake_gcloud(tmp_path, monkeypatch, f"import sys; open({str(out)!r}, 'w').write(' '.join(sys.argv[1:]))")
    s = signin.SignIn()
    s.start()
    wait(s)
    assert s.error == "" and out.read_text() == "auth application-default login --quiet"


def test_failure_shows_gcloud_error(tmp_path, monkeypatch):
    fake_gcloud(tmp_path, monkeypatch, "import sys; print('noise'); print('ERROR: (gcloud) access_denied'); print('tail'); sys.exit(1)")
    s = signin.SignIn()
    s.start()
    wait(s)
    assert s.error == "ERROR: (gcloud) access_denied"


def test_cancel_stops_the_child(tmp_path, monkeypatch):
    alive = tmp_path / "alive"
    fake_gcloud(tmp_path, monkeypatch, f"import time\nwhile True:\n    open({str(alive)!r}, 'w').write(str(time.time()))\n    time.sleep(0.05)")
    s = signin.SignIn()
    s.start()
    end = time.time() + 20
    while not alive.exists() and time.time() < end:
        time.sleep(0.05)
    s.cancel()
    time.sleep(1)
    before = os.path.getmtime(alive)
    time.sleep(0.6)
    assert not s.running and s.error == "" and os.path.getmtime(alive) == before


class Client:
    """The real server on a free local port."""

    def __init__(self, app):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.base, self.http = f"http://127.0.0.1:{port}", requests.Session()
        self.http.trust_env = False
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
        threading.Thread(target=self.server.run, daemon=True).start()
        end = time.time() + 20
        while not self.server.started and time.time() < end:
            time.sleep(0.05)

    def __getattr__(self, method):
        return lambda path, **kw: getattr(self.http, method)(self.base + path, timeout=20, **kw)


def test_api(tmp_path, monkeypatch):
    c = Client(create_app("t"))
    monkeypatch.setattr(signin, "identity", lambda: {"state": "none", "account": ""})
    monkeypatch.setattr(signin, "find_gcloud", lambda: None)
    assert c.get("/api/signin").status_code == 401
    assert c.get("/api/signin", headers=H).json() == {"state": "none", "account": "", "error": "", "gcloud": False}
    assert c.post("/api/signin", headers=H).status_code == 400
    fake_gcloud(tmp_path, monkeypatch, "import time; time.sleep(30)")
    assert c.post("/api/signin", headers=H).status_code == 200
    assert c.get("/api/signin", headers=H).json()["state"] == "running"
    assert c.delete("/api/signin", headers=H).status_code == 200
    assert c.get("/api/signin", headers=H).json()["state"] == "none"
    c.server.should_exit = True


@pytest.mark.parametrize("error, state", [("DefaultCredentialsError", "none"), ("RefreshError", "expired"), ("TransportError", "unknown")])
def test_identity_states(monkeypatch, error, state):
    import google.auth
    import google.auth.exceptions as ex

    class Creds:
        def refresh(self, _):
            raise getattr(ex, error)("x")

    def default(**_):
        if error == "DefaultCredentialsError":
            raise ex.DefaultCredentialsError("x")
        return Creds(), None
    monkeypatch.setattr(google.auth, "default", default)
    assert signin.identity()["state"] == state
