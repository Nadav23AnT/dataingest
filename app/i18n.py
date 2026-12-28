"""Interface languages. The English text in the code is the key; app/static/locales/<code>.json maps it to a language.

A text with no translation is shown in English, so a partial file already works. Adding a file adds the language.
"""
import json
import os

LOCALES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "locales")
DEFAULT = "en"
_state = {"language": DEFAULT, "catalog": {}}


def _read(code: str) -> dict:
    try:
        with open(os.path.join(LOCALES, code + ".json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def languages() -> list:
    """[{id, name in the language itself, English name, writing direction}], English first."""
    out = [{"id": DEFAULT, "name": "English", "english": "English", "dir": "ltr"}]
    for file in sorted(os.listdir(LOCALES)) if os.path.isdir(LOCALES) else []:
        code, ext = os.path.splitext(file)
        if ext == ".json":
            info = _read(code).get("_language", {})
            out.append({"id": code, "name": info.get("name", code), "english": info.get("english", code),
                        "dir": info.get("dir", "ltr")})
    return out


def use(code: str) -> dict:
    """Switch the language of messages from now on. Unknown codes fall back to English."""
    info = next((x for x in languages() if x["id"] == code), None) or languages()[0]
    _state.update(language=info["id"], catalog=_read(info["id"]) if info["id"] != DEFAULT else {})
    return info


def catalog() -> dict:
    return {k: v for k, v in _state["catalog"].items() if not k.startswith("_")}


def english_name(code: str) -> str:
    """For prompts. An empty code means the interface language."""
    code = code or _state["language"]
    return next((x["english"] for x in languages() if x["id"] == code), "English")


def t(text: str, **values) -> str:
    out = _state["catalog"].get(text) or text
    for k, v in values.items():
        out = out.replace("{" + k + "}", str(v))
    return out
