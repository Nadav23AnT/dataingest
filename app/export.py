"""What leaves the machine besides the files: the manifest rows and the BigQuery SQL."""
import hashlib
import json
import os
import time

from .i18n import t

IMAGE_EXTS = {".tif", ".tiff", ".jpg", ".jpeg", ".png"}

# column, BigQuery type, description. Descriptions are what an AI agent reads to understand the table.
DOCUMENT_COLUMNS = [
    ("document_id", "STRING", "Stable id of the document: hash of source id and relative path. Same file, same id, across runs."),
    ("run_id", "STRING", "Id of the ingest run that last wrote this row."),
    ("source_id", "STRING", "Id of the scanned source (drive, share or mailbox)."),
    ("source_name", "STRING", "Human name of the source."),
    ("original_path", "STRING", "Full path of the file where it was found."),
    ("relative_path", "STRING", "Path inside the source, with forward slashes."),
    ("file_name", "STRING", "File name with extension."),
    ("extension", "STRING", "Lower-case extension including the dot."),
    ("size_bytes", "INT64", "File size in bytes."),
    ("modified_at", "TIMESTAMP", "Last modification time of the file at the source."),
    ("sha256", "STRING", "Content hash when it was computed, otherwise null."),
    ("doc_type", "STRING", "Kind of document, as classified by the AI (for example: procedure, minutes, report)."),
    ("topic", "STRING", "Broad subject label given by the AI."),
    ("subtopic", "STRING", "Specific subject label given by the AI."),
    ("collection_id", "STRING", "Topic node the document sits on. Joins to collections.collection_id; use collections.path_ids to select a whole branch."),
    ("decided_by", "STRING", "Who decided to keep the document: local (rules), ai, or user."),
    ("needs_ocr", "BOOL", "True when the file has no extractable text and should go through OCR."),
    ("gcs_uri", "STRING", "Location of the file in Cloud Storage. Joins to the object table's uri."),
    ("ingested_at", "TIMESTAMP", "When the file was uploaded."),
]
COLLECTION_COLUMNS = [
    ("collection_id", "STRING", "Stable id of the topic node. Never reused for a different subject."),
    ("parent_id", "STRING", "Id of the parent node, null for a root."),
    ("level", "INT64", "Depth in the forest: 1 is a root."),
    ("path_ids", "ARRAY<STRING>", "Ids from the root down to this node. To select a branch: 'id' IN UNNEST(path_ids)."),
    ("path_names", "STRING", "Names from the root down to this node, separated by ' > '."),
    ("name", "STRING", "Name of the node."),
    ("description", "STRING", "One sentence on what the node holds."),
    ("document_count", "INT64", "Documents sitting directly on this node."),
    ("document_count_total", "INT64", "Documents on this node and on everything below it."),
    ("taxonomy_version", "INT64", "Version of the topic forest when the row was written."),
]


def iso(ts) -> str | None:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts)) if ts else None


def relative(path: str, root: str) -> str:
    return os.path.relpath(path, root).replace("\\", "/")


def document_id(source_id: str, rel: str) -> str:
    return hashlib.sha256(f"{source_id}/{rel}".encode("utf-8")).hexdigest()[:32]


def split_bucket(uri: str):
    """gs://bucket/prefix -> (bucket, 'prefix/' or '')"""
    rest = uri[len("gs://"):].strip("/")
    bucket, _, prefix = rest.partition("/")
    return bucket, (prefix + "/") if prefix else ""


def object_name(prefix: str, source_id: str, rel: str) -> str:
    # mirrors the source tree, so a re-run writes to the same place instead of duplicating
    return f"{prefix}raw/{source_id}/{rel}"


def document_row(f: dict, source: dict, run_id: str, bucket_uri: str, now: float) -> dict:
    bucket, prefix = split_bucket(bucket_uri)
    rel = relative(f["path"], source["path"])
    decided = "user" if f["approved"] else "ai" if f["ai_decision"] == "keep" else "local"
    return {
        "document_id": document_id(source["id"], rel), "run_id": run_id,
        "source_id": source["id"], "source_name": source["name"],
        "original_path": f["path"], "relative_path": rel, "file_name": f["name"], "extension": f["ext"],
        "size_bytes": f["size"], "modified_at": iso(f["mtime"]), "sha256": f["sha256"],
        "doc_type": f["doc_type"], "topic": f["topic"], "subtopic": f["subtopic"], "collection_id": f["collection_id"],
        "decided_by": decided,
        "needs_ocr": bool(f["no_text"] and (f["ext"] == ".pdf" or f["ext"] in IMAGE_EXTS)),
        "gcs_uri": f"gs://{bucket}/{object_name(prefix, source['id'], rel)}", "ingested_at": iso(now),
    }


def jsonl(rows) -> str:
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)


def _columns(cols, with_desc: bool) -> str:
    out = []
    for name, typ, desc in cols:
        d = f" OPTIONS (description = '{desc.replace(chr(39), '')}')" if with_desc else ""
        out.append(f"  {name} {typ}{d}")
    return ",\n".join(out)


def sql_steps(project: str, dataset: str, location: str, manifest_uri: str, raw_uri: str, collections: list) -> list:
    """The queries, in the order to run them. Built from a fixed template, not written by a model."""
    ds = f"`{project}.{dataset}"
    updates = ",\n    ".join(f"{c} = S.{c}" for c, _, _ in DOCUMENT_COLUMNS if c != "document_id")
    steps = [
        (t("Dataset and documents table (once)"), t("Creates the dataset and the documents table, partitioned by upload day and clustered by topic and source. Every column has a description, so an AI agent understands the table without further explanation."),
         f"CREATE SCHEMA IF NOT EXISTS {ds}`\nOPTIONS (location = '{location}', description = 'Documents ingested by DataIngest for AI agents.');\n\n"
         f"CREATE TABLE IF NOT EXISTS {ds}.documents` (\n{_columns(DOCUMENT_COLUMNS, True)}\n)\n"
         f"PARTITION BY DATE(ingested_at)\nCLUSTER BY collection_id, source_id\n"
         f"OPTIONS (description = 'One row per ingested document. Files live in Cloud Storage at gcs_uri.');"),
        (t("Load this run"), t("Loads the manifest into a staging table and merges it by document_id. Running it again creates no duplicates: an existing file is updated, a new one is added."),
         f"LOAD DATA OVERWRITE {ds}.stage_documents` (\n{_columns(DOCUMENT_COLUMNS, False)}\n)\n"
         f"FROM FILES (format = 'JSON', uris = ['{manifest_uri}documents-*.jsonl']);\n\n"
         f"MERGE {ds}.documents` AS T\nUSING {ds}.stage_documents` AS S\nON T.document_id = S.document_id\n"
         f"WHEN MATCHED THEN UPDATE SET\n    {updates}\nWHEN NOT MATCHED THEN INSERT ROW;"),
        (t("Topics table"), t("The whole forest: every node has a parent, a level and a full path. Replaced on every run, with ids that stay stable between runs."),
         f"LOAD DATA OVERWRITE {ds}.collections` (\n{_columns(COLLECTION_COLUMNS, False)}\n)\n"
         f"FROM FILES (format = 'JSON', uris = ['{manifest_uri}collections.jsonl']);"),
        (t("Object table over the files (optional)"), t("Gives BigQuery access to the files themselves, for work such as OCR. Needs a connection that already exists in the region."),
         f"CREATE OR REPLACE EXTERNAL TABLE {ds}.files`\nWITH CONNECTION `{location}.[CONNECTION]`\n"
         f"OPTIONS (object_metadata = 'SIMPLE', uris = ['{raw_uri}*']);"),
    ]
    roots = [c for c in collections if c["level"] == 1 and c["document_count_total"]]
    views = []
    for c in roots:
        desc = (c["name"] + ". " + c["description"]).replace("'", "")
        views.append(f"CREATE OR REPLACE VIEW {ds}.t_{c['collection_id']}`\nOPTIONS (description = '{desc}') AS\n"
                     f"SELECT d.*, c.path_names\nFROM {ds}.documents` AS d\nJOIN {ds}.collections` AS c USING (collection_id)\n"
                     f"WHERE '{c['collection_id']}' IN UNNEST(c.path_ids);")
    if views:
        steps.append((t("A view for each root"), t("Only roots get a view, not every node. It includes everything below the root at any depth, and follows by itself when a branch splits."),
                      "\n\n".join(views)))
    deep = next((c for c in collections if c["level"] > 1 and c["document_count_total"]), roots[0] if roots else None)
    if deep:
        steps.append((t("A whole branch in one query"), t("Example for \"{path}\": one condition on the path returns the branch and everything below it.", path=deep["path_names"]),
                      f"SELECT d.file_name, c.path_names, d.source_name, d.gcs_uri\nFROM {ds}.documents` AS d\n"
                      f"JOIN {ds}.collections` AS c USING (collection_id)\nWHERE '{deep['collection_id']}' IN UNNEST(c.path_ids);"))
    steps.append((t("Check after loading"), t("How many documents each root holds, and how many are waiting for OCR."),
                  f"SELECT r.name AS root, COUNT(*) AS documents, COUNTIF(d.needs_ocr) AS needs_ocr\nFROM {ds}.documents` AS d\n"
                  f"JOIN {ds}.collections` AS c USING (collection_id)\nJOIN {ds}.collections` AS r ON r.collection_id = c.path_ids[OFFSET(0)]\n"
                  f"GROUP BY root\nORDER BY documents DESC;"))
    return [{"title": title, "why": w, "sql": s} for title, w, s in steps]
