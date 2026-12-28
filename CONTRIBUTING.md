# Contributing

Issues and pull requests are welcome.

## Setup

```
git clone https://github.com/Nadav23AnT/dataingest.git
cd dataingest
./run.sh --browser        # Windows: .\run.bat --browser
```

## Before you open a pull request

```
.venv/bin/python -m pip install pytest      # Windows: .venv\Scripts\python
.venv/bin/python -m pytest -q tests
```

- Keep the sources read-only. Nothing in this tool may delete, move or change a scanned file.
- Every file must end in exactly one state (kept, excluded, waiting for the user, failed). Add a test when you add a path that decides a file.
- Local rules come before AI. A decision that can be made without tokens should be.
- SQL and manifest shapes are part of the public contract. Changing a column needs a note in the pull request.
