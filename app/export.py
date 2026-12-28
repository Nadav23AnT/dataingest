"""What goes with the files: the manifest rows, and the SQL for BigQuery, Athena or the local SQLite file."""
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
    ("file_uri", "STRING", "Where the file is now: a gs:// or s3:// address, or a path in the target folder."),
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


def object_name(prefix: str, source_id: str, rel: str) -> str:
    # mirrors the source tree, so a re-run writes to the same place instead of duplicating
    return f"{prefix}raw/{source_id}/{rel}"


def document_row(f: dict, source: dict, run_id: str, place, now: float) -> dict:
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
        "file_uri": place.uri(object_name(place.prefix, source['id'], rel)), "ingested_at": iso(now),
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
         f"CREATE SCHEMA IF NOT EXISTS {ds}`\nOPTIONS (location = '{location}', description = 'Documents ingested by Siftgrove for AI agents.');\n\n"
         f"CREATE TABLE IF NOT EXISTS {ds}.documents` (\n{_columns(DOCUMENT_COLUMNS, True)}\n)\n"
         f"PARTITION BY DATE(ingested_at)\nCLUSTER BY collection_id, source_id\n"
         f"OPTIONS (description = 'One row per ingested document. Files live in Cloud Storage at file_uri.');"),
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
                      f"SELECT d.file_name, c.path_names, d.source_name, d.file_uri\nFROM {ds}.documents` AS d\n"
                      f"JOIN {ds}.collections` AS c USING (collection_id)\nWHERE '{deep['collection_id']}' IN UNNEST(c.path_ids);"))
    steps.append((t("Check after loading"), t("How many documents each root holds, and how many are waiting for OCR."),
                  f"SELECT r.name AS root, COUNT(*) AS documents, COUNTIF(d.needs_ocr) AS needs_ocr\nFROM {ds}.documents` AS d\n"
                  f"JOIN {ds}.collections` AS c USING (collection_id)\nJOIN {ds}.collections` AS r ON r.collection_id = c.path_ids[OFFSET(0)]\n"
                  f"GROUP BY root\nORDER BY documents DESC;"))
    return [{"title": title, "why": w, "sql": s} for title, w, s in steps]


ATHENA_TYPES = {"STRING": "string", "INT64": "bigint", "BOOL": "boolean", "TIMESTAMP": "timestamp", "ARRAY<STRING>": "array<string>"}


def _examples(collections):
    roots = [c for c in collections if c["level"] == 1 and c["document_count_total"]]
    return next((c for c in collections if c["level"] > 1 and c["document_count_total"]), roots[0] if roots else None)


def athena_steps(database: str, run_id: str, manifest_uri: str, tables_uri: str, collections: list) -> list:
    """The same tables for Amazon Athena, which runs one statement at a time. Documents is an Iceberg table, so rows can be updated."""
    run = "".join(ch if ch.isalnum() else "_" for ch in run_id).lower()
    note = lambda d: d.replace("'", "").replace(";", ",")

    def stage(table, cols):
        # the timestamps are ISO text in the manifest and become real timestamps in the merge
        body = ",\n".join(f"  `{c}` {'string' if k == 'TIMESTAMP' else ATHENA_TYPES[k]}" for c, k, _ in cols)
        return (f"CREATE EXTERNAL TABLE IF NOT EXISTS `{database}`.`{table}_{run}` (\n{body}\n)\n"
                f"ROW FORMAT SERDE 'org.openx.data.jsonserde.JsonSerDe'\nLOCATION '{manifest_uri}'")
    names = [c for c, _, _ in DOCUMENT_COLUMNS]
    picked = ",\n    ".join(f"CAST(from_iso8601_timestamp({c}) AS timestamp(6)) AS {c}" if k == "TIMESTAMP" else c for c, k, _ in DOCUMENT_COLUMNS)
    columns = ",\n".join(f"  `{c}` {ATHENA_TYPES[k]} COMMENT '{note(d)}'" for c, k, d in DOCUMENT_COLUMNS)
    updates = ",\n    ".join(f"{c} = s.{c}" for c in names if c != "document_id")
    steps = [
        (t("Database (once)"), t("Creates the database in the AWS Glue Data Catalog. In Athena, run each step by itself."),
         f"CREATE DATABASE IF NOT EXISTS `{database}`"),
        (t("Documents table (once)"), t("An Iceberg table, so later runs can update rows. Every column has a comment, so an AI agent understands the table without further explanation."),
         f"CREATE TABLE IF NOT EXISTS `{database}`.`documents` (\n{columns}\n)\nPARTITIONED BY (day(ingested_at))\n"
         f"LOCATION '{tables_uri}documents/'\nTBLPROPERTIES ('table_type' = 'ICEBERG')"),
        (t("Read this run's manifest"), t("Points a table at the manifest files of this run. Nothing is copied."), stage("stage_documents", DOCUMENT_COLUMNS)),
        (t("Load this run"), t("Merges the run by document_id. Running it again creates no duplicates: an existing file is updated, a new one is added."),
         f"MERGE INTO {database}.documents AS t\nUSING (\n  SELECT\n    {picked}\n  FROM {database}.stage_documents_{run}\n"
         f"  WHERE \"$path\" LIKE '%/documents-%'\n) AS s\nON t.document_id = s.document_id\n"
         f"WHEN MATCHED THEN UPDATE SET\n    {updates}\n"
         f"WHEN NOT MATCHED THEN INSERT ({', '.join(names)})\nVALUES ({', '.join('s.' + c for c in names)})"),
        (t("Read this run's topics"), t("The whole forest: every node has a parent, a level and a full path."), stage("stage_collections", COLLECTION_COLUMNS)),
        (t("Topics view"), t("Always shows the forest of the last run you loaded, with ids that stay stable between runs."),
         f"CREATE OR REPLACE VIEW {database}.collections AS\nSELECT *\nFROM {database}.stage_collections_{run}\nWHERE \"$path\" LIKE '%/collections.jsonl'"),
    ]
    deep = _examples(collections)
    if deep:
        steps.append((t("A whole branch in one query"), t("Example for \"{path}\": one condition on the path returns the branch and everything below it.", path=deep["path_names"]),
                      f"SELECT d.file_name, c.path_names, d.source_name, d.file_uri\nFROM {database}.documents AS d\n"
                      f"JOIN {database}.collections AS c ON c.collection_id = d.collection_id\nWHERE contains(c.path_ids, '{deep['collection_id']}')"))
    steps.append((t("Check after loading"), t("How many documents each root holds, and how many are waiting for OCR."),
                  f"SELECT r.name AS root, count(*) AS documents, count_if(d.needs_ocr) AS needs_ocr\nFROM {database}.documents AS d\n"
                  f"JOIN {database}.collections AS c ON c.collection_id = d.collection_id\n"
                  f"JOIN {database}.collections AS r ON r.collection_id = element_at(c.path_ids, 1)\nGROUP BY r.name\nORDER BY documents DESC"))
    return [{"title": a, "why": b, "sql": c} for a, b, c in steps]


def sqlite_steps(collections: list) -> list:
    """The tables are already filled. These are queries to start from."""
    steps = [(t("Documents in each topic"), t("How many documents each root holds, and how many are waiting for OCR."),
              "SELECT r.name AS root, COUNT(*) AS documents, SUM(d.needs_ocr) AS needs_ocr\nFROM documents AS d\n"
              "JOIN collections AS c USING (collection_id)\nJOIN collections AS r ON r.collection_id = json_extract(c.path_ids, '$[0]')\n"
              "GROUP BY r.name\nORDER BY documents DESC;")]
    deep = _examples(collections)
    if deep:
        steps.append((t("A whole branch in one query"), t("Example for \"{path}\": one condition on the path returns the branch and everything below it.", path=deep["path_names"]),
                      "SELECT d.file_name, c.path_names, d.source_name, d.file_uri\nFROM documents AS d\nJOIN collections AS c USING (collection_id)\n"
                      f"WHERE EXISTS (SELECT 1 FROM json_each(c.path_ids) WHERE value = '{deep['collection_id']}');"))
    return [{"title": a, "why": b, "sql": c} for a, b, c in steps]


def steps_for(delivery: dict, cfg: dict, run_id: str) -> list:
    kind, name = delivery.get("target", "google"), cfg["bq_dataset"]
    if kind == "aws":
        return athena_steps(name, run_id, delivery["manifest"], delivery["bucket"] + "tables/", delivery["collections"])
    if kind == "local":
        return sqlite_steps(delivery["collections"])
    return sql_steps(cfg["project"] or "[PROJECT]", name, cfg["location"] or "[LOCATION]", delivery["manifest"], delivery["raw"], delivery["collections"])
