"""Cloud accounts, with nothing else to install.

Google Cloud: sign in with a browser from inside the app, or choose a service account file.
AWS: access keys typed or pasted in the app. In both cases a sign-in that already exists on this computer is used
when nothing was saved here. What is saved stays in the app's data folder, in files only this user can read.
"""
import base64
import hashlib
import json
import os
import re
import secrets
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

from .i18n import t

SCOPES = ["https://www.googleapis.com/auth/cloud-platform"]
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
STORE = {"dir": ""}              # set by the server; tests point it at a temporary folder


def write_private(path: str, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)


def _path(name):
    return os.path.join(STORE["dir"], name) if STORE["dir"] else ""


def _saved(name) -> dict:
    try:
        with open(_path(name), encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _forget(name):
    try:
        os.unlink(_path(name))
    except OSError:
        pass


# ---- Google Cloud ----------------------------------------------------------
GOOGLE = "google-account.json"


def google_client():
    """(id, secret) of the app's own OAuth client, or None in a build that has none.
    For a desktop app Google does not treat this secret as confidential, but it stays out of the repository."""
    cid, secret = os.environ.get("SIFTGROVE_GOOGLE_CLIENT_ID"), os.environ.get("SIFTGROVE_GOOGLE_CLIENT_SECRET")
    if not cid:
        try:
            from . import _google_client as c        # written by the release build
            cid, secret = c.CLIENT_ID, c.CLIENT_SECRET
        except ImportError:
            return None
    return (cid, secret or "") if cid else None


def save_google_file(text: str):
    try:
        info = json.loads(text)
    except ValueError:
        info = None
    if not isinstance(info, dict) or info.get("type") != "service_account" or not info.get("private_key") or not info.get("client_email"):
        raise ValueError(t("This is not a Google service account key file (JSON)."))
    # the endpoints are fixed here, so an edited file cannot send the signed request elsewhere
    write_private(_path(GOOGLE), {**{k: info.get(k) for k in ("type", "project_id", "private_key_id", "private_key", "client_email", "client_id")},
                                  "token_uri": TOKEN_URL})
    return info.get("project_id") or ""


def google_credentials(project=""):
    """The account saved in the app, otherwise the one this computer already has."""
    import google.auth
    from google.oauth2 import credentials, service_account
    info = _saved(GOOGLE)
    if info.get("type") == "service_account":
        return service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
    if info.get("type") == "authorized_user":
        creds = credentials.Credentials.from_authorized_user_info({k: v for k, v in info.items() if k != "account"}, scopes=SCOPES)
        return creds.with_quota_project(project) if project else creds
    return google.auth.default(scopes=SCOPES)[0]


def google_status() -> dict:
    """{state: ok | none | expired | unknown, account, saved}. Asks for a fresh token, so an expired sign-in is noticed."""
    from google.auth import exceptions as ex
    from google.auth.transport.requests import Request

    from .providers import trust_os_certificates
    trust_os_certificates()
    info = _saved(GOOGLE)
    out = {"state": "ok", "account": info.get("account") or info.get("client_email") or "", "saved": bool(info)}
    try:
        creds = google_credentials()
        creds.refresh(Request())
        account = getattr(creds, "service_account_email", "") or getattr(creds, "account", "") or ""
        out["account"] = out["account"] or ("" if account == "default" else account)
    except (ex.DefaultCredentialsError, ValueError):
        out["state"] = "none"
    except ex.RefreshError:
        out["state"] = "expired"
    except ex.GoogleAuthError:               # no network: the sign-in may still be good
        out["state"] = "unknown"
    return out


def google_forget():
    _forget(GOOGLE)


class GoogleSignIn:
    """The browser sign-in for desktop apps: a one-time local address receives the answer (OAuth with PKCE)."""

    def __init__(self, timeout=300, open_browser=None):
        self.timeout, self.error, self.server, self.lock = timeout, "", None, threading.Lock()
        self.open_browser = open_browser

    @property
    def running(self):
        return self.server is not None

    def start(self):
        client = google_client()
        if not client:
            raise ValueError(t("This build has no Google sign-in. Choose a service account file instead."))
        with self.lock:
            if self.server:
                return
            self.error = ""
            verifier, state, answer = secrets.token_urlsafe(64), secrets.token_urlsafe(24), {}

            class Handler(BaseHTTPRequestHandler):
                def do_GET(self):
                    q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).items()}
                    known = secrets.compare_digest(q.get("state", ""), state)
                    if known:
                        answer.update(q)
                    page = f"<!doctype html><meta charset=utf-8><title>Siftgrove</title><p style='font:18px system-ui;margin:3em'>{t('You can close this tab and go back to Siftgrove.')}</p>"
                    self.send_response(200 if known else 404)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(page.encode() if known else b"")

                def log_message(self, *a):
                    pass

            server = HTTPServer(("127.0.0.1", 0), Handler)
            server.timeout = 0.5
            self.server = server
        redirect = f"http://127.0.0.1:{server.server_port}"
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        url = AUTH_URL + "?" + urllib.parse.urlencode({
            "client_id": client[0], "redirect_uri": redirect, "response_type": "code", "scope": " ".join(["openid", "email", *SCOPES]),
            "state": state, "code_challenge": challenge, "code_challenge_method": "S256", "access_type": "offline", "prompt": "consent select_account"})
        threading.Thread(target=self._wait, args=(server, answer, client, verifier, redirect), daemon=True).start()
        if self.open_browser:
            self.open_browser(url)
        else:
            import webbrowser
            webbrowser.open(url)

    def _wait(self, server, answer, client, verifier, redirect):
        end, error = time.time() + self.timeout, ""
        try:
            while self.server is server and not answer and time.time() < end:
                server.handle_request()
            if self.server is not server:            # cancelled
                return
            if "code" in answer:
                self._exchange(answer["code"], client, verifier, redirect)
            else:
                error = t("The sign-in was not finished.")
        except Exception as ex:
            error = str(ex)[:300]
        finally:
            server.server_close()
            with self.lock:
                if self.server is server:
                    self.server, self.error = None, error

    @staticmethod
    def _exchange(code, client, verifier, redirect):
        import requests

        from .providers import trust_os_certificates
        trust_os_certificates()
        r = requests.post(TOKEN_URL, timeout=30, data={"code": code, "client_id": client[0], "client_secret": client[1], "code_verifier": verifier,
                                                       "redirect_uri": redirect, "grant_type": "authorization_code"})
        data = r.json()
        if r.status_code != 200 or not data.get("refresh_token"):
            raise ValueError(data.get("error_description") or data.get("error") or t("The sign-in was not finished."))
        if SCOPES[0] not in data.get("scope", "").split():
            raise ValueError(t("Google Cloud access was not approved on the sign-in page. Sign in again and tick the box."))
        email = ""
        try:                                         # only for display
            part = data["id_token"].split(".")[1]
            email = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))).get("email", "")
        except (KeyError, IndexError, ValueError):
            pass
        write_private(_path(GOOGLE), {"type": "authorized_user", "client_id": client[0], "client_secret": client[1],
                                      "refresh_token": data["refresh_token"], "account": email})

    def cancel(self):
        with self.lock:
            self.server = None


# ---- AWS -------------------------------------------------------------------
AWS = "aws-account.json"
AWS_FIELDS = ("access_key", "secret_key", "session_token")


def save_aws(access_key: str, secret_key: str, session_token: str = ""):
    values = {k: v.strip() for k, v in zip(AWS_FIELDS, (access_key, secret_key, session_token))}
    if not re.fullmatch(r"[A-Z0-9]{16,128}", values["access_key"]) or not values["secret_key"]:
        raise ValueError(t("Fill in both the access key ID and the secret access key."))
    write_private(_path(AWS), values)


def aws_forget():
    _forget(AWS)


def aws_session(cfg):
    import boto3

    from .providers import trust_os_certificates
    trust_os_certificates()
    try:                                     # botocore keeps its own reference to the class that was just replaced
        import botocore.httpsession
        import truststore
        botocore.httpsession.SSLContext = truststore.SSLContext
    except ImportError:
        pass
    region, saved = cfg.get("aws_region") or None, _saved(AWS)
    if saved.get("access_key"):
        return boto3.Session(saved["access_key"], saved["secret_key"], saved.get("session_token") or None, region)
    return boto3.Session(region_name=region)


def aws_client(cfg, service, **options):
    from botocore.config import Config
    from botocore.exceptions import BotoCoreError
    try:
        return aws_session(cfg).client(service, config=Config(
            retries={"total_max_attempts": 1}, connect_timeout=20, read_timeout=300, max_pool_connections=128, **options))
    except BotoCoreError as ex:
        raise ValueError(str(ex))


def aws_status(cfg) -> dict:
    from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError
    from botocore.parsers import ResponseParserError      # a proxy answered in place of AWS
    out = {"state": "ok", "account": "", "error": "", "saved": bool(_saved(AWS))}
    try:
        s = aws_session(cfg)
        if s.get_credentials() is None:
            return {**out, "state": "none"}
        out["account"] = aws_client({**cfg, "aws_region": cfg.get("aws_region") or "us-east-1"}, "sts").get_caller_identity()["Arn"]
    except NoCredentialsError:
        out["state"] = "none"
    except ClientError as ex:
        out.update(state="expired", error=ex.response.get("Error", {}).get("Message", str(ex))[:200])
    except (BotoCoreError, ResponseParserError, ValueError) as ex:
        out.update(state="unknown", error=str(ex)[:200])
    return out
