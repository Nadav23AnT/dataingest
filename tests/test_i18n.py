"""Every text the app can show has a translation in every complete language, with the same placeholders."""
import ast
import html
import json
import os
import re

import pytest

from app import ai, i18n

APP = os.path.dirname(i18n.__file__)
CODES = [x["id"] for x in i18n.languages() if x["id"] != "en"]


def read(*path):
    with open(os.path.join(APP, *path), encoding="utf-8") as f:
        return f.read()


def texts_in_code():
    out = set()
    for name in os.listdir(APP):
        if name.endswith(".py"):
            for node in ast.walk(ast.parse(read(name))):
                if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "t" and isinstance(node.args[0], ast.Constant):
                    out.add(node.args[0].value)
    js = read("static", "app.js")
    out |= {m.replace("\\'", "'") for m in re.findall(r"(?<![\w.])t\('((?:[^'\\]|\\.)*)'", js)}
    page = re.sub(r"<script.*?</script>|<title>.*?</title>", "", read("static", "index.html"), flags=re.S)
    out |= set(re.findall(r'data-t="([^"]*)"', page))
    out |= {html.unescape(m) for m in re.findall(r'(?:aria-label|placeholder)="([^"]*[a-z] [a-z][^"]*)"', page)}
    page = re.sub(r"<(\w+)[^>]*data-t=.*?</\1>|<(\w+)[^>]*translate=.no.*?</\2>", "", page, flags=re.S)
    for m in re.findall(r">([^<>]+)<", page):
        text = html.unescape(m).strip()
        if re.search(r"[a-z]", text) and text not in ("DataIngest", "(NadavChen)", "LinkedIn", "GitHub", "global", "eu", "us"):
            out.add(text)
    return out


@pytest.mark.parametrize("code", CODES)
def test_languages_are_complete(code):
    catalog = json.loads(read("static", "locales", code + ".json"))
    assert catalog["_language"]["dir"] in ("ltr", "rtl")
    missing = texts_in_code() - set(catalog)
    assert not missing, f"{code}: {sorted(missing)}"
    for key, value in catalog.items():
        if key != "_language":
            assert value.strip() and sorted(re.findall(r"{\w+}", key)) == sorted(re.findall(r"{\w+}", value)), key


def test_the_code_is_english():
    for path in (["static", "index.html"], ["static", "app.js"], *([n] for n in os.listdir(APP) if n.endswith(".py") and n != "versions.py")):
        assert not re.search("[\u0590-\u05ff]", read(*path)), path


def test_switching_and_prompt_language():
    try:
        assert i18n.use("he")["dir"] == "rtl" and i18n.t("Stop") != "Stop"
        assert i18n.t("no such text") == "no such text" and i18n.english_name("") == "Hebrew"
        assert i18n.use("xx")["id"] == "en" and i18n.t("Stop") == "Stop"
    finally:
        i18n.use("en")
    assert "sentence in Hebrew" in ai.prompt(ai.SYSTEM, {"labels_in": "Hebrew"})
    assert "{language}" not in ai.prompt(ai.SYSTEM + ai.COLLECTIONS_SYSTEM + ai.SPLIT_SYSTEM, {})
