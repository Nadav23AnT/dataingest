"""Every provider against a local server that checks the request and answers in that provider's shape."""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app import ai, config, providers

CARDS = [{"id": 1, "path": "/a/x.txt", "name": "x.txt", "ext": ".txt", "size": 10, "snippet": "text"},
         {"id": 2, "path": "/a/y.txt", "name": "y.txt", "ext": ".txt", "size": 10, "snippet": "text"}]


@pytest.fixture
def web():
    seen, script = [], []

    class H(BaseHTTPRequestHandler):
        def _go(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or "null")
            seen.append((self.path, dict(self.headers), body))
            status, headers, out = script.pop(0)(body) if len(script) > 1 else script[0](body)
            raw = json.dumps(out).encode()
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        do_GET = do_POST = _go

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}", seen, script
    srv.shutdown()


def answers(cards):
    return [{"id": c["id"], "decision": "keep", "confidence": 0.9, "reason": "r", "doc_type": "d", "topic": "t", "subtopic": "s"} for c in cards]


def chat_reply(body):
    cards = json.loads(body["messages"][1]["content"])
    return 200, {}, {"choices": [{"message": {"content": json.dumps({"items": answers(cards)})}}], "usage": {"prompt_tokens": 7, "completion_tokens": 3}}


def claude_reply(body):
    cards = json.loads(body["messages"][0]["content"])
    return 200, {}, {"content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": json.dumps({"items": answers(cards)})}],
                     "stop_reason": "end_turn", "usage": {"input_tokens": 7, "output_tokens": 3}}


def engine(client, **cfg):
    return providers.Engine({"provider_fast": "custom", "provider_strong": "custom", "model_fast": "m", "model_strong": "m", **cfg},
                            clients={"custom": client})


def test_openai_compatible(web):
    base, seen, script = web
    script.append(chat_reply)
    got, calls, tin, tout = ai.judge(engine(providers.OpenAICompatible(base + "/v1", "sk-1")), "fast", CARDS)
    assert set(got) == {1, 2} and (calls, tin, tout) == (1, 7, 3)
    path, headers, body = seen[0]
    assert path == "/v1/chat/completions" and headers["Authorization"] == "Bearer sk-1"
    assert body["response_format"] == {"type": "json_object"} and "JSON" in body["messages"][0]["content"]


def test_a_model_that_refuses_temperature(web):
    base, seen, script = web
    script += [lambda b: (400, {}, {"error": {"message": "Unsupported value: 'temperature'"}}), chat_reply]
    got, *_ = ai.judge(engine(providers.OpenAICompatible(base)), "fast", CARDS)
    assert set(got) == {1, 2} and "temperature" not in seen[1][2]


def test_claude(web):
    base, seen, script = web
    script += [lambda b: (400, {}, {"error": {"message": "output_config.effort is not supported for this model"}}), claude_reply]
    e = engine(providers.Claude.anthropic("key-1", base))
    assert set(ai.judge(e, "fast", CARDS)[0]) == {1, 2}
    path, headers, body = seen[-1]
    low = {k.lower(): v for k, v in headers.items()}
    assert path == "/messages" and low["x-api-key"] == "key-1" and body["model"] == "m"
    schema = body["output_config"]["format"]["schema"]
    assert schema["additionalProperties"] is False and schema["properties"]["items"]["items"]["additionalProperties"] is False
    assert "tool_choice" not in body and "effort" not in body["output_config"]
    ai.judge(e, "fast", CARDS)
    assert len(seen) == 3                       # it remembered, no second refused call


def test_busy_provider_slows_down_and_recovers(web):
    base, seen, script = web
    script += [lambda b: (429, {"Retry-After": "0"}, {"error": {"message": "slow down"}})] * 2 + [chat_reply]
    e = engine(providers.OpenAICompatible(base), ai_workers=8)
    assert set(ai.judge(e, "fast", CARDS)[0]) == {1, 2}
    assert len(seen) == 3 and 2 <= e.throttle.limit < 8


def test_no_credit_or_bad_key_stops_at_once(web):
    base, seen, script = web
    script.append(lambda b: (401, {}, {"error": {"message": "invalid key"}}))
    with pytest.raises(providers.AiError, match="401"):
        ai.judge(engine(providers.OpenAICompatible(base)), "fast", CARDS)
    assert len(seen) == 1


def test_one_bad_file_does_not_sink_its_batch(web):
    base, seen, script = web

    def reply(body):
        cards = json.loads(body["messages"][1]["content"])
        if any(c["id"] == 3 for c in cards):
            return 200, {}, {"choices": [{"message": {"content": "sorry, I can not"}}]}
        return chat_reply(body)

    script.append(reply)
    files = [{**CARDS[0], "id": i} for i in range(1, 9)]
    got, *_ = ai.judge(engine(providers.OpenAICompatible(base)), "fast", files)
    assert set(got) == set(range(1, 9))
    assert [i for i in got if ai.final(got[i], "balanced") == "ask"] == [3]


def test_keys_and_settings(tmp_path, monkeypatch):
    path = str(tmp_path / "keys.json")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    providers.save_key(path, "deepseek", " sk-secret ")
    assert providers.key_for("deepseek", path) == ("sk-secret", "saved")
    assert "sk-secret" not in json.dumps(providers.describe(path))
    if os.name != "nt":
        assert os.stat(path).st_mode & 0o077 == 0
    monkeypatch.setenv("DEEPSEEK_API_KEY", "from-env")
    assert providers.key_for("deepseek", path) == ("from-env", "env")
    providers.save_key(path, "deepseek", "")
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    with pytest.raises(providers.AiError, match="DEEPSEEK_API_KEY"):
        providers.client("deepseek", {}, path)
    cfg_path = str(tmp_path / "config.json")
    cfg = config.save(cfg_path, {"ai_workers": 9999, "provider_fast": "deepseek", "base_url": "http://localhost:11434/v1/"})
    assert cfg["ai_workers"] == 128 and cfg["base_url"] == "http://localhost:11434/v1"
    with pytest.raises(ValueError):
        config.save(cfg_path, {"provider_fast": "nope"})


def test_vertex_addresses():
    cfg = {"project": "p"}
    assert providers.vertex_base(cfg, "global", "anthropic").startswith("https://aiplatform.googleapis.com/v1/projects/p/locations/global/")
    assert providers.vertex_base(cfg, "eu", "anthropic").startswith("https://aiplatform.eu.rep.googleapis.com/")
    assert providers.vertex_base(cfg, "me-west1", "google").startswith("https://me-west1-aiplatform.googleapis.com/")
