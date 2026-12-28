"""Version and draft detection from file names only."""
import re

_FINAL = r"final|סופית|סופי"
_DRAFT = r"draft|wip|טיוטה|טיוטא|טיוטת|לא סופי|להערות"
_MARKERS = re.compile(
    r"\(\s*\d+\s*\)"                         # (1), (2)
    r"|(?<![a-zא-ת])(?:v|ver|rev|גרסה|גירסה)[\s._-]*\d+(?:\.\d+)?"   # v3, גרסה 2
    r"|copy of|עותק של|[-–]\s*copy|[-–]\s*עותק|\bcopy\b"
    rf"|{_DRAFT}|{_FINAL}",
    re.IGNORECASE)
_DRAFT_RE = re.compile(_DRAFT, re.IGNORECASE)
_FINAL_RE = re.compile(_FINAL, re.IGNORECASE)
_NOT_FINAL = re.compile(r"לא סופי", re.IGNORECASE)
_SEP = re.compile(r"[\s._\-–]+")


def stem(name: str) -> str:
    dot = name.rfind(".")
    return name[:dot] if dot > 0 else name


def base_key(name: str) -> str:
    """The name with version/draft/copy markers removed."""
    s = _MARKERS.sub(" ", stem(name).casefold())
    return _SEP.sub(" ", s).strip()


def has_marker(name: str) -> bool:
    return bool(_MARKERS.search(stem(name)))


def is_draft(name: str) -> bool:
    return bool(_DRAFT_RE.search(stem(name)))


def is_final(name: str) -> bool:
    s = stem(name)
    return bool(_FINAL_RE.search(s)) and not _NOT_FINAL.search(s)


def pick_latest(members):
    """members: [(mtime, id, name)]. Prefer a file named final, then the newest."""
    return max(members, key=lambda m: (is_final(m[2]), not is_draft(m[2]), m[0] or 0))
