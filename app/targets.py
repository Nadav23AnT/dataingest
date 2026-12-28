"""Where kept files and the table go: Cloud Storage, S3, or a folder on this computer.

Every store has upload_file(bucket, name, path, size) and put_text(bucket, name, text), and is safe to call from many threads.
"""
import json
import os
import shutil
import sqlite3
import tempfile

from . import accounts, export
from .i18n import t
from .upload import Gcs, UploadError

SCHEMES = {"google": "gs://", "aws": "s3://"}
SETTING = {"google": "bucket", "aws": "s3_bucket", "local": "local_dir"}
DB_NAME = "siftgrove.db"


class Place:
    """The address of a target: a bucket with an optional prefix, or a folder."""

    def __init__(self, cfg):
        self.kind = cfg.get("target") or "google"
        value = cfg.get(SETTING[self.kind]) or ""
        if not value:
            raise ValueError(t('No target is set. Set it under "Connection and target".'))
        self.scheme = SCHEMES.get(self.kind)
        if self.scheme:
            bucket, _, prefix = value[len(self.scheme):].strip("/").partition("/")
            self.bucket, self.prefix = bucket, prefix + "/" if prefix else ""
        else:
            self.bucket, self.prefix = value, ""

    def uri(self, name=""):
        """Address of one object, or of a "folder" when the name is empty or ends with a slash."""
        if self.scheme:
            return f"{self.scheme}{self.bucket}/{name}"
        path = os.path.join(self.bucket, *[p for p in name.split("/") if p])
        return path + os.sep if name.endswith("/") or not name else path


def open_target(cfg):
    kind = cfg.get("target") or "google"
    return Gcs.connect(cfg) if kind == "google" else S3(accounts.aws_client(cfg, "s3")) if kind == "aws" else Folder()


class S3:
    SMALL = 8 * 1024 * 1024
    BUSY = {"SlowDown", "ServiceUnavailable", "InternalError", "RequestTimeout", "Throttling", "ThrottlingException", "RequestTimeTooSkewed"}

    def __init__(self, client):
        self.client = client

    def _call(self, do):
        from boto3.exceptions import S3UploadFailedError
        from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError, ParamValidationError
        from botocore.parsers import ResponseParserError
        try:
            do()
        except (NoCredentialsError, ParamValidationError) as ex:
            raise UploadError(str(ex))
        except ClientError as ex:
            err, status = ex.response.get("Error", {}), ex.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)
            raise UploadError(f"{err.get('Code', status)}: {err.get('Message', '')}", busy=err.get("Code") in self.BUSY or status in (429, 500, 502, 503, 504))
        except S3UploadFailedError as ex:
            raise UploadError(str(ex), busy=any(b in str(ex) for b in self.BUSY))
        except (BotoCoreError, ResponseParserError) as ex:
            raise UploadError(t("Network error: {error}", error=ex), busy=True)

    def put_text(self, bucket, name, text):
        self._call(lambda: self.client.put_object(Bucket=bucket, Key=name, Body=text.encode("utf-8"), ContentType="application/json; charset=utf-8"))

    def upload_file(self, bucket, name, path, size):
        if size <= self.SMALL:
            with open(path, "rb") as f:
                data = f.read()
            return self._call(lambda: self.client.put_object(Bucket=bucket, Key=name, Body=data))
        from boto3.s3.transfer import TransferConfig        # in parts, one after the other: files already run in parallel
        self._call(lambda: self.client.upload_file(path, bucket, name, Config=TransferConfig(use_threads=False)))


class Folder:
    """Copies into a folder and keeps the tables in a SQLite file there. Nothing leaves the computer."""

    @staticmethod
    def _path(root, name):
        path = os.path.join(root, *name.split("/"))
        if os.name == "nt" and len(path) > 240 and not path.startswith("\\\\?\\"):
            path = "\\\\?\\UNC\\" + path[2:] if path.startswith("\\\\") else "\\\\?\\" + path
        os.makedirs(os.path.dirname(path), exist_ok=True)
        return path

    def _write(self, root, name, fill):
        """Under a temporary name first, so a stopped run never leaves half a file."""
        path = tmp = ""
        try:
            path = self._path(root, name)
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".siftgrove-")
            os.close(fd)
            fill(tmp)
            os.replace(tmp, path)
        except OSError as ex:
            if tmp and os.path.exists(tmp):
                os.unlink(tmp)
            raise UploadError(str(ex))

    def upload_file(self, root, name, path, size):
        self._write(root, name, lambda tmp: shutil.copy2(path, tmp))

    def put_text(self, root, name, text):
        def fill(tmp):
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(text)
        self._write(root, name, fill)

    def finish(self, root, manifest):
        """Load the manifest into the SQLite tables. Running it again updates rows and adds none."""
        kinds = {"INT64": "INTEGER", "BOOL": "INTEGER"}
        folder = os.path.join(root, *manifest.strip("/").split("/"))
        db = sqlite3.connect(os.path.join(root, DB_NAME))
        try:
            with db:
                for table, cols, key in (("documents", export.DOCUMENT_COLUMNS, "document_id"), ("collections", export.COLLECTION_COLUMNS, "collection_id")):
                    columns = ", ".join(f"{c} {kinds.get(k, 'TEXT')}" + (" PRIMARY KEY" if c == key else "") for c, k, _ in cols)
                    db.execute(f"CREATE TABLE IF NOT EXISTS {table} ({columns})")
                    names = [c for c, _, _ in cols]
                    put = f"INSERT OR REPLACE INTO {table} ({','.join(names)}) VALUES ({','.join('?' * len(names))})"
                    if table == "collections":
                        db.execute("DELETE FROM collections")
                    for file in sorted(f for f in os.listdir(folder) if f.startswith(table)):
                        with open(os.path.join(folder, file), encoding="utf-8") as f:
                            db.executemany(put, ([json.dumps(r[c], ensure_ascii=False) if isinstance(r[c], list) else r[c] for c in names]
                                                 for r in map(json.loads, f)))
        except sqlite3.Error as ex:
            raise UploadError(str(ex))
        finally:
            db.close()
