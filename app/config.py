"""App settings, kept as JSON next to the run data."""
import json
import os
import re

from .i18n import t
from .providers import BY_ID, SERVICES, service_providers

DEFAULTS = {
    "ai_service": "google",        # google | aws | openrouter | other
    "other_provider": "gemini",    # which one, when ai_service is "other"
    "target": "google",            # google | aws | local
    "aws_region": "us-east-1",
    "s3_bucket": "",
    "local_dir": "",
    "project": "",
    "location": "",
    "claude_location": "global",   # current Claude models are not served from single-region endpoints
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
# the pair to start from when a service is chosen: the first pattern that matches an available model wins
CHEAP = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "flash-lite", "nova-lite", "claude-haiku-5", "claude-haiku", "deepseek-flash", "mistral-small", "mini"]
STRONG = ["gemini-3.8-flash", "gemini-3.7-flash", "claude-sonnet-5", "claude-sonnet", "nova-pro", "deepseek-v4-pro", "mistral-large", "gpt-5"]
CHOICES = {"ai_service": set(SERVICES), "other_provider": set(SERVICES["other"]), "target": {"google", "aws", "local"}}
LIMITS = {"batch_size": (5, 100), "split_min": (2, 10 ** 9), "max_depth": (1, 8), "scan_workers": (1, 64),
          "extract_workers": (0, 64), "ai_workers": (1, 128), "upload_workers": (1, 128)}


def _fit(cfg: dict) -> dict:
    """Keep the settings consistent: both stages use the chosen service, and a local target always has a folder."""
    if cfg["target"] == "local" and not cfg["local_dir"]:
        cfg["local_dir"] = os.path.join(os.path.expanduser("~"), "Siftgrove")
    allowed = service_providers(cfg)
    for which in ("fast", "strong"):
        if cfg[f"provider_{which}"] not in allowed:
            cfg[f"provider_{which}"] = allowed[0]
            cfg[f"model_{which}"] = DEFAULTS[f"model_{which}"] if allowed[0] == "vertex" else ""
    return cfg


def recommend(cfg: dict, groups: list) -> dict:
    """Fill in a stage that has no model yet, from the models that answered."""
    ready = [(g["provider"], m["id"]) for g in groups for m in g["models"] if m["ok"]]
    out = {}
    for which, wanted in (("fast", CHEAP), ("strong", STRONG)):
        if not cfg[f"model_{which}"]:
            hit = next((r for w in wanted for r in ready if w in r[1]), None)
            if hit:
                out[f"provider_{which}"], out[f"model_{which}"] = hit
    return out


def load(path: str) -> dict:
    cfg = dict(DEFAULTS)
    try:
        with open(path, encoding="utf-8") as f:
            saved = json.load(f)
        if "ai_service" not in saved and saved.get("provider_fast") in SERVICES["other"]:      # settings from before 0.6
            saved.update(ai_service="other", other_provider=saved["provider_fast"])
        cfg.update({k: v for k, v in saved.items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    return _fit(cfg)


def save(path: str, values: dict) -> dict:
    cfg = load(path)
    for k, v in values.items():
        if k in ("bucket", "s3_bucket") and v is not None:
            v, scheme = str(v).strip(), "gs://" if k == "bucket" else "s3://"
            if v and "://" not in v:
                v = scheme + v
            if v and (not v.startswith(scheme) or not v[len(scheme):].strip("/")):
                raise ValueError(t("The target bucket must start with {scheme}", scheme=scheme))
            cfg[k] = v.rstrip("/")
        elif k == "local_dir" and v is not None:
            v = str(v).strip()
            if v and not os.path.isabs(v):
                raise ValueError(t("Write the full path of the folder."))
            cfg[k] = os.path.normpath(v) if v else ""
        elif k in CHOICES and v:
            if v not in CHOICES[k]:
                raise ValueError(t("Unknown AI provider: {name}", name=v))
            cfg[k] = v
        elif k == "bq_dataset" and v:
            if not re.fullmatch(r"\w+", str(v).strip(), re.ASCII):
                raise ValueError(t("The dataset name can hold only English letters, digits and underscores."))
            cfg[k] = str(v).strip()
        elif k.startswith("model_") and v is not None:
            cfg[k] = str(v).strip()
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
    _fit(cfg)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    return cfg


def models_key(cfg: dict) -> str:
    """What a fetched model list is good for. A change here means it has to be fetched again."""
    s = cfg["ai_service"]
    return "|".join([s, *{"google": [cfg["project"], cfg["location"]], "aws": [cfg["aws_region"]], "other": [cfg["other_provider"], cfg["base_url"]]}.get(s, [])])
