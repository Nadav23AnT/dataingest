# Contributing

Thank you for looking. Issues, ideas, translations and pull requests are all welcome.

Everyone taking part follows the [code of conduct](CODE_OF_CONDUCT.md).

## Ways to help

- **Run it on a real file share** and report what was sorted wrong, slow or confusing. Remove private names from what you paste.
- **Pick an area** from the [table in the README](README.md#contributing): AWS, Azure, mail, more sources, OCR, Docker, languages.
- **Open an issue before a large change,** so we can agree on the shape before you spend the time.

## License of your contribution

Siftgrove is licensed under the [Apache License 2.0](LICENSE). Contributions come in under the same license (inbound=outbound): unless you state otherwise, what you submit is licensed under Apache 2.0, as section 5 of the license describes, with no additional terms. You keep the copyright to your work.

## Setup

```
git clone https://github.com/Nadav23AnT/siftgrove.git
cd siftgrove
./run.sh --browser        # Windows: .\run.bat --browser
```

## Before you open a pull request

```
.venv/bin/python -m pip install pytest      # Windows: .venv\Scripts\python
.venv/bin/python -m pytest -q tests
.venv/bin/python launcher.py --selftest
```

Every pull request is built and tested on Windows and Linux. The maintainer reviews and merges.

## Rules the code keeps

- **Sources are read-only.** Nothing here may delete, move or change a scanned file.
- **No file falls through.** Every file ends in exactly one state: kept, excluded, waiting for the user, or failed. Add a test when you add a path that decides a file.
- **Local rules come before AI.** A decision that can be made without tokens should be.
- **Never load all files at once.** Stream with `RunDB.snapshot` and `RunDB.rows`, and run in parallel with `parallel.pmap`.
- **SQL and manifest shapes are a public contract.** Changing a column needs a note in the pull request.

## Where to plug in

**An AI provider.** If it speaks the OpenAI chat API, add a line to `PROVIDERS` in `app/providers.py`. Otherwise add a class with three methods, `complete`, `ping` and `models`, and raise `AiError` with the right `kind` so retries work. Test it in `tests/test_providers.py` against the local server.

**An upload target.** Write a class with `upload_file(bucket, name, path, size)` and `put_text(bucket, name, text)`, like `Gcs` in `app/upload.py`. Raise errors with `busy=True` when waiting would help. It is called from many threads. The SQL for the handoff screen is in `app/export.py`.

**A language.** Copy `app/static/locales/es.json` to a file named after the language code, change the `_language` block (name, English name, `ltr` or `rtl`) and translate the values. The keys are the English texts and stay as they are, and so do placeholders such as `{n}`. `tests/test_i18n.py` lists anything that is missing. When you add a text to the interface, write it in English and wrap it in `t(...)`.

**A source.** Today a source is a folder, walked by `Run._scan` in `app/scanner.py`. A mailbox or an API needs a small interface first. Please open an issue so we design it together.
