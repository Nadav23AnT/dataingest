"""App settings, kept as JSON next to the run data."""
import json

from .i18n import t
from .providers import BY_ID

DEFAULTS = {
    "project": "",
    "location": "",
    "claude_location": "global",   # current Claude models are not served from single-region endpoints
    "claude_on_vertex": 0,
    "provider_fast": "vertex",
    "provider_strong": "vertex",
    "base_url": "",                # only for the OpenAI-compatible provider
    "model_fast": "gemini-3.5-flash-lite",
    "model_strong": "gemini-3.8-flash",
    "batch_size": 30,
    "bucket": "",
    "bq_dataset": "ingest",
    "language": "en",
    "content_language": "",        # topics and reasons written by the AI; empty = same as the interface
    "split_ratio": 0.02,      # a branch splits when it holds more than this share of the run...
    "split_min": 200,         # ...and at least this many documents
    "max_depth": 4,
    "scan_workers": 8,        # folders and hashes read at once
    "extract_workers": 0,     # processes that read text out of documents; 0 = one per CPU core, up to 8
    "ai_workers": 8,          # AI calls in flight; drops by itself when the provider is busy
    "upload_workers": 16,     # files uploading at once
}
# used only when a provider does not return its own list
SUGGESTED = {
    "vertex": ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.6-flash"],
    "vertex_claude": ["claude-haiku-5-5", "claude-sonnet-5-6", "claude-opus-5-6"],
    "anthropic": ["claude-haiku-5-5", "claude-sonnet-5-6", "claude-opus-5-6"],
    "deepseek": ["deepseek-flash", "deepseek-v4-pro"],
}
LIMITS = {"claude_on_vertex": (0, 1), "batch_size": (5, 100), "split_min": (2, 10 ** 9), "max_depth": (1, 8), "scan_workers": (1, 64),
          "extract_workers": (0, 64), "ai_workers": (1, 128), "upload_workers": (1, 128)}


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
                raise ValueError(t("The target bucket must start with gs://"))
            cfg[k] = v.rstrip("/")
        elif k == "content_language" and v is not None:
            cfg[k] = str(v)
        elif k == "base_url" and v is not None:
            v = str(v).strip().rstrip("/")
            if v and not v.startswith(("http://", "https://")):
                raise ValueError(t("The endpoint address must start with http:// or https://"))
            cfg[k] = v
        elif k.startswith("provider_") and v and v not in BY_ID:
            raise ValueError(t("Unknown AI provider: {name}", name=v))
        elif k in LIMITS and v is not None:
            low, high = LIMITS[k]
            cfg[k] = min(high, max(low, int(v)))
        elif k in DEFAULTS and v not in (None, ""):
            cfg[k] = float(v) if k == "split_ratio" else str(v).strip()
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    return cfg
