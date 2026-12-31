<p align="center">
  <img src="docs/images/banner.png" alt="Siftgrove. Scattered files in, structured SQL data out." width="100%">
</p>

<h1 align="center">Siftgrove</h1>

<p align="center">
  <strong>Turn scattered files into structured data you can query with SQL.</strong>
</p>

<p align="center">
  Siftgrove collects documents from drives and network shares, drops the junk, and turns every file worth keeping<br>
  into a row in BigQuery, Athena or SQLite: its type, topic, source, dates and a link to the file, ready for people and AI agents.
</p>

<p align="center">
  <a href="https://github.com/Nadav23AnT/siftgrove/actions/workflows/build.yml"><img src="https://github.com/Nadav23AnT/siftgrove/actions/workflows/build.yml/badge.svg" alt="build"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache_2.0-blue.svg" alt="license: Apache 2.0"></a>
  <img src="https://img.shields.io/badge/status-not_production_ready-C2341D.svg" alt="status: not production ready">
  <img src="https://img.shields.io/badge/python-3.11%2B-blue" alt="python 3.11+">
  <img src="https://img.shields.io/badge/platforms-Windows%20%7C%20Linux-lightgrey" alt="platforms">
</p>

> [!WARNING]
> **Not ready for production (0.6.0).** Siftgrove is an early version under active development. It is covered by automated tests and has run end to end only against a simulated model and simulated storage, **not** yet against live AI providers, cloud storage, BigQuery and Athena. Try it on a small folder of copies, and do not rely on it for important data.

<p align="center">
  <a href="https://github.com/Nadav23AnT/siftgrove/releases/latest/download/Siftgrove-windows-x64.exe"><img src="https://img.shields.io/badge/Download_for-Windows-1F3FE0?style=for-the-badge" alt="Download for Windows" height="40"></a>
  &nbsp;
  <a href="https://github.com/Nadav23AnT/siftgrove/releases/latest/download/Siftgrove-linux-x64"><img src="https://img.shields.io/badge/Download_for-Linux-0E1826?style=for-the-badge" alt="Download for Linux" height="40"></a>
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#connect-your-ai-and-your-target">AI and clouds</a> ·
  <a href="#built-for-millions-of-files">Scale</a> ·
  <a href="#the-sql-tables">SQL tables</a> ·
  <a href="#contributing">Contribute</a>
</p>

<p align="center">
  <img src="docs/images/how-it-works.png" alt="The flow: files from drives and shares pass free local rules, then a cheap AI model, then a stronger one only for unsure files. What is left is placed in a topic forest and saved to the target, and every file becomes a row in a SQL table. Undecided files go to you, and excluded files keep a recorded reason." width="100%">
</p>

<p align="center">
  <img src="docs/demo.gif" alt="Siftgrove demo" width="100%">
</p>

<p align="center">
  <a href="docs/demo.mp4">Watch the full demo video (MP4)</a>
</p>

> **License: open source under [Apache 2.0](#license).**


<h2 align="center">Contents</h2>

- [What you get](#what-you-get)
- [Why](#why)
- [How it works](#how-it-works)
- [Screenshots](#screenshots)
- [Install](#install)
- [Quick start](#quick-start)
- [Connect your AI and your target](#connect-your-ai-and-your-target)
- [Built for millions of files](#built-for-millions-of-files)
- [Languages](#languages)
- [What ends up in the target](#what-ends-up-in-the-target)
- [The SQL tables](#the-sql-tables)
- [Settings](#settings)
- [Privacy and safety](#privacy-and-safety)
- [Limitations](#limitations)
- [Contributing](#contributing)
- [Development](#development)
- [License](#license)

<h2 align="center">What you get</h2>

Before: thousands of files across drives, shares and archives, and nobody can answer "which supplier agreements do we have, and where?"

After: one table with a row for every document.

| file_name | doc_type | topic | source_name | modified_at | file_uri |
|---|---|---|---|---|---|
| Tender 014.docx | tender | Purchasing | Shared drive | 2026-03-08 | gs://... |
| Supplier agreement 052.pdf | agreement | Purchasing | Archive | 2025-11-03 | gs://... |
| Budget plan 031.xlsx | plan | Finance | Shared drive | 2026-05-14 | gs://... |

So the question becomes a query, for you or for an AI agent:

```sql
SELECT file_name, source_name, modified_at, file_uri
FROM `project.ingest.documents`
WHERE doc_type = 'agreement'
ORDER BY modified_at DESC;
```

**Where the table lives:** BigQuery, Amazon Athena, or a SQLite file on your own computer. The manifest behind it is plain JSON Lines, so other databases can load it too. [Microsoft Fabric](https://github.com/Nadav23AnT/siftgrove/issues/2) is planned.

**What a row holds:** facts about the document and a link to it. The text inside the document, and values such as amounts or contract dates, are not extracted into columns yet.

<h2 align="center">Why</h2>

Shared drives are full of duplicates, old versions, drafts, temp files and broken scans. Feeding all of it to AI agents makes them slower, more expensive and less accurate. Sending every file to a model to decide what is worth keeping is expensive too.

Siftgrove is built around one idea: **decide as much as possible for free, and spend tokens only where they change the answer.**

<h2 align="center">How it works</h2>

| Stage | What happens | Cost |
|---|---|---|
| **Scan** | Metadata only. Files are not opened. System folders and links are skipped and recorded. | none |
| **Local rules** | Temp and system files, unselected types, empty files, exact duplicates (SHA-256). | none |
| **Content and versions** | Text extraction on this machine (PDF, Word, RTF, Excel, PowerPoint, text, `.eml`). Old versions and drafts by name. Password-protected, scanned and corrupt files are flagged. | local CPU |
| **AI classification** | A short card per file (name, folder, date, first 600 characters), 30 files per call. The cheap model answers first; only its unsure answers go to the stronger model with more text. Answers are cached. | tokens |
| **Review queue** | Whatever is still undecided comes to you, grouped by reason. Decide per file, per group or per folder, and folder decisions are remembered. | your time |
| **Topic forest** | Kept files are placed in a forest of subject areas. A branch splits into sub-topics only when it is large enough, so depth follows the data. Node ids are stable across runs. | a few calls |
| **Save and handoff** | Files go to your bucket or folder, mirroring the source tree, with a manifest. You get the SQL for BigQuery or Athena, or a filled SQLite database. | storage |

**Nothing falls through.** At every moment, the number of scanned files equals kept + excluded + waiting for you + failed, and the screen shows it.

<h2 align="center">Screenshots</h2>

| Setup: what each filtering level does | Sorting, with no tokens spent |
|---|---|
| ![Setup](docs/images/setup.png) | ![Sorting](docs/images/sorting.png) |

| AI classification through two models | The topic forest |
|---|---|
| ![AI stage](docs/images/ai.png) | ![Topic forest](docs/images/forest.png) |

| Handoff: topics, folder layout and the SQL |
|---|
| ![Handoff](docs/images/handoff.png) |

| Choosing a model for each stage | The review queue |
|---|---|
| ![Google sign-in and models](docs/images/models.png) | ![Review queue](docs/images/review.png) |

<h2 align="center">Install</h2>

### Download

Each link starts the download of the latest single-file build:

- **Windows:** [Siftgrove-windows-x64.exe](https://github.com/Nadav23AnT/siftgrove/releases/latest/download/Siftgrove-windows-x64.exe)
- **Linux:** [Siftgrove-linux-x64](https://github.com/Nadav23AnT/siftgrove/releases/latest/download/Siftgrove-linux-x64)

Every build is started on its own system in CI and has to pass a self-test (`--selftest`) before it is published. [All releases](https://github.com/Nadav23AnT/siftgrove/releases)

On Windows, double-click the file. The binary is not code-signed, so SmartScreen will warn on first launch.

On Linux:

```bash
chmod +x Siftgrove-linux-x64
./Siftgrove-linux-x64
```

If no desktop toolkit is available (for example on a server), Siftgrove opens in your browser instead. You can force that with `--browser`.

### From source

Requires Python 3.11 or newer.

**Windows (PowerShell):**

```powershell
git clone https://github.com/Nadav23AnT/siftgrove.git
cd siftgrove
.\run.bat
```

**Linux or macOS:**

```bash
git clone https://github.com/Nadav23AnT/siftgrove.git
cd siftgrove
./run.sh
```

The first run creates a virtual environment and installs the dependencies. Add `--browser` to use a browser tab instead of a desktop window.

For a native window on Linux, install a toolkit for [pywebview](https://pywebview.flowrl.com/guide/installation.html), for example `pip install "pywebview[qt]"` inside `.venv`.

### Build a single file yourself

```powershell
.\build.bat          # Windows  ->  dist\Siftgrove.exe
```

```bash
./build.sh           # Linux    ->  dist/Siftgrove
```

<h2 align="center">Quick start</h2>

1. **Add sources.** A folder, a mapped drive or a UNC path such as `\\server\share`. Sources are saved, and one run can cover several.
2. **Choose file types and a filtering level.** The table on screen shows what each level drops by itself, what it asks you about and what it keeps.
3. **Sort.** Local rules run first. This already works with no cloud account at all.
4. **Connect an AI and choose a target** under **Connection and target**. An API key and a folder are enough.
5. **Classify with AI.** One click, after you see how many files are left and an estimate of the tokens.
6. **Approve the structure** if this run added new branches to the topic forest. You can rename, merge and move branches first.
7. **Clear the review queue.** `A` approves, `X` excludes, arrow keys move.
8. **Save files and table.** With a cloud target, copy the SQL from the handoff screen. With a folder, the table is already filled.

<h2 align="center">Connect your AI and your target</h2>

Two choices on one screen, and **nothing else to install**: no gcloud, no AWS CLI. You see only the fields your choice needs.

![The connection screen](docs/images/connection.png)

**1. Where should the AI run?**

| Choice | What you need | Models |
|---|---|---|
| **OpenRouter** | One API key | Hundreds, with prices beside each |
| **Another API key** | A key from Google AI Studio, Anthropic, OpenAI, DeepSeek or Mistral | That provider's models |
| **A local server** (under "Another API key") | Its address, for example `http://localhost:11434/v1` | Anything behind an OpenAI-compatible API: Ollama, vLLM, LiteLLM |
| **AWS** | Access keys | Text models on Amazon Bedrock |
| **Google Cloud** | A Google Cloud account | Gemini and Claude on Vertex AI |

**2. Where should the files and the table go?**

| Choice | Files | Table |
|---|---|---|
| **This computer** | A folder | A SQLite database, already filled |
| **AWS** | S3 | Athena (Iceberg), SQL generated for you |
| **Google Cloud** | Cloud Storage | BigQuery, SQL generated for you |

The two are independent: OpenRouter with S3, or Bedrock with a local folder, works too.

### Models

When you connect, Siftgrove fetches the list and picks a starting pair that you can change:

- **First pass** sees every undecided file. Choose a cheap one.
- **Second opinion** sees only what the first could not decide, and builds the topic forest.

On Vertex AI and Bedrock the list is longer than what an account may use, so each model gets one tiny call and is marked by whether it answered. With OpenRouter, requests ask to skip hosts that collect data.

### Google Cloud account

Use a service account key file, or a sign-in that already exists on the computer (Application Default Credentials). Builds that include a Google OAuth client also show **Sign in with Google**, which opens Google's own page in your browser. To enable it in your own build, create an OAuth client of type *Desktop app* and set `SIFTGROVE_GOOGLE_CLIENT_ID` and `SIFTGROVE_GOOGLE_CLIENT_SECRET`.

Roles: `roles/aiplatform.user` for Vertex AI, `roles/storage.objectAdmin` on the target bucket, and, when signing in as a user, `roles/serviceusage.serviceUsageConsumer` on the project.

### AWS account

Paste an access key ID and secret, with a session token if the keys are temporary. A whole block copied from the AWS access portal works too. If the computer already has AWS credentials (environment, profile, SSO or an instance role), they are used and nothing has to be typed.

Permissions: `bedrock:InvokeModel`, `bedrock:ListFoundationModels` and `bedrock:ListInferenceProfiles` for the AI, and `s3:PutObject` and `s3:AbortMultipartUpload` on the target bucket.

### Where keys are kept

In the app's own folder, in files only your user can read. They are not encrypted, so on a shared machine prefer environment variables: `OPENROUTER_API_KEY`, `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `DEEPSEEK_API_KEY`, `MISTRAL_API_KEY`, and the standard `AWS_*` ones. Prefer temporary AWS keys.

Behind an SSL-inspecting proxy, Siftgrove uses the operating system's certificate store. The symbols beside the models are ours, not the companies’ logos; to show a provider's own icon, put an SVG or PNG named after its family (for example `gemini.svg`) in `app/static/providers/`.

<h2 align="center">Built for millions of files</h2>

- **Constant memory.** Every step streams from a local SQLite database in pages. Memory follows the number of workers, not the number of files.
- **Parallel where it helps.** Threads for folders, hashing, AI calls and uploads. Separate processes for reading documents, so all CPU cores are used.
- **A bad file cannot take the run down.** Documents are parsed in a child process with a one-minute limit. If a file crashes or hangs its reader, only that reader is replaced and the file goes to your review queue.
- **Adapts to rate limits.** When a provider or the target says it is busy, the number of calls in flight is halved and climbs back as calls succeed.
- **Less reading.** Duplicates are found by size, then by the first and last 64 KB, and only real candidates are read in full.
- **Stop and continue.** Progress is saved as it happens. Close the app after sorting, open it later, and the AI and upload steps continue with the files still waiting.
- **Sharded manifest.** One file per 100,000 documents, loaded with a single wildcard.

Measured with one million small text files on a local disk, on a machine with two CPU cores:

| Step | Time | Peak memory |
|---|---|---|
| Scan, duplicates, versions and text | 3 min 48 s | 51 MB |
| AI step, Siftgrove's own work (simulated model) | 2 min 6 s | 99 MB |
| Upload and manifest, Siftgrove's own work (simulated storage) | 1 min 40 s | 99 MB |

The run database took about 1 GB. Real runs take longer: PDF and Office files are heavier to read, network shares are slower than a local disk, and the AI and upload steps move at the pace of your quota and your line.

<h2 align="center">Languages</h2>

The app opens in English. The selector at the top switches it to **Hebrew, Arabic, Russian or Spanish**, and the layout follows the writing direction. The choice is remembered.

![The setup screen in Hebrew, right to left](docs/images/hebrew.png)

The language of the topic names, document types and reasons written by the AI is a separate setting, **Language for topics and summaries**, because those texts also go into the tables. By default it follows the interface.

A language is one JSON file in `app/static/locales/`. Adding a file adds the language to the selector, and a text that is not translated yet is shown in English. The Arabic, Russian and Spanish translations have not been reviewed by native speakers, so corrections are very welcome.

<h2 align="center">What ends up in the target</h2>

```
gs://your-bucket/prefix/   or   s3://your-bucket/prefix/   or   your folder
  raw/
    <source_id>/<path as it was at the source>
  manifest/
    run_id=<timestamp>/
      documents-00001.jsonl    one row per uploaded file, 100,000 per shard
      collections.jsonl        one row per topic node
  siftgrove.db                 folder target only: the same tables in SQLite
```

Files are laid out by source, not by topic. Topics live in the tables, so reorganizing the forest never moves a file, and a re-run writes to the same object names instead of duplicating.

<h2 align="center">The SQL tables</h2>

The handoff screen generates the SQL from a fixed template and the run's data. It is not written by a model.

- **One `documents` table.** Partitioned by ingestion day in BigQuery and Athena.
- **Stable `document_id`** (hash of source id and relative path). Loading is a `MERGE`, so re-running updates rows instead of duplicating them.
- **A hierarchical `collections` table:** every node has a parent, a level and its full path.
- **A view per root** (BigQuery). Any inner branch is one condition on the path.
- **A description on every column** (BigQuery and Athena), so an agent can understand the schema from the schema.

Everything under a branch, at any depth (BigQuery; the handoff screen shows the same query for your target):

```sql
SELECT d.file_name, c.path_names, d.source_name, d.file_uri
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
| `file_uri` | STRING | Where the file is now: `gs://`, `s3://` or a path |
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

Settings are saved per user (`%LOCALAPPDATA%\siftgrove` on Windows, `~/.local/share/siftgrove` on Linux).

| Setting | Default | Meaning |
|---|---|---|
| `project`, `location` | empty | Google Cloud project and region |
| `aws_region` | `us-east-1` | AWS region |
| `ai_service` | `google` | `google`, `aws`, `openrouter` or `other` |
| `target` | `google` | `google`, `aws` or `local` |
| `bucket`, `s3_bucket`, `local_dir` | empty | The address for each target |
| `bq_dataset` | `ingest` | Dataset or database name used in the generated SQL |
| `model_fast` | a cheap model of the chosen service | First pass over every undecided file |
| `model_strong` | a stronger one | Second opinion, and the topic forest |
| `scan_workers` | `8` | Folders and hashes read at once. Lower it for a single spinning disk |
| `extract_workers` | `0` | Processes that read documents. `0` means one per CPU core, up to 8 |
| `ai_workers` | `8` | AI calls in flight |
| `upload_workers` | `16` | Files uploading at once |
| `language` | `en` | Interface language |
| `content_language` | empty | Language of topics and reasons written by the AI. Empty means the interface language |
| `split_ratio` | `0.02` | A branch splits when it holds more than this share of the run... |
| `split_min` | `200` | ...and at least this many documents |
| `max_depth` | `4` | Deepest level of the forest |

<h2 align="center">Privacy and safety</h2>

- **Read-only on the sources.** Siftgrove never deletes, moves or modifies a scanned file. "Excluded" means "not uploaded", with the reason recorded.
- **What the AI sees:** the file name, its last few folder names, type, size, month of modification, and the first 600 characters of text (2,500 for a second opinion). Not the file.
- **Where it goes:** to the AI service you chose, and nowhere else. The screen says so when that is outside your own cloud account. With a local server and a local folder, nothing leaves the computer.
- **Local only:** the app's API listens on `127.0.0.1` and requires a token that changes on every launch.
- **Credentials:** kept only if you enter them, readable by your user only, and never shown again.
- **Cloud-only files** (OneDrive placeholders) are never downloaded during sorting. They go to the review queue.

You are responsible for having the right to process the files you point it at.

<h2 align="center">Limitations</h2>

- Not yet validated against live AI providers, cloud storage, BigQuery and Athena.
- No OCR. Scanned files are flagged (`needs_ocr`) for processing in the cloud.
- Legacy Office formats (`.doc`, `.xls`, `.ppt`) and `.msg` pass through without a content check.
- A run can be continued once its sorting has finished. A sort that was cut off starts again.
- Plain-text files that are not UTF-8 or UTF-16 are read as Hebrew (Windows-1255), so older files in other encodings may be misread.
- Drafts and versions are recognized by English, Hebrew, Spanish, French, German and Russian file names. In Arabic, only drafts are recognized.
- Binaries are not code-signed.

<h2 align="center">Contributing</h2>

**Help is welcome, and not only code:** bug reports from real file shares, translations and documentation count just as much. Start with [CONTRIBUTING.md](CONTRIBUTING.md), or open an [issue](https://github.com/Nadav23AnT/siftgrove/issues) and say what you would like to take.

Good places to start:

| Area | What is missing | Services and building blocks |
|---|---|---|
| **AWS** | Trying it on real accounts, sign-in through IAM Identity Center, Redshift | Bedrock, S3, Athena, Textract for OCR |
| **Azure** | Models, target and SQL handoff | Blob Storage, Azure OpenAI, Microsoft Fabric or Synapse, Document Intelligence, Entra ID |
| **Mail sources** | Messages and attachments as documents | Exchange on-premises (EWS), Microsoft 365 (Graph), Gmail API, `.pst` and `.msg` files |
| **More sources** | Anything that is not a folder | SharePoint and OneDrive, Google Drive, existing buckets, Confluence, databases |
| **OCR** | Text for scanned files after upload | Document AI, or Tesseract locally |
| **Where it runs** | Headless use and more systems | Docker image, command-line mode, Kubernetes job, signed macOS app |
| **Languages** | Corrections and new languages, draft and version words in more languages | `app/static/locales/`, `app/versions.py` |
| **Very large runs** | Decide whole folders from a sample, provider batch APIs | `app/ai.py`, `app/scanner.py` |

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
| `app/ai.py` | Prompts, batches, answer cache |
| `app/providers.py` | The AI providers and the model catalog |
| `app/parallel.py` | Bounded parallelism, rate-limit handling, worker processes |
| `app/collections.py` | The topic forest and its saved taxonomy |
| `app/accounts.py` | Google Cloud and AWS accounts |
| `app/export.py` | Manifest rows, and SQL for BigQuery, Athena and SQLite |
| `app/targets.py`, `app/upload.py` | S3, local folder and Cloud Storage |
| `app/server.py`, `app/main.py` | Local API and the desktop window |
| `app/i18n.py`, `app/static/locales/` | Interface languages |
| `app/static/` | The interface (plain HTML, CSS and JavaScript, no build step) |

See [CONTRIBUTING.md](CONTRIBUTING.md).

<h2 align="center">License</h2>

Siftgrove is open source under the [Apache License 2.0](LICENSE). See also [NOTICE](NOTICE).

Versions 0.1.0 to 0.3.0 were published as DataIngest under the MIT License. The bundled IBM Plex Sans fonts are under the [SIL Open Font License](app/static/fonts/OFL-IBMPlexSansHebrew.txt).

Siftgrove is an open source project by Nadav Chen. [LinkedIn](https://www.linkedin.com/in/nadavchen97) · [GitHub](https://github.com/Nadav23AnT)
