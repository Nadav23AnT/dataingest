"""Version and draft detection from file names only."""
import re

# Other languages match whole words only: a letter of any script may not touch them.
# Accented letters also accept the decomposed form (NFD) that macOS gives names.
_L = r"[^\W\d_]"
_FINAL = (r"final|סופית|סופי"
          rf"|(?<!{_L})(?:definitiv[oa]s?|d(?:é|e\u0301)finiti(?:f|ve)s?"      # es, fr
          rf"|endg(?:ü|u\u0308)ltig\w*|окончательн(?:\w|\u0306)*|финальн(?:\w|\u0306)*)(?!{_L})")    # de, ru
_DRAFT = (r"draft|wip|טיוטה|טיוטא|טיוטת|לא סופי|להערות"
          rf"|(?<!{_L})(?:borrador(?:es)?|brouillons?|entwurf|черновик\w*"     # es, fr, de, ru
          rf"|(?:ال)?مسو\u0651?دة)(?!{_L})")                                    # ar
_MARKERS = re.compile(
    r"\(\s*\d+\s*\)"                         # (1), (2)
    r"|(?<![a-zא-ת])(?:v|ver|rev|גרסה|גירסה)[\s._-]*\d+(?:\.\d+)?"   # v3, גרסה 2
    rf"|(?<!{_L})(?:versi(?:ó|o\u0301?)n|верси[яи])[\s._-]*\d+(?:\.\d+)?"    # versión 2, версия 2
    r"|copy of|עותק של|[-–]\s*copy|[-–]\s*עותק|\bcopy\b"
    rf"|[-–—]\s*(?:copia|copie|kopie|копия)(?!{_L})"                      # Windows: x - Kopie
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
