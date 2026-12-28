<p align="center">
  <img src="docs/images/banner.png" alt="Siftgrove. Scattered files in, structured SQL data out." width="100%">
</p>

<h1 align="center">Siftgrove</h1>

<p align="center">
  <strong>Turn scattered files into structured data you can query with SQL.</strong>
</p>

<p align="center">
  Siftgrove collects documents from drives and network shares, drops the junk, and turns every file worth keeping<br>
  into a row in BigQuery: its type, topic, source, dates and a link to the file, ready for people and AI agents.
</p>

<p align="center">
  <a href="https://github.com/Nadav23AnT/siftgrove/actions/workflows/build.yml"><img src="https://github.com/Nadav23AnT/siftgrove/actions/workflows/build.yml/badge.svg" alt="build"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-personal_use_only-B87400.svg" alt="license: personal use only"></a>
  <img src="https://img.shields.io/badge/status-not_production_ready-C2341D.svg" alt="status: not production ready">
  <img src="https://img.shields.io/badge/python-3.11%2B-blue" alt="python 3.11+">
  <img src="https://img.shields.io/badge/platforms-Windows%20%7C%20Linux-lightgrey" alt="platforms">
</p>

> [!WARNING]
> **Not ready for production (0.5.0).** Siftgrove is an early version under active development. It is covered by automated tests and has run end to end only against a simulated model and simulated storage, **not** yet against live AI providers, Cloud Storage and BigQuery. Try it on a small folder of copies, and do not rely on it for important data.

<p align="center">
  <a href="https://github.com/Nadav23AnT/siftgrove/releases/latest/download/Siftgrove-windows-x64.exe"><img src="https://img.shields.io/badge/Download_for-Windows-1F3FE0?style=for-the-badge" alt="Download for Windows" height="40"></a>
  &nbsp;
  <a href="https://github.com/Nadav23AnT/siftgrove/releases/latest/download/Siftgrove-linux-x64"><img src="https://img.shields.io/badge/Download_for-Linux-0E1826?style=for-the-badge" alt="Download for Linux" height="40"></a>
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#models-and-providers">Models</a> ·
  <a href="#built-for-millions-of-files">Scale</a> ·
  <a href="#bigquery">BigQuery</a> ·
  <a href="#contributing">Contribute</a>
</p>

<p align="center">
  <img src="docs/images/how-it-works.png" alt="The flow: files from drives and shares pass free local rules, then a cheap AI model, then a stronger one only for unsure files. What is left is placed in a topic forest and uploaded to Cloud Storage, and every file becomes a row in a BigQuery table. Undecided files go to you, and excluded files keep a recorded reason." width="100%">
</p>

<p align="center">
  <img src="docs/demo.gif" alt="Siftgrove demo" width="100%">
</p>

<p align="center">
  <a href="docs/demo.mp4">Watch the full demo video (MP4)</a>
</p>

> **License: free for personal, non-commercial use only.** Any use in or for a business or another organization needs [written permission](#license) from Nadav Chen.


<h2 align="center">Contents</h2>

- [What you get](#what-you-get)
- [Why](#why)
- [How it works](#how-it-works)
- [Screenshots](#screenshots)
- [Install](#install)
- [Quick start](#quick-start)
- [Google Cloud setup](#google-cloud-setup)
- [Models and providers](#models-and-providers)
- [Built for millions of files](#built-for-millions-of-files)
- [Languages](#languages)
- [What ends up in the bucket](#what-ends-up-in-the-bucket)
- [BigQuery](#bigquery)
- [Settings](#settings)
- [Privacy and safety](#privacy-and-safety)
- [Limitations](#limitations)
- [Contributing](#contributing)
- [Development](#development)
- [License](#license)

<h2 align="center">What you get</h2>

Before: thousands of files across drives, shares and archives, and nobody can answer "which supplier agreements do we have, and where?"

After: one table with a row for every document.

| file_name | doc_type | topic | source_name | modified_at | gcs_uri |
|---|---|---|---|---|---|
| Tender 014.docx | tender | Purchasing | Shared drive | 2026-03-08 | gs://... |
| Supplier agreement 052.pdf | agreement | Purchasing | Archive | 2025-11-03 | gs://... |
| Budget plan 031.xlsx | plan | Finance | Shared drive | 2026-05-14 | gs://... |

So the question becomes a query, for you or for an AI agent:

```sql
SELECT file_name, source_name, modified_at, gcs_uri
FROM `project.ingest.documents`
WHERE doc_type = 'agreement'
ORDER BY modified_at DESC;
```

**Where it works today:** BigQuery, with the SQL generated for you. The manifest behind it is plain JSON Lines, so other databases can load it too. Ready-made support is planned for [Athena](https://github.com/Nadav23AnT/siftgrove/issues/1) and [Microsoft Fabric](https://github.com/Nadav23AnT/siftgrove/issues/2).

**What a row holds:** facts about the document and a link to it. The text inside the document, and values such as amounts or contract dates, are not extracted into columns yet.

<h2 align="center">Why</h2>

Shared drives are full of duplicates, old versions, drafts, temp files and broken scans. Feeding all of it to AI agents makes them slower, more expensive and less accurate. Sending every file to a model to decide what is worth keeping is expensive too.

Siftgrove is built around one idea: **decide as much as possible for free, and spend tokens only where they change the answer.**

<h2 align="center">How it works</h2>

| Stage | What happens | Cost |
|---|---|---|
| **Scan** | Metadata only. Files are not opened. System folders and links are skipped and recorded. | none |
| **Local rules** | Temp and system files, unselected types, empty files, exact duplicates (SHA-256). | none |
| **Content and versions** | Text extraction on this machine (PDF, Word, Excel, PowerPoint, text, `.eml`). Old versions and drafts by name. Password-protected, scanned and corrupt files are flagged. | local CPU |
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
4. **Classify with AI.** One click, after you see how many files are left and an estimate of the tokens.
5. **Approve the structure** if this run added new branches to the topic forest. You can rename, merge and move branches first.
6. **Clear the review queue.** `A` approves, `X` excludes, arrow keys move.
7. **Upload,** then copy the SQL from the handoff screen into BigQuery.

Steps 4 to 7 need Google Cloud. Steps 1 to 3 do not.

<h2 align="center">Google Cloud setup</h2>

**Sign in with your Google Cloud user. No API key is needed.** Open **Connection and target** and press **Sign in with Google**. Your browser opens Google's own sign-in page, and the app then shows who is signed in.

The button uses the [gcloud CLI](https://cloud.google.com/sdk/docs/install), so install that first; the app links to it when it is missing. It does the same as running:

```bash
gcloud auth application-default login
```

Siftgrove never sees your password. It reads the sign-in through [Application Default Credentials](https://cloud.google.com/docs/authentication/provide-credentials-adc), so a service account works too, either attached to the machine or through impersonation. API keys are only for the [providers outside Google Cloud](#models-and-providers).

The identity needs:

| Service | Role | Used for |
|---|---|---|
| Vertex AI | `roles/aiplatform.user` | classification and the topic forest |
| Cloud Storage | `roles/storage.objectAdmin` on the target bucket | upload and manifest |
| BigQuery | whatever your team uses to run SQL | you run the queries yourself |

Then, on the same screen, fill in the project, region and bucket.

Behind an SSL-inspecting proxy, Siftgrove uses the operating system's certificate store.

<h2 align="center">Models and providers</h2>

Gemini on Vertex AI is the default. Press **Fetch available models** and Siftgrove reads the Vertex AI model catalog, then sends one tiny call to each text model to see which ones really answer in your project and region. You pick one model per stage from that list:

- **First pass** sees every undecided file. Choose a cheap one.
- **Second opinion** sees only what the first could not decide, and builds the topic forest.

Other providers can be added on the same screen, and the two stages can use different ones:

| Provider | Sign-in | Data stays in your Google Cloud project |
|---|---|---|
| Gemini on Vertex AI | Google Cloud identity | yes |
| Claude on Vertex AI | Google Cloud identity | yes, on a global or multi-region endpoint |
| Claude (Anthropic API) | `ANTHROPIC_API_KEY` | no |
| OpenAI | `OPENAI_API_KEY` | no |
| DeepSeek | `DEEPSEEK_API_KEY` | no |
| Mistral | `MISTRAL_API_KEY` | no |
| Any OpenAI-compatible server (Ollama, vLLM, LiteLLM) | optional key | depends on where the server runs |

Keys come from the environment variable, or are saved for your user in `api-keys.json` next to the settings. That file is not encrypted, so prefer the environment variable on a shared machine.

The providers other than Gemini are new and have been tested only against simulated servers. The letter marks beside the models are ours; to show a provider's own icon, put an SVG or PNG named after its family (for example `gemini.svg`) in `app/static/providers/`.

<h2 align="center">Built for millions of files</h2>

- **Constant memory.** Every step streams from a local SQLite database in pages. Memory follows the number of workers, not the number of files.
- **Parallel where it helps.** Threads for folders, hashing, AI calls and uploads. Separate processes for reading documents, so all CPU cores are used.
- **A bad file cannot take the run down.** Documents are parsed in a child process with a one-minute limit. If a file crashes or hangs its reader, only that reader is replaced and the file goes to your review queue.
- **Adapts to rate limits.** When a provider or Cloud Storage says it is busy, the number of calls in flight is halved and climbs back as calls succeed.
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

The language of the topic names, document types and reasons written by the AI is a separate setting, **Language for topics and summaries**, because those texts also go into the BigQuery tables. By default it follows the interface.

A language is one JSON file in `app/static/locales/`. Adding a file adds the language to the selector, and a text that is not translated yet is shown in English. The Arabic, Russian and Spanish translations have not been reviewed by native speakers, so corrections are very welcome.

<h2 align="center">What ends up in the bucket</h2>

```
gs://your-bucket/prefix/
  raw/
    <source_id>/<path as it was at the source>
  manifest/
    run_id=<timestamp>/
      documents-00001.jsonl    one row per uploaded file, 100,000 per shard
      collections.jsonl        one row per topic node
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

Settings are saved per user (`%LOCALAPPDATA%\siftgrove` on Windows, `~/.local/share/siftgrove` on Linux).

| Setting | Default | Meaning |
|---|---|---|
| `project`, `location` | empty | Google Cloud project and region |
| `bucket` | empty | Target, as `gs://bucket/prefix` |
| `bq_dataset` | `ingest` | Dataset name used in the generated SQL |
| `provider_fast`, `model_fast` | Gemini on Vertex AI, a Flash-Lite model | First pass over every undecided file |
| `provider_strong`, `model_strong` | Gemini on Vertex AI, a Flash model | Second opinion, and the topic forest |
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
- **Where it goes:** to the provider you chose. With Gemini on Vertex AI that is your own project. If you add an outside provider, the file names and opening text are sent to it, and the screen says so next to its name.
- **Local only:** the app's API listens on `127.0.0.1` and requires a token that changes on every launch.
- **Credentials:** Google Cloud uses the identity already on the machine. API keys are stored only if you type one in, and are never shown again.
- **Cloud-only files** (OneDrive placeholders) are never downloaded during sorting. They go to the review queue.

You are responsible for having the right to process the files you point it at.

<h2 align="center">Limitations</h2>

- Not yet validated against live AI providers, Cloud Storage and BigQuery.
- No OCR. Scanned files are flagged (`needs_ocr`) for processing in the cloud.
- Legacy Office formats (`.doc`, `.xls`, `.ppt`) and `.msg` pass through without a content check.
- A run can be continued once its sorting has finished. A sort that was cut off starts again.
- Plain-text files that are not UTF-8 or UTF-16 are read as Hebrew (Windows-1255), so older files in other encodings may be misread.
- Drafts and versions are recognized by English and Hebrew file names only.
- Binaries are not code-signed.

<h2 align="center">Contributing</h2>

**Help is welcome, and not only code:** bug reports from real file shares, translations and documentation count just as much. Start with [CONTRIBUTING.md](CONTRIBUTING.md), or open an [issue](https://github.com/Nadav23AnT/siftgrove/issues) and say what you would like to take.

Good places to start:

| Area | What is missing | Services and building blocks |
|---|---|---|
| **AWS** | Upload target, model provider, SQL handoff | Amazon S3, Amazon Bedrock, Glue Data Catalog with Athena, Textract for OCR, IAM roles |
| **Azure** | The same three | Blob Storage, Azure OpenAI, Microsoft Fabric or Synapse, Document Intelligence, Entra ID |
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
| `app/export.py` | Manifest rows and BigQuery SQL |
| `app/upload.py` | Cloud Storage upload |
| `app/server.py`, `app/main.py` | Local API and the desktop window |
| `app/i18n.py`, `app/static/locales/` | Interface languages |
| `app/static/` | The interface (plain HTML, CSS and JavaScript, no build step) |

See [CONTRIBUTING.md](CONTRIBUTING.md).

<h2 align="center">License</h2>

The source is public, but this is not an open-source license. See the full [LICENSE](LICENSE).

| Use | Allowed |
|---|---|
| Personal, non-commercial use, study and evaluation at home | Yes, free |
| Forking on GitHub to propose a change | Yes |
| Any use in or for a business, public body, school or other organization | Only with written permission |
| Selling it, offering it as a service, or including it in a product | Only with written permission |
| Distributing it or a changed version elsewhere | Only with written permission |

**To ask for permission,** contact [Nadav Chen on LinkedIn](https://www.linkedin.com/in/nadavchen97) and describe the organization and the use.

Versions 0.1.0 to 0.3.0 were published as DataIngest under the MIT License. The bundled IBM Plex Sans fonts are under the [SIL Open Font License](app/static/fonts/OFL-IBMPlexSansHebrew.txt).

Siftgrove is a source-available project by Nadav Chen. [LinkedIn](https://www.linkedin.com/in/nadavchen97) · [GitHub](https://github.com/Nadav23AnT)
