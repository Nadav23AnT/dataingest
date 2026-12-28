"""Google Cloud sign-in: who is signed in on this computer, and Google's own sign-in page through the gcloud tool.

The app never sees a password or a token. gcloud opens the browser, and saves the sign-in for this user
(Application Default Credentials), where Google's libraries find it.
"""
import os
import shutil
import signal
import subprocess
import sys
import threading

from .i18n import t

SCOPES = ["https://www.googleapis.com/auth/cloud-platform"]


def find_gcloud():
    """Path of the gcloud tool, also when it was installed after this app started."""
    found = shutil.which("gcloud")
    if found:
        return found
    if sys.platform == "win32":
        bases = [os.environ.get(k) for k in ("LOCALAPPDATA", "ProgramFiles(x86)", "ProgramFiles")]
        paths = [os.path.join(b, "Google", "Cloud SDK", "google-cloud-sdk", "bin", "gcloud.cmd") for b in bases if b]
    else:
        paths = [os.path.expanduser("~/google-cloud-sdk/bin/gcloud"), "/snap/bin/gcloud", "/usr/lib/google-cloud-sdk/bin/gcloud"]
    return next((p for p in paths if os.path.isfile(p)), None)


def identity() -> dict:
    """{state: ok | none | expired | unknown, account}. Asks Google for a fresh token, so an expired sign-in is noticed."""
    import google.auth
    import google.auth.exceptions
    from google.auth.transport.requests import Request

    from .providers import trust_os_certificates
    trust_os_certificates()
    try:
        creds, _ = google.auth.default(scopes=SCOPES)
    except google.auth.exceptions.DefaultCredentialsError:
        return {"state": "none", "account": ""}
    try:
        creds.refresh(Request())
    except google.auth.exceptions.RefreshError:
        return {"state": "expired", "account": ""}
    except google.auth.exceptions.GoogleAuthError:      # no network: the sign-in may still be good
        return {"state": "unknown", "account": ""}
    account = getattr(creds, "service_account_email", "") or getattr(creds, "account", "") or ""
    return {"state": "ok", "account": "" if account == "default" else account}


def _launch(cmd):
    """Start a program that is not part of this bundle. A one-file build must not pass its own libraries on."""
    env, kw = dict(os.environ), {}
    bundle = getattr(sys, "_MEIPASS", None)
    if sys.platform == "win32":
        kw["creationflags"] = subprocess.CREATE_NO_WINDOW
    else:
        kw["start_new_session"] = True
        if bundle:
            original = env.pop("LD_LIBRARY_PATH_ORIG", None)
            env.pop("LD_LIBRARY_PATH", None)
            if original:
                env["LD_LIBRARY_PATH"] = original
    dll = None
    if bundle and sys.platform == "win32":
        import ctypes
        dll = ctypes.windll.kernel32.SetDllDirectoryW
        dll(None)
    try:
        return subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8", errors="replace", **kw)
    finally:
        if dll:
            dll(bundle)


class SignIn:
    """One sign-in at a time. `start` returns at once; the person finishes in the browser."""

    def __init__(self, timeout=600):
        self.timeout, self.proc, self.error, self.lock = timeout, None, "", threading.Lock()

    @property
    def running(self) -> bool:
        return self.proc is not None

    def start(self):
        gcloud = find_gcloud()
        if not gcloud:
            raise ValueError(t("The gcloud tool is not installed on this computer. Install it, then sign in here."))
        with self.lock:
            if self.proc is not None:
                return
            self.error = ""
            try:
                self.proc = _launch([gcloud, "auth", "application-default", "login", "--quiet"])
            except OSError as ex:
                raise ValueError(str(ex))
            threading.Thread(target=self._wait, args=(self.proc,), daemon=True).start()

    def _wait(self, proc):
        try:
            out, _ = proc.communicate(timeout=self.timeout)
            failed = proc.returncode != 0
        except subprocess.TimeoutExpired:
            self._kill(proc)
            out, failed = "", True
        with self.lock:
            if self.proc is proc:       # not cancelled
                lines = [x.strip() for x in out.splitlines() if x.strip()]
                errors = [x for x in lines if x.startswith("ERROR")]
                self.error = ((errors or lines[-1:] or [t("The sign-in was not finished.")])[0][:300]) if failed else ""
                self.proc = None

    def cancel(self):
        with self.lock:
            proc, self.proc = self.proc, None
        if proc:
            self._kill(proc)

    @staticmethod
    def _kill(proc):
        """gcloud is a script that starts Python, so its children have to stop too."""
        try:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True,
                               creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                os.killpg(proc.pid, signal.SIGTERM)
        except OSError:
            pass
