"""App settings, kept as JSON next to the run data."""
import json

DEFAULTS = {
    "project": "",
    "location": "",
    "model_fast": "gemini-3.5-flash-lite",
    "model_strong": "gemini-3.8-flash",
    "batch_size": 30,
    "bucket": "",
    "bq_dataset": "ingest",
    "split_ratio": 0.02,      # a branch splits when it holds more than this share of the run...
    "split_min": 200,         # ...and at least this many documents
    "max_depth": 4,
}
# tried by the connection check so you can see what the region actually serves
CANDIDATES = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.8-flash",
              "gemini-3.7-flash", "gemini-3.6-flash", "gemini-3.5-flash"]


def load(path: str) -> dict:
    cfg = dict(DEFAULTS)
    try:
        with open(path, encoding="utf-8") as f:
            cfg.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    return cfg


def save(path: str, values: dict) -> dict:
    cfg = load(path)
    for k, v in values.items():
        if k == "bucket" and v is not None:
            v = str(v).strip()
            if v and not v.startswith("gs://"):
                raise ValueError("יעד ה-bucket צריך להתחיל ב-gs://")
            cfg[k] = v.rstrip("/")
        elif k in DEFAULTS and v not in (None, ""):
            cfg[k] = (float(v) if k == "split_ratio" else int(v) if k in ("batch_size", "split_min", "max_depth")
                      else str(v).strip())
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    return cfg
