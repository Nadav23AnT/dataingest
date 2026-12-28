"""Folder decisions the user saved; applied automatically on later runs."""
import json
import os


def load(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f).get("folders", {})
    except (OSError, ValueError):
        return {}


def save(path: str, folders: dict):
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"folders": folders}, f, ensure_ascii=False, indent=2)


def match(folders: dict, file_path: str):
    """Action of the closest saved folder that contains the file, or None."""
    low = os.path.normcase(file_path)
    best, action = -1, None
    for folder, act in folders.items():
        f = os.path.normcase(folder).rstrip("\\/") + os.sep
        if low.startswith(f) and len(f) > best:
            best, action = len(f), act
    return action
