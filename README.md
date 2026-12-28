<p align="center">
  <img src="docs/images/banner.png" alt="DataIngest: from a messy file share to a clean knowledge base for AI agents" width="100%">
</p>

<h1 align="center">DataIngest</h1>

<p align="center">
  <strong>Turn a messy file share into a clean, queryable knowledge base for AI agents.</strong>
</p>

<p align="center">
  DataIngest scans drives and network shares, filters out the junk locally, uses AI only on the files that rules cannot decide,<br>
  organizes what is left into a topic forest, uploads it to Google Cloud Storage, and hands you the BigQuery SQL to query it.
</p>

<p align="center">
  <a href="https://github.com/Nadav23AnT/dataingest/actions/workflows/build.yml"><img src="https://github.com/Nadav23AnT/dataingest/actions/workflows/build.yml/badge.svg" alt="build"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="license: MIT"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-blue" alt="python 3.11+">
  <img src="https://img.shields.io/badge/platforms-Windows%20%7C%20Linux-lightgrey" alt="platforms">
</p>

<p align="center">
  <a href="https://github.com/Nadav23AnT/dataingest/releases/latest">Download</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#google-cloud-setup">Google Cloud setup</a> ·
  <a href="#bigquery">BigQuery</a>
</p>

<p align="center">
  <img src="docs/demo.gif" alt="DataIngest demo" width="100%">
</p>

<p align="center">
  <a href="docs/demo.mp4">Watch the full demo video (MP4)</a>
</p>

> **Status: early release (0.1.0).** The whole flow is covered by automated tests and has been run end to end against a simulated model and simulated storage. It has **not** yet been validated against live Vertex AI, Cloud Storage and BigQuery. Treat the first real run as a pilot: start with a small folder. The interface is in Hebrew (right to left).

<h2 align="center">Contents</h2>

- [Why](#why)
- [How it works](#how-it-works)
- [Screenshots](#screenshots)
- [Install](#install)
- [Quick start](#quick-start)
- [Google Cloud setup](#google-cloud-setup)
- [What ends up in the bucket](#what-ends-up-in-the-bucket)
- [BigQuery](#bigquery)
- [Settings](#settings)
- [Privacy and safety](#privacy-and-safety)
- [Limitations and roadmap](#limitations-and-roadmap)
- [Development](#development)
- [License](#license)

<h2 align="center">Why</h2>

Shared drives are full of duplicates, old versions, drafts, temp files and broken scans. Feeding all of it to AI agents makes them slower, more expensive and less accurate. Sending every file to a model to decide what is worth keeping is expensive too.

DataIngest is built around one idea: **decide as much as possible for free, and spend tokens only where they change the answer.**

<h2 align="center">How it works</h2>

```mermaid
flowchart LR
    A[Sources<br/>drives, shares] --> B[Local rules<br/>no tokens]
    B --> C[Local text check<br/>versions, drafts]
    C --> D[AI, cheap model<br/>short summary only]
    D -->|unsure| E[AI, stronger model]
    D --> F[Topic forest]
    E --> F
    E -->|still unsure| G[Your review queue]
    G --> F
    F --> H[Cloud Storage<br/>+ manifest]
    H --> I[BigQuery SQL]
```

| Stage | What happens | Cost |
|---|---|---|
| **Scan** | Metadata only. Files are not opened. System folders and links are skipped and recorded. | none |
| **Local rules** | Temp and system files, unselected types, empty files, exact duplicates (SHA-256). | none |
| **Content and versions** | Local text extraction (PDF, Word, Excel, PowerPoint, text, `.eml`). Old versions and drafts by name. Password-protected, scanned and corrupt files are flagged. | local CPU |
| **AI classification** | A short card per file (name, folder, date, first 600 characters), 30 files per call. The cheap model answers first; only its unsure answers go to the stronger model with more text. Answers are cached. | tokens |
| **Review queue** | Whatever is still undecided comes to you, grouped by reason. Decide per file, per group or per folder, and folder decisions are remembered. | your time |
| **Topic forest** | Kept files are placed in a forest of subject areas. A branch splits into sub-topics only when it is large enough, so depth follows the data. Node ids are stable across runs. | a few calls |
| **Upload and handoff** | Files go to Cloud Storage mirroring the source tree, with a manifest. You get the BigQuery SQL, ready to copy. | storage |

**Nothing falls through.** At every moment, the number of scanned files equals kept + excluded + waiting for you + failed, and the screen shows it.

<h2 align="center">Screenshots</h2>

| Setup: what each filtering level does | Sorting, with no tokens spent |
|---|---|
| ![Setup](docs/images/setup.png) | ![Sorting](docs/images/sorting.png) |

| AI classification through two models | The topic forest |
|---|---|
| ![AI stage](docs/images/ai.png) | ![Topic forest](docs/images/forest.png) |

| Handoff: topics, bucket layout and BigQuery SQL |
|---|
| ![Handoff](docs/images/handoff.png) |

<h2 align="center">Install</h2>

### Download

Prebuilt single-file binaries are attached to each release:

- **Windows:** [DataIngest-windows-x64.exe](https://github.com/Nadav23AnT/dataingest/releases/latest/download/DataIngest-windows-x64.exe)
- **Linux:** [DataIngest-linux-x64](https://github.com/Nadav23AnT/dataingest/releases/latest/download/DataIngest-linux-x64)

[All releases](https://github.com/Nadav23AnT/dataingest/releases)

On Windows, double-click the file. The binary is not code-signed, so SmartScreen will warn on first launch.

On Linux:

```bash
chmod +x DataIngest-linux-x64
./DataIngest-linux-x64
```

If no desktop toolkit is available (for example on a server), DataIngest opens in your browser instead. You can force that with `--browser`.

### From source

Requires Python 3.11 or newer.

**Windows (PowerShell):**

```powershell
git clone https://github.com/Nadav23AnT/dataingest.git
cd dataingest
.\run.bat
```

**Linux or macOS:**

```bash
git clone https://github.com/Nadav23AnT/dataingest.git
cd dataingest
./run.sh
```

The first run creates a virtual environment and installs the dependencies. Add `--browser` to use a browser tab instead of a desktop window.

For a native window on Linux, install a toolkit for [pywebview](https://pywebview.flowrl.com/guide/installation.html), for example `pip install "pywebview[qt]"` inside `.venv`.

### Build a single file yourself

```powershell
.\build.bat          # Windows  ->  dist\DataIngest.exe
```

```bash
./build.sh           # Linux    ->  dist/DataIngest
```

<h2 align="center">Quick start</h2>

1. **Add sources.** A folder, a mapped drive or a UNC path such as `\\server\share`. Sources are saved, and one run can cover several.
2. **Choose file types and a filtering level.** The table on screen shows what each level drops by itself, what it asks you about and what it keeps.
3. **Sort.** Local rules run first. This already works with no cloud account at all.
4. **Classify with AI.** One click, after you see how many files are left and an estimate of the tokens.
5. **Approve the structure** if this run added new branches to the topic forest. You can rename, merge and move branches first.
6. **Clear the review queue.** `A` approves, `X` excludes, arrow keys move.
7. **Upload,** then copy the SQL from the handoff screen into BigQuery.

Steps 4 to 7 need Google Cloud. Steps 1 to 3 do not.

<h2 align="center">Google Cloud setup</h2>

DataIngest uses [Application Default Credentials](https://cloud.google.com/docs/authentication/provide-credentials-adc). There is no API key to paste and nothing secret inside the binary.

```bash
gcloud auth application-default login
```

A service account works too, either attached to the machine or through impersonation.

The identity needs:

| Service | Role | Used for |
|---|---|---|
| Vertex AI | `roles/aiplatform.user` | classification and the topic forest |
| Cloud Storage | `roles/storage.objectAdmin` on the target bucket | upload and manifest |
| BigQuery | whatever your team uses to run SQL | you run the queries yourself |

Then open **Connection and target** in the app, fill in the project, region, bucket and model names, and press **Check connection and models**. The check shows who you are signed in as and which models answer in your project and region.

Model availability differs by region, and model names change over time. The defaults are a starting point: use the check to see what your region serves, and put those names in.

Behind an SSL-inspecting proxy, DataIngest uses the operating system's certificate store.

<h2 align="center">What ends up in the bucket</h2>

```
gs://your-bucket/prefix/
  raw/
    <source_id>/<path as it was at the source>
  manifest/
    run_id=<timestamp>/
      documents.jsonl      one row per uploaded file
      collections.jsonl    one row per topic node
```

Files are laid out by source, not by topic. Topics live in the tables, so reorganizing the forest never moves a file, and a re-run writes to the same object names instead of duplicating.

<h2 align="center">BigQuery</h2>

The handoff screen generates the SQL from a fixed template and the run's data. It is not written by a model.

- **One `documents` table,** partitioned by ingestion day and clustered by topic and source.
- **Stable `document_id`** (hash of source id and relative path). Loading is a `MERGE`, so re-running updates rows instead of duplicating them.
- **A hierarchical `collections` table:** every node has a parent, a level and its full path.
- **A view per root only.** Any inner branch is one condition on the path.
- **A description on every column and view,** so an agent can understand the schema from the schema.

Everything under a branch, at any depth:

```sql
SELECT d.file_name, c.path_names, d.source_name, d.gcs_uri
FROM `project.ingest.documents` AS d
JOIN `project.ingest.collections` AS c USING (collection_id)
WHERE 'procurement_tenders' IN UNNEST(c.path_ids);
```

<details>
<summary>Columns of <code>documents</code></summary>

| Column | Type | Meaning |
|---|---|---|
| `document_id` | STRING | Stable id: hash of source id and relative path |
| `run_id` | STRING | Run that last wrote the row |
| `source_id`, `source_name` | STRING | Where the file came from |
| `original_path`, `relative_path`, `file_name`, `extension` | STRING | Location and name at the source |
| `size_bytes` | INT64 | File size |
| `modified_at` | TIMESTAMP | Last modified at the source |
| `sha256` | STRING | Content hash when computed |
| `doc_type`, `topic`, `subtopic` | STRING | Labels given by the AI |
| `collection_id` | STRING | Topic node. Joins to `collections` |
| `decided_by` | STRING | `local`, `ai` or `user` |
| `needs_ocr` | BOOL | No extractable text |
| `gcs_uri` | STRING | Where the file is in Cloud Storage |
| `ingested_at` | TIMESTAMP | Upload time |

</details>

<details>
<summary>Columns of <code>collections</code></summary>

| Column | Type | Meaning |
|---|---|---|
| `collection_id` | STRING | Stable node id, never reused for another subject |
| `parent_id` | STRING | Null for a root |
| `level` | INT64 | 1 is a root |
| `path_ids` | ARRAY&lt;STRING&gt; | Ids from the root down to the node |
| `path_names` | STRING | Names from the root down, separated by ` > ` |
| `name`, `description` | STRING | Human-readable |
| `document_count` | INT64 | Directly on the node |
| `document_count_total` | INT64 | Including everything below |
| `taxonomy_version` | INT64 | Version of the forest |

</details>

<h2 align="center">Settings</h2>

Settings are saved per user (`%LOCALAPPDATA%\drive-ingest-tool` on Windows, `~/.local/share/drive-ingest-tool` on Linux).

| Setting | Default | Meaning |
|---|---|---|
| `project`, `location` | empty | Google Cloud project and region |
| `bucket` | empty | Target, as `gs://bucket/prefix` |
| `bq_dataset` | `ingest` | Dataset name used in the generated SQL |
| `model_fast` | a Flash-Lite model | First pass over every undecided file |
| `model_strong` | a Flash model | Second opinion, and the topic forest |
| `split_ratio` | `0.02` | A branch splits when it holds more than this share of the run... |
| `split_min` | `200` | ...and at least this many documents |
| `max_depth` | `4` | Deepest level of the forest |

<h2 align="center">Privacy and safety</h2>

- **Read-only on the sources.** DataIngest never deletes, moves or modifies a scanned file. "Excluded" means "not uploaded", with the reason recorded.
- **What the AI sees:** the file name, its last few folder names, type, size, month of modification, and the first 600 characters of text (2,500 for a second opinion). Not the file.
- **Where it goes:** to Vertex AI in your own project and region. No other service is contacted.
- **Local only:** the app's API listens on `127.0.0.1` and requires a token that changes on every launch.
- **Credentials:** none are stored by the app. It uses the Google Cloud identity already on the machine.
- **Cloud-only files** (OneDrive placeholders) are never downloaded during sorting. They go to the review queue.

You are responsible for having the right to process the files you point it at.

<h2 align="center">Limitations and roadmap</h2>

Known limits today:

- Not yet validated against live Vertex AI, Cloud Storage and BigQuery.
- Upload is sequential. Very large runs will be slow.
- No OCR. Scanned files are flagged (`needs_ocr`) for processing in the cloud.
- Legacy Office formats (`.doc`, `.xls`, `.ppt`) and `.msg` pass through without a content check.
- The interface is Hebrew only.
- Binaries are not code-signed.

Planned:

- Parallel and resumable upload
- Exchange mailboxes and existing buckets as sources
- Folder-level AI decisions for very large runs
- English interface

<h2 align="center">Development</h2>

```bash
./run.sh --browser                           # Windows: .\run.bat --browser
.venv/bin/python -m pip install pytest       # Windows: .venv\Scripts\python
.venv/bin/python -m pytest -q tests
```

| Path | What is in it |
|---|---|
| `app/scanner.py` | The run: scan, rules, AI, forest, upload |
| `app/rules.py`, `app/extract.py`, `app/versions.py` | The local layers |
| `app/ai.py` | Vertex AI over REST, prompts, cache |
| `app/collections.py` | The topic forest and its saved taxonomy |
| `app/export.py` | Manifest rows and BigQuery SQL |
| `app/upload.py` | Cloud Storage upload |
| `app/server.py`, `app/main.py` | Local API and the desktop window |
| `app/static/` | The interface (plain HTML, CSS and JavaScript, no build step) |

See [CONTRIBUTING.md](CONTRIBUTING.md).

<h2 align="center">License</h2>

[MIT](LICENSE). The bundled IBM Plex Sans Hebrew font is under the [SIL Open Font License](app/static/fonts/OFL-IBMPlexSansHebrew.txt).

Built by Nadav Chen. [LinkedIn](https://www.linkedin.com/in/nadavchen97) · [GitHub](https://github.com/Nadav23AnT)
