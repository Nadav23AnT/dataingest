"""Accounts, OpenRouter, Bedrock, and the three targets, against local stand-ins."""
import hashlib
import base64
import io
import json
import os
import sqlite3
import threading
import time
import urllib.parse
import urllib.request

import pytest
from test_providers import CARDS, answers, web  # noqa: F401  (web is a fixture)

from app import accounts, ai, config, export, providers, scanner, targets
from app.upload import UploadError

MODELS = {"data": [
    {"id": "a/cheap", "architecture": {"output_modalities": ["text"]}, "pricing": {"prompt": "0.0000001", "completion": "0.0000004"},
     "supported_parameters": ["temperature", "structured_outputs", "response_format", "reasoning"], "reasoning": {"mandatory": False}},
    {"id": "b/old", "architecture": {"output_modalities": ["text"]}, "pricing": {"prompt": "-1", "completion": "-1"}, "supported_parameters": []},
    {"id": "c/picture", "architecture": {"output_modalities": ["image", "text"]}, "pricing": {}}]}


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setitem(accounts.STORE, "dir", str(tmp_path))
    for k in list(os.environ):
        if k.startswith("AWS_") or k.startswith("SIFTGROVE_") or k.endswith("_API_KEY"):
            monkeypatch.delenv(k)
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "none"))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "none"))
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    return tmp_path


def run_with(client, provider):
    e = providers.Engine({"provider_fast": provider, "provider_strong": provider, "model_fast": "a/cheap", "model_strong": "a/cheap"}, clients={provider: client})
    return ai.judge(e, "fast", CARDS)[0]


def test_openrouter(web):
    base, seen, script = web

    def reply(body):
        if body is None:
            return 200, {}, MODELS
        cards = json.loads(body["messages"][1]["content"])
        return 200, {}, {"choices": [{"message": {"content": json.dumps({"items": answers(cards)})}}], "usage": {"prompt_tokens": 7, "completion_tokens": 3}}
    script.append(reply)
    c = providers.OpenRouter(base, "k")
    assert c.models() == [{"id": "a/cheap", "price": [0.1, 0.4]}, {"id": "b/old", "price": None}]
    assert [p for p, *_ in seen] == ["/key", "/models"]              # the list is public, so the key is proven first
    assert set(run_with(c, "openrouter")) == {1, 2}
    body = seen[-1][2]
    assert body["provider"] == {"data_collection": "deny", "require_parameters": True}
    assert body["reasoning"] == {"effort": "none"} and body["response_format"]["type"] == "json_schema"
    c.complete("b/old", "system", json.dumps(CARDS), {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {}}})
    body = seen[-1][2]
    assert "response_format" not in body and "temperature" not in body and "JSON Schema" in body["messages"][0]["content"]


def test_openrouter_error_inside_a_good_answer(web):
    base, _, script = web
    script.append(lambda b: (200, {}, {"error": {"code": 429, "message": "slow"}}))
    with pytest.raises(providers.AiError) as ex:
        providers.OpenRouter(base, "k").ping("x")
    assert ex.value.busy


def test_gemini_key(web):
    base, seen, script = web

    def reply(body):
        if body is None:
            return 200, {}, {"models": [{"name": f"models/{n}", "supportedGenerationMethods": m} for n, m in
                                        (("gemini-9-flash", ["generateContent"]), ("gemini-9-image", ["generateContent"]), ("embedding-1", ["embedContent"]))]}
        cards = json.loads(body["contents"][0]["parts"][0]["text"])
        return 200, {}, {"candidates": [{"content": {"parts": [{"text": json.dumps(answers(cards))}]}}]}
    script.append(reply)
    c = providers.Gemini.with_key("k", base)
    assert c.models() == ["gemini-9-flash"] and set(run_with(c, "gemini")) == {1, 2}
    assert seen[-1][1].get("x-goog-api-key", seen[-1][1].get("X-Goog-Api-Key")) == "k" and "key=" not in seen[-1][0]


class Runtime:
    """Bedrock with one old model that refuses a schema and a temperature."""

    def __init__(self):
        self.calls = []

    def converse(self, **body):
        from botocore.exceptions import ClientError
        self.calls.append(body)
        for field, word in (("outputConfig", "schema"), ("inferenceConfig", "temperature")):
            if field in body and body["modelId"] == "a/cheap":
                raise ClientError({"Error": {"Code": "ValidationException", "Message": f"{word} is not supported"}}, "Converse")
        cards = json.loads(body["messages"][0]["content"][0]["text"])
        return {"stopReason": "end_turn", "usage": {"inputTokens": 5, "outputTokens": 2}, "output": {"message": {"content": [
            {"reasoningContent": {}}, {"text": "Here it is: " + json.dumps({"items": answers(cards)})}]}}}


def test_bedrock_learns_what_a_model_supports():
    r = Runtime()
    c = providers.Bedrock(r)
    assert set(run_with(c, "bedrock")) == {1, 2}
    n = len(r.calls)
    assert set(run_with(c, "bedrock")) == {1, 2} and len(r.calls) == n + 1


def test_bedrock_catalog():
    class Catalog:
        def list_foundation_models(self, **_):
            def m(i, kinds, status="ACTIVE", inp=("TEXT",)):
                return {"modelId": i, "inferenceTypesSupported": kinds, "inputModalities": list(inp), "modelLifecycle": {"status": status}}
            return {"modelSummaries": [m("direct", ["ON_DEMAND"]), m("profiled", ["INFERENCE_PROFILE"]), m("old", ["ON_DEMAND"], "LEGACY")]}

        def list_inference_profiles(self, nextToken=None, **_):
            if not nextToken:
                return {"nextToken": "2", "inferenceProfileSummaries": [{"inferenceProfileId": "us.profiled", "models": [{"modelArn": "arn:aws:bedrock:us-east-1::foundation-model/profiled"}]}]}
            return {"inferenceProfileSummaries": [{"inferenceProfileId": "us.picture", "models": [{"modelArn": "arn:x/picture"}]}]}
    assert providers.Bedrock(None, Catalog()).models() == ["direct", "us.profiled"]


def test_service_choice(tmp_path):
    p = str(tmp_path / "c.json")
    (tmp_path / "c.json").write_text(json.dumps({"provider_fast": "deepseek", "provider_strong": "deepseek", "model_fast": "m", "model_strong": "n"}))
    old = config.load(p)
    assert (old["ai_service"], old["other_provider"], old["model_fast"]) == ("other", "deepseek", "m")
    cfg = config.save(p, {"ai_service": "openrouter"})
    assert cfg["provider_fast"] == "openrouter" and cfg["model_fast"] == ""
    groups = [{"provider": "openrouter", "models": [{"id": i, "ok": True} for i in ("z/other", "anthropic/claude-sonnet-5.6", "google/gemini-3.5-flash-lite")]}]
    cfg = config.save(p, config.recommend(cfg, groups))
    assert (cfg["model_fast"], cfg["model_strong"]) == ("google/gemini-3.5-flash-lite", "anthropic/claude-sonnet-5.6")
    assert config.save(p, {"s3_bucket": "my-bucket/x/"})["s3_bucket"] == "s3://my-bucket/x"
    for bad in ({"s3_bucket": "gs://b"}, {"local_dir": "relative"}, {"bq_dataset": "a-b; DROP"}, {"ai_service": "nope"}):
        with pytest.raises(ValueError):
            config.save(p, bad)


# ---- accounts ----
def test_google_file_is_checked_and_private(store):
    for bad in ("", "[]", '{"type":"external_account","credential_source":{"executable":{"command":"x"}}}', '{"type":"service_account"}'):
        with pytest.raises(ValueError):
            accounts.save_google_file(bad)
    good = {"type": "service_account", "private_key": "k", "client_email": "a@b", "project_id": "p", "token_uri": "https://evil.example"}
    assert accounts.save_google_file(json.dumps(good)) == "p"
    saved = json.loads((store / accounts.GOOGLE).read_text())
    assert saved["token_uri"] == accounts.TOKEN_URL
    if os.name != "nt":
        assert os.stat(store / accounts.GOOGLE).st_mode & 0o077 == 0
    accounts.google_forget()
    assert not (store / accounts.GOOGLE).exists()


def test_google_browser_sign_in(web, store, monkeypatch):
    base, seen, script = web
    script.append(lambda b: (200, {}, {}))
    posted = {}

    class R:
        status_code = 200

        @staticmethod
        def json():
            claims = base64.urlsafe_b64encode(json.dumps({"email": "me@example.com"}).encode()).decode().rstrip("=")
            return {"refresh_token": "r", "scope": "openid " + accounts.SCOPES[0], "id_token": f"h.{claims}.s"}
    import requests
    monkeypatch.setattr(requests, "post", lambda url, **kw: posted.update(kw["data"], url=url) or R)
    monkeypatch.setenv("SIFTGROVE_GOOGLE_CLIENT_ID", "cid")
    urls = []
    s = accounts.GoogleSignIn(open_browser=urls.append)
    s.start()
    q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(urls[0]).query).items()}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with pytest.raises(urllib.error.HTTPError):                     # another site cannot slip in its own code
        opener.open(q["redirect_uri"] + "/?code=evil&state=guess")
    assert s.running and not posted
    opener.open(f"{q['redirect_uri']}/?code=good&state={q['state']}").read()
    end = time.time() + 10
    while s.running and time.time() < end:
        time.sleep(0.05)
    assert not s.error and posted["code"] == "good" and posted["url"] == accounts.TOKEN_URL
    assert base64.urlsafe_b64encode(hashlib.sha256(posted["code_verifier"].encode()).digest()).decode().rstrip("=") == q["code_challenge"]
    saved = json.loads((store / accounts.GOOGLE).read_text())
    assert saved["refresh_token"] == "r" and saved["account"] == "me@example.com"
    assert accounts.google_credentials("proj").quota_project_id == "proj"


def test_no_google_client_says_so():
    if accounts.google_client() is None:
        with pytest.raises(ValueError):
            accounts.GoogleSignIn().start()


def test_aws_keys(store):
    assert accounts.aws_session({}).get_credentials() is None
    with pytest.raises(ValueError):
        accounts.save_aws("short", "x")
    accounts.save_aws(" AKIAIOSFODNN7EXAMPLE ", " secret ", "")
    c = accounts.aws_session({"aws_region": "eu-west-1"})
    assert c.get_credentials().access_key == "AKIAIOSFODNN7EXAMPLE" and c.region_name == "eu-west-1"
    accounts.aws_client({"aws_region": "eu-west-1"}, "s3")            # together with the system's certificates
    accounts.aws_forget()
    assert accounts.aws_session({}).get_credentials() is None


# ---- targets ----
def test_s3_errors_say_whether_to_wait():
    from botocore.exceptions import ClientError

    class C:
        def __init__(self, code, status):
            self.a = code, status

        def put_object(self, **_):
            raise ClientError({"Error": {"Code": self.a[0], "Message": "m"}, "ResponseMetadata": {"HTTPStatusCode": self.a[1]}}, "PutObject")
    for code, status, busy in (("SlowDown", 503, True), ("AccessDenied", 403, False)):
        with pytest.raises(UploadError) as ex:
            targets.S3(C(code, status)).put_text("b", "n", "x")
        assert ex.value.busy is busy


def upload(run, cfg, store):
    run.start_upload(cfg, store)
    run._thread.join(60)
    assert not run.error, run.error


def make_run(tmp_path):
    src = tmp_path / "src" / "HR"
    src.mkdir(parents=True)
    for i in range(5):
        (src / f"Policy {i} גרסה.txt").write_text(f"policy number {i} " * 40, encoding="utf-8")
    run = scanner.Run([str(tmp_path / "src")], ["text"], "balanced", str(tmp_path / "run.sqlite"))
    run.start()
    end = time.time() + 60
    while run.phase not in ("done", "stopped", "error") and time.time() < end:
        time.sleep(0.05)
    return run


def test_folder_target_gives_a_ready_database(tmp_path):
    run, out = make_run(tmp_path), tmp_path / "out"
    cfg = {**config.DEFAULTS, "target": "local", "local_dir": str(out)}
    with pytest.raises(ValueError):
        run.start_upload({**cfg, "local_dir": str(tmp_path / "src" / "inside")}, targets.Folder())
    upload(run, cfg, targets.Folder())
    upload(run, cfg, targets.Folder())                                 # again: the same rows, not more
    db = sqlite3.connect(out / targets.DB_NAME)
    rows = db.execute("SELECT file_uri FROM documents").fetchall()
    assert len(rows) == 5 and all(os.path.isfile(r[0]) for r in rows)
    assert not [f for _, _, fs in os.walk(out) for f in fs if f.startswith(".siftgrove-")]
    for step in export.steps_for(run.delivery, cfg, run.run_id):
        db.execute(step["sql"]).fetchall()
    assert db.execute(export.sqlite_steps(run.delivery["collections"])[0]["sql"]).fetchone()[1] == 5
    db.close()


def test_aws_target_addresses_and_sql(tmp_path):
    run, put = make_run(tmp_path), {}

    class Client:
        def put_object(self, Bucket, Key, Body, **_):
            put[f"s3://{Bucket}/{Key}"] = Body
    cfg = {**config.DEFAULTS, "target": "aws", "s3_bucket": "s3://b/pre"}
    upload(run, cfg, targets.S3(Client()))
    manifest = next(v for k, v in put.items() if "documents-" in k).decode()
    assert all(json.loads(r)["file_uri"] in put for r in manifest.splitlines())
    steps = export.steps_for(run.delivery, cfg, run.run_id)
    text = "\n".join(s["sql"] for s in steps)
    assert ";" not in text and "LOCATION 'gs:" not in text                    # Athena takes one statement at a time
    assert run.delivery["manifest"].startswith("s3://b/pre/manifest/") and "MERGE INTO ingest.documents" in text
