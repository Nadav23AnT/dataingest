"""AI providers behind one call: complete(model, system, payload, schema) -> (answer, tokens_in, tokens_out).

Google Cloud providers use the identity already on the machine. The others use an API key,
taken from an environment variable or from the key saved in the app's data folder.
"""
import json
import os
import threading

from .i18n import t
from .parallel import Throttle, pmap, retry

VERTEX, VERTEX_CLAUDE, ANTHROPIC, CUSTOM = "vertex", "vertex_claude", "anthropic", "custom"

# id, name, family (picks the mark in the interface), auth, key env var, base url
PROVIDERS = [
    {"id": VERTEX, "name": "Gemini on Vertex AI", "family": "gemini", "auth": "gcp", "in_project": True},
    {"id": VERTEX_CLAUDE, "name": "Claude on Vertex AI", "family": "claude", "auth": "gcp", "in_project": True},
    {"id": ANTHROPIC, "name": "Claude (Anthropic API)", "family": "claude", "auth": "key", "env": "ANTHROPIC_API_KEY",
     "base": "https://api.anthropic.com/v1"},
    {"id": "openai", "name": "OpenAI", "family": "openai", "auth": "key", "env": "OPENAI_API_KEY",
     "base": "https://api.openai.com/v1"},
    {"id": "deepseek", "name": "DeepSeek", "family": "deepseek", "auth": "key", "env": "DEEPSEEK_API_KEY",
     "base": "https://api.deepseek.com", "extra": {"thinking": {"type": "disabled"}}},   # on by default, and billed
    {"id": "mistral", "name": "Mistral", "family": "mistral", "auth": "key", "env": "MISTRAL_API_KEY",
     "base": "https://api.mistral.ai/v1"},
    {"id": CUSTOM, "name": "OpenAI-compatible endpoint", "family": "custom", "auth": "key_optional",
     "env": "DATAINGEST_API_KEY"},
]
BY_ID = {p["id"]: p for p in PROVIDERS}
BUSY_STATUS = {408, 409, 429, 500, 502, 503, 504, 529}
MAX_OUT = 16000


class AiError(Exception):
    """kind: "busy" waits and retries, "answer" is an unusable reply, "request" is about this one request
    (too long, blocked content), "fatal" would fail every call (key, permission, unknown model)."""

    def __init__(self, msg, kind="fatal", wait=None):
        super().__init__(msg)
        self.kind, self.wait = kind, wait
        self.busy = kind == "busy"


def trust_os_certificates():
    try:
        import truststore
        truststore.inject_into_ssl()   # use the operating system's certificate store (SSL inspection proxies)
    except Exception:
        pass


# ---- keys ---------------------------------------------------------------
def load_keys(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            return {k: v for k, v in json.load(f).items() if k in BY_ID and v}
    except (OSError, ValueError):
        return {}


def save_key(path: str, provider: str, key: str):
    if provider not in BY_ID or BY_ID[provider]["auth"] == "gcp":
        raise ValueError(t("This provider has no key."))
    keys = load_keys(path)
    if key.strip():
        keys[provider] = key.strip()
    else:
        keys.pop(provider, None)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)   # readable by this user only
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(keys, f)


def key_for(provider: str, keys_path: str):
    """(key, where it came from). The environment wins over the saved key."""
    env = BY_ID[provider].get("env")
    if env and os.environ.get(env):
        return os.environ[env], "env"
    saved = load_keys(keys_path).get(provider) if keys_path else None
    return (saved, "saved") if saved else (None, None)


def describe(keys_path: str) -> list:
    """For the settings screen. Never returns a key."""
    out = []
    for p in PROVIDERS:
        item = {k: p.get(k) for k in ("id", "name", "family", "auth", "env")}
        item["in_project"] = bool(p.get("in_project"))
        item["key"] = key_for(p["id"], keys_path)[1] if p["auth"] != "gcp" else None
        out.append(item)
    return out


# ---- transport ----------------------------------------------------------
def vertex_base(cfg, loc, publisher):
    host = ("aiplatform.googleapis.com" if loc == "global" else
            f"aiplatform.{loc}.rep.googleapis.com" if loc in ("us", "eu") else f"{loc}-aiplatform.googleapis.com")
    return f"https://{host}/v1/projects/{cfg['project']}/locations/{loc}/publishers/{publisher}/models/"


class PerThread:
    """One HTTP session per worker thread."""

    def __init__(self, make):
        self._make, self._local = make, threading.local()

    def get(self):
        s = getattr(self._local, "s", None)
        if s is None:
            s = self._local.s = self._make()
        return s


def _message(r) -> str:
    try:
        err = r.json().get("error")
        return err.get("message", str(err)) if isinstance(err, dict) else str(err or r.text[:300])
    except Exception:
        return r.text[:300]


def send(do):
    """One HTTP call, with failures sorted into kinds. Retrying is the caller's job (parallel.retry)."""
    import google.auth.exceptions
    import requests
    try:
        r = do()
    except (requests.RequestException, google.auth.exceptions.TransportError) as ex:
        raise AiError(t("Network error: {error}", error=ex), "busy")
    if r.status_code == 200:
        try:
            return r.json()
        except ValueError:
            raise AiError(t("The model's answer was not usable: {error}", error="not JSON"), "answer")
    wait = None
    try:
        wait = max(0.0, float(r.headers.get("Retry-After", "")))
    except ValueError:
        pass
    text = f"{r.status_code}: {_message(r)}"
    if r.status_code == 429 and "insufficient_quota" in r.text:    # out of credit: waiting will not help
        raise AiError(text, "fatal")
    kind = "busy" if r.status_code in BUSY_STATUS else "request" if r.status_code in (400, 413, 422) else "fatal"
    raise AiError(text, kind, wait)


def publisher_models(cfg, loc, publisher, sessions) -> list:
    """Names of a publisher's models, from Vertex AI's own catalog."""
    host = "aiplatform.googleapis.com" if loc in ("global", "us", "eu") else f"{loc}-aiplatform.googleapis.com"
    url, names, page = f"https://{host}/v1beta1/publishers/{publisher}/models", [], ""
    for _ in range(20):
        params = {"pageSize": 100, **({"pageToken": page} if page else {})}
        data = send(lambda: sessions.get().get(url, params=params, headers={"x-goog-user-project": cfg["project"]}, timeout=30))
        names += [m.get("name", "").rsplit("/", 1)[-1] for m in data.get("publisherModels", [])]
        page = data.get("nextPageToken")
        if not page:
            break
    return sorted(set(names), reverse=True)


# Gemini variants that do not answer text prompts with text
NOT_TEXT = ("embedding", "image", "tts", "live", "audio", "robotics", "computer-use", "transcribe")


def google_sessions():
    """(per-thread authorized sessions, credentials) for the Google Cloud identity on this machine."""
    import google.auth
    import google.auth.exceptions
    from google.auth.transport.requests import AuthorizedSession
    trust_os_certificates()
    try:
        creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    except google.auth.exceptions.DefaultCredentialsError:
        raise AiError(t("No Google Cloud sign-in was found on this computer. Run: gcloud auth application-default login"))
    return PerThread(lambda: AuthorizedSession(creds)), creds


def _plain_sessions():
    import requests
    trust_os_certificates()
    return PerThread(requests.Session)


# ---- schema and answers -------------------------------------------------
def json_schema(s):
    """The Gemini-style schema used in ai.py, as standard JSON Schema."""
    if isinstance(s, dict):
        out = {k: (v.lower() if k == "type" and isinstance(v, str) else json_schema(v)) for k, v in s.items()}
        if out.get("type") == "object":
            out["additionalProperties"] = False
        return out
    if isinstance(s, list):
        return [json_schema(x) for x in s]
    return s


def wrapped(schema):
    """Structured outputs and JSON mode need an object on top. A list goes under "items"."""
    js = json_schema(schema)
    if js.get("type") == "object":
        return js, False
    return {"type": "object", "properties": {"items": js}, "required": ["items"], "additionalProperties": False}, True


def _loads(text: str):
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("\n") + 1:] if "\n" in text else text
    try:
        return json.loads(text)
    except ValueError as ex:
        raise AiError(t("The model's answer was not usable: {error}", error=ex), "answer")


def _unwrap(obj, is_wrapped):
    if is_wrapped:
        if not isinstance(obj, dict) or not isinstance(obj.get("items"), list):
            raise AiError(t("The model's answer was not usable: {error}", error="no items"), "answer")
        return obj["items"]
    return obj


# ---- clients ------------------------------------------------------------
class Gemini:
    """Gemini on Vertex AI. `generate` posts one request body and returns the response JSON."""

    def __init__(self, generate, names=None):
        self.generate, self._names = generate, names

    @classmethod
    def vertex(cls, cfg, sessions):
        base = vertex_base(cfg, cfg["location"], "google")
        return cls(lambda model, body: send(lambda: sessions.get().post(f"{base}{model}:generateContent", json=body, timeout=180)),
                   lambda: [n for n in publisher_models(cfg, cfg["location"], "google", sessions)
                            if n.startswith("gemini-") and not any(w in n for w in NOT_TEXT)])

    def complete(self, model, system, payload, schema):
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": payload}]}],
                "generationConfig": {"temperature": 0, "responseMimeType": "application/json", "responseSchema": schema}}
        resp = self.generate(model, body)
        try:
            parts = resp["candidates"][0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        except (KeyError, IndexError, TypeError) as ex:
            raise AiError(t("The model's answer was not usable: {error}", error=ex), "answer")
        usage = resp.get("usageMetadata", {})
        return _loads(text), usage.get("promptTokenCount", 0), usage.get("candidatesTokenCount", 0)

    def ping(self, model):
        self.generate(model, {"contents": [{"role": "user", "parts": [{"text": "ping"}]}],
                              "generationConfig": {"maxOutputTokens": 8}})

    def models(self):
        return self._names() if self._names else []


class Claude:
    """Claude through the Anthropic API or through Vertex AI, with structured outputs."""

    def __init__(self, post, list_models=None):
        self._post, self._list = post, list_models
        self._no_effort = set()

    @classmethod
    def anthropic(cls, key, base="https://api.anthropic.com/v1"):
        sessions = _plain_sessions()
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
        return cls(lambda model, body: send(lambda: sessions.get().post(f"{base}/messages", json={**body, "model": model},
                                                                         headers=headers, timeout=180)),
                   lambda: send(lambda: sessions.get().get(f"{base}/models?limit=100", headers=headers, timeout=30)))

    @classmethod
    def vertex(cls, cfg, sessions):
        loc = cfg.get("claude_location") or "global"
        base = vertex_base(cfg, loc, "anthropic")
        return cls(lambda model, body: send(lambda: sessions.get().post(
            f"{base}{model}:rawPredict", json={**body, "anthropic_version": "vertex-2023-10-16"}, timeout=180)),
                   lambda: {"data": [{"id": n} for n in publisher_models(cfg, loc, "anthropic", sessions)]})

    def complete(self, model, system, payload, schema):
        js, is_wrapped = wrapped(schema)
        out = {"format": {"type": "json_schema", "schema": js}}
        if model not in self._no_effort:
            out["effort"] = "low"            # sorting needs little thinking, and thinking is billed as output
        body = {"max_tokens": MAX_OUT, "system": system, "messages": [{"role": "user", "content": payload}], "output_config": out}
        try:
            resp = self._post(model, body)
        except AiError as ex:
            if ex.kind != "request" or "effort" not in out or "effort" not in str(ex):
                raise
            self._no_effort.add(model)       # older models have no effort setting
            resp = self._post(model, {**body, "output_config": {"format": out["format"]}})
        if resp.get("stop_reason") in ("refusal", "max_tokens"):
            raise AiError(t("The model's answer was not usable: {error}", error=resp['stop_reason']), "answer")
        text = "".join(b.get("text", "") for b in resp.get("content") or [] if b.get("type") == "text")
        usage = resp.get("usage", {})
        return _unwrap(_loads(text), is_wrapped), usage.get("input_tokens", 0), usage.get("output_tokens", 0)

    def ping(self, model):
        self._post(model, {"max_tokens": 16, "messages": [{"role": "user", "content": "ping"}]})

    def models(self):
        if not self._list:
            return []
        return sorted(m["id"] for m in self._list().get("data", []) if m.get("id"))


class OpenAICompatible:
    """OpenAI, DeepSeek, Mistral, and any server that speaks the same chat API (Ollama, vLLM, LiteLLM, ...)."""

    def __init__(self, base, key=None, extra=None):
        self.base, self.extra = base.rstrip("/"), extra or {}
        self.headers = {"Authorization": f"Bearer {key}"} if key else {}
        self.sessions = _plain_sessions()

    def _chat(self, body):
        url = f"{self.base}/chat/completions"
        try:
            return send(lambda: self.sessions.get().post(url, json=body, headers=self.headers, timeout=180))
        except AiError as ex:
            if "temperature" in str(ex) and "temperature" in body:   # some models accept only their default
                body = {k: v for k, v in body.items() if k != "temperature"}
                return send(lambda: self.sessions.get().post(url, json=body, headers=self.headers, timeout=180))
            raise

    def complete(self, model, system, payload, schema):
        js, is_wrapped = wrapped(schema)
        system = (system + "\n\nAnswer with one JSON object and nothing else. It must match this JSON Schema:\n"
                  + json.dumps(js, ensure_ascii=False))
        resp = self._chat({"model": model, "temperature": 0, **self.extra, "response_format": {"type": "json_object"},
                           "messages": [{"role": "system", "content": system}, {"role": "user", "content": payload}]})
        try:
            text = resp["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as ex:
            raise AiError(t("The model's answer was not usable: {error}", error=ex), "answer")
        usage = resp.get("usage") or {}
        return _unwrap(_loads(text), is_wrapped), usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)

    def ping(self, model):
        self._chat({"model": model, "messages": [{"role": "user", "content": "ping"}]})

    def models(self):
        data = send(lambda: self.sessions.get().get(f"{self.base}/models", headers=self.headers, timeout=30))
        return sorted(m["id"] for m in data.get("data", []) if m.get("id"))


def client(provider: str, cfg: dict, keys_path: str, google=None):
    """Build the client of one provider. `google` is a cached google_sessions() result."""
    if provider not in BY_ID:
        raise AiError(t("Unknown AI provider: {name}", name=provider))
    p = BY_ID[provider]
    if p["auth"] == "gcp":
        if not cfg.get("project") or not cfg.get("location"):
            raise AiError(t("The Project ID or region is missing on the connection screen."))
        sessions = (google or google_sessions())[0]
        return Gemini.vertex(cfg, sessions) if provider == VERTEX else Claude.vertex(cfg, sessions)
    key, _ = key_for(provider, keys_path)
    if not key and p["auth"] == "key":
        raise AiError(t("The API key for {name} is missing. Add it on the connection screen or in the environment variable {env}", name=p["name"], env=p["env"]))
    if provider == ANTHROPIC:
        return Claude.anthropic(key)
    base = cfg.get("base_url", "") if provider == CUSTOM else p["base"]
    if not base:
        raise AiError(t("The endpoint address is missing, for example http://localhost:11434/v1"))
    return OpenAICompatible(base, key, p.get("extra"))


class Engine:
    """What the run talks to: a cheap stage and a strong stage, each with its own provider and model."""

    def __init__(self, cfg: dict, keys_path: str = "", clients: dict | None = None):
        self.cfg, self.keys_path = cfg, keys_path
        self.stop = None                 # set by the run, so waiting ends when the user stops
        self.worked = False              # at least one call succeeded: the setup itself is fine
        self.throttle = Throttle(int(cfg.get("ai_workers") or 8))
        self._clients, self._google, self._lock = dict(clients or {}), None, threading.Lock()

    def _client(self, provider):
        with self._lock:
            if provider not in self._clients:
                if BY_ID.get(provider, {}).get("auth") == "gcp" and self._google is None:
                    self._google = google_sessions()
                self._clients[provider] = client(provider, self.cfg, self.keys_path, self._google)
            return self._clients[provider]

    def stage(self, which):
        return self.cfg.get(f"provider_{which}") or VERTEX, self.cfg[f"model_{which}"]

    def complete(self, which, system, payload, schema):
        provider, model = self.stage(which)
        c = self._client(provider)
        result = retry(lambda: c.complete(model, system, payload, schema), self.throttle, self.stop)
        self.worked = True
        return result

    def check(self):
        """One tiny call per stage, so both the key and the model name are proven."""
        out = []
        for which in ("fast", "strong"):
            provider, model = self.stage(which)
            row = {"stage": which, "provider": provider, "model": model, "ok": False, "error": ""}
            try:
                if not model:
                    raise AiError(t("No model was chosen."))
                self._client(provider).ping(model)
                row["ok"] = True
            except Exception as ex:
                row["error"] = str(ex)[:300]
            out.append(row)
        return out

    def catalog(self, suggested: dict) -> list:
        """Every provider that is set up, with its models. On Vertex AI the catalog lists more than a project and
        region can use, so each model gets one tiny call and is marked by whether it really answered."""
        out = []
        for p in PROVIDERS:
            pid = p["id"]
            if pid == VERTEX_CLAUDE and not self.cfg.get("claude_on_vertex"):
                continue
            if p["auth"] == "key" and not key_for(pid, self.keys_path)[0]:
                continue
            if pid == CUSTOM and not self.cfg.get("base_url"):
                continue
            group = {"provider": pid, "error": "", "models": []}
            out.append(group)
            try:
                c = self._client(pid)
                try:
                    names = c.models()
                except AiError as ex:
                    names, group["error"] = [], t("The provider returned no list, so known names are shown. {error}", error=ex)
                names = list(dict.fromkeys(names or suggested.get(pid, [])))
                chosen = [m for which in ("fast", "strong") for q, m in [self.stage(which)] if q == pid and m]
                names += [m for m in chosen if m not in names]
                if p["auth"] != "gcp":           # these lists are already limited to what the key may use
                    group["models"] = [{"id": n, "ok": True, "note": ""} for n in names]
                    continue

                def probe(name):
                    try:
                        c.ping(name)
                        return {"id": name, "ok": True, "note": ""}
                    except Exception as ex:
                        busy = getattr(ex, "busy", False)       # it exists, it is only loaded right now
                        return {"id": name, "ok": busy, "note": str(ex)[:200]}

                found = {m["id"]: m for m in pmap(probe, names, 8)}
                group["models"] = sorted((found[n] for n in names), key=lambda m: not m["ok"])
            except Exception as ex:
                group["error"] = str(ex)[:300]
        return out


def gemini_function(generate, cfg) -> Engine:
    """An engine over a bare generate(model, body) function. Used by tests and local fakes."""
    return Engine({**cfg, "provider_fast": VERTEX, "provider_strong": VERTEX}, clients={VERTEX: Gemini(generate)})
