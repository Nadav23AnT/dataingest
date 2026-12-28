"""Upload to Cloud Storage through the JSON API, with the Google Cloud identity on this machine."""
import urllib.parse

from .i18n import t
from .providers import BUSY_STATUS, PerThread, google_sessions

CHUNK = 8 * 1024 * 1024
API = "https://storage.googleapis.com"


class UploadError(Exception):
    def __init__(self, msg, busy=False):
        super().__init__(msg)
        self.busy = busy            # worth waiting and trying again


class Gcs:
    """Safe to call from many threads: each one gets its own HTTP session."""

    def __init__(self, sessions: PerThread | None = None):
        self.sessions = sessions or google_sessions()[0]

    @classmethod
    def connect(cls, cfg):
        return cls(google_sessions(cfg.get("project", ""))[0])

    def _send(self, method: str, url: str, ok=(200, 201), **kw):
        import google.auth.exceptions
        import requests
        try:
            r = self.sessions.get().request(method, url, **kw)
        except (requests.RequestException, google.auth.exceptions.TransportError) as ex:
            raise UploadError(t("Network error: {error}", error=ex), busy=True)
        if r.status_code in ok:
            return r
        try:
            msg = r.json()["error"]["message"]
        except Exception:
            msg = r.text[:200]
        raise UploadError(f"{r.status_code}: {msg}", busy=r.status_code in BUSY_STATUS)

    def put_text(self, bucket: str, name: str, text: str):
        url = f"{API}/upload/storage/v1/b/{bucket}/o?uploadType=media&name={urllib.parse.quote(name, safe='')}"
        self._send("POST", url, data=text.encode("utf-8"), headers={"Content-Type": "application/json; charset=utf-8"}, timeout=120)

    def upload_file(self, bucket: str, name: str, path: str, size: int):
        """Small files in one request, large ones in resumable chunks. Overwrites the same object name."""
        quoted = urllib.parse.quote(name, safe="")
        with open(path, "rb") as f:
            if size <= CHUNK:
                url = f"{API}/upload/storage/v1/b/{bucket}/o?uploadType=media&name={quoted}"
                self._send("POST", url, data=f.read(), headers={"Content-Type": "application/octet-stream"}, timeout=300)
                return
            url = f"{API}/upload/storage/v1/b/{bucket}/o?uploadType=resumable&name={quoted}"
            r = self._send("POST", url, headers={"X-Upload-Content-Length": str(size), "Content-Length": "0"}, timeout=60)
            session_uri, sent = r.headers["Location"], 0
            while sent < size:
                chunk = f.read(min(CHUNK, size - sent))
                if not chunk:
                    raise UploadError(t("The file changed during the upload."))
                end = sent + len(chunk) - 1
                self._send("PUT", session_uri, ok=(200, 201, 308), data=chunk, timeout=600,
                           headers={"Content-Range": f"bytes {sent}-{end}/{size}"})
                sent = end + 1
