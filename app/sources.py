"""Saved scan sources. Today: folders (local, mapped or UNC). Stored as JSON."""
import json
import os
import uuid

from .i18n import t


def load(path: str) -> list:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def save(path: str, items: list):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)


def add(path: str, name: str, folder: str) -> dict:
    items = load(path)
    folder = os.path.abspath(folder)
    for it in items:
        if os.path.normcase(it["path"]) == os.path.normcase(folder):
            raise ValueError(t("This source is already on the list."))
    item = {"id": uuid.uuid4().hex[:8], "name": name.strip() or folder, "kind": "folder", "path": folder}
    items.append(item)
    save(path, items)
    return item


def remove(path: str, sid: str):
    save(path, [it for it in load(path) if it["id"] != sid])


def top_level(paths: list) -> list:
    """Drop duplicates and any folder that sits inside another selected folder."""
    norm = sorted({os.path.abspath(p) for p in paths}, key=len)
    out = []
    for p in norm:
        low = os.path.normcase(p).rstrip("\\/") + os.sep
        if not any(low.startswith(os.path.normcase(o).rstrip("\\/") + os.sep) for o in out):
            out.append(p)
    return out
