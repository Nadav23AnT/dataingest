"""Upload to Cloud Storage through the JSON API with the same credentials as the AI layer."""
import urllib.parse

CHUNK = 8 * 1024 * 1024
API = "https://storage.googleapis.com"


class UploadError(Exception):
    pass


class Gcs:
    def __init__(self, session):
        self.s = session

    def _check(self, r, ok=(200, 201)):
        if r.status_code not in ok:
            try:
                msg = r.json()["error"]["message"]
            except Exception:
                msg = r.text[:200]
            raise UploadError(f"{r.status_code}: {msg}")

    def put_text(self, bucket: str, name: str, text: str):
        url = f"{API}/upload/storage/v1/b/{bucket}/o?uploadType=media&name={urllib.parse.quote(name, safe='')}"
        self._check(self.s.post(url, data=text.encode("utf-8"),
                                headers={"Content-Type": "application/json; charset=utf-8"}, timeout=120))

    def upload_file(self, bucket: str, name: str, path: str, size: int):
        """Small files in one request, large ones in resumable chunks. Overwrites the same object name."""
        quoted = urllib.parse.quote(name, safe="")
        if size <= CHUNK:
            with open(path, "rb") as f:
                data = f.read()
            url = f"{API}/upload/storage/v1/b/{bucket}/o?uploadType=media&name={quoted}"
            self._check(self.s.post(url, data=data, headers={"Content-Type": "application/octet-stream"}, timeout=300))
            return
        url = f"{API}/upload/storage/v1/b/{bucket}/o?uploadType=resumable&name={quoted}"
        r = self.s.post(url, headers={"X-Upload-Content-Length": str(size), "Content-Length": "0"}, timeout=60)
        self._check(r)
        session_uri = r.headers["Location"]
        sent = 0
        with open(path, "rb") as f:
            while sent < size:
                chunk = f.read(CHUNK)
                end = sent + len(chunk) - 1
                r = self.s.put(session_uri, data=chunk, timeout=600,
                               headers={"Content-Range": f"bytes {sent}-{end}/{size}"})
                self._check(r, ok=(200, 201, 308))
                sent = end + 1
