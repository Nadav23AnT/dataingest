"""Layer 1: free, local rules. Pure functions, no AI and no network."""
import fnmatch

FILE_TYPES = {
    "pdf": [".pdf"],
    "word": [".docx", ".doc", ".rtf", ".odt"],
    "excel": [".xlsx", ".xls", ".csv", ".ods"],
    "ppt": [".pptx", ".ppt", ".odp"],
    "text": [".txt", ".md"],
    "mail": [".msg", ".eml"],
    "images": [".tif", ".tiff", ".jpg", ".jpeg", ".png"],
    "archives": [".zip"],
}

SKIP_DIRS = {
    "windows", "program files", "program files (x86)", "programdata", "appdata",
    "system volume information", "recovery", "node_modules", ".git", "__pycache__",
    ".venv", "venv", ".cache", ".idea", ".vscode",
}

JUNK_PATTERNS = [
    "~$*", "~*.tmp", "*.tmp", "*.temp", ".~lock.*#", "thumbs.db", "desktop.ini",
    ".ds_store", "*.lnk", "*.crdownload", "*.part", "*.partial", "*.bak", "~wrl*.tmp",
]

ATTR_HIDDEN = 0x2
ATTR_SYSTEM = 0x4
ATTR_OFFLINE = 0x1000
ATTR_RECALL_ON_OPEN = 0x40000
ATTR_RECALL_ON_DATA_ACCESS = 0x400000
CLOUD_ONLY = ATTR_OFFLINE | ATTR_RECALL_ON_OPEN | ATTR_RECALL_ON_DATA_ACCESS

OLE = bytes.fromhex("d0cf11e0a1b11ae1")
ZIP = (b"PK\x03\x04", b"PK\x05\x06")
MAGIC = {
    ".pdf": (b"%PDF",),
    ".docx": ZIP, ".xlsx": ZIP, ".pptx": ZIP, ".zip": ZIP,
    ".odt": ZIP, ".ods": ZIP, ".odp": ZIP,
    ".doc": (OLE,), ".xls": (OLE,), ".ppt": (OLE,), ".msg": (OLE,),
}


def skip_dir(name: str, attrs: int = 0):
    """Return a reason to skip a directory, or None to walk into it."""
    low = name.casefold()
    if low in SKIP_DIRS or low.startswith("$"):
        return "system_dir"
    if attrs & ATTR_HIDDEN and attrs & ATTR_SYSTEM:
        return "system_dir"
    return None


def classify(name: str, size: int, attrs: int, selected_exts: set):
    """Decide from metadata only. Returns (state, reason) or None if undecided."""
    low = name.casefold()
    if any(fnmatch.fnmatchcase(low, p) for p in JUNK_PATTERNS):
        return ("excluded", "temp_or_system")
    if attrs & ATTR_HIDDEN and attrs & ATTR_SYSTEM:
        return ("excluded", "temp_or_system")
    dot = low.rfind(".")
    ext = low[dot:] if dot > 0 else ""
    if ext not in selected_exts:
        return ("excluded", "type_not_selected")
    if size == 0:
        return ("excluded", "empty")
    if attrs & CLOUD_ONLY:
        return ("review", "cloud_only")
    return None


def check_header(path: str, ext: str):
    """Open the file and compare its first bytes to its extension."""
    magic = MAGIC.get(ext)
    if not magic:
        return None
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except PermissionError:
        return ("failed", "no_access")
    except OSError:
        return ("failed", "unreadable")
    if not any(head.startswith(m) for m in magic):
        if magic is ZIP and ext != ".zip" and head.startswith(OLE):
            return ("review", "password_protected")  # encrypted Office files are OLE containers
        return ("review", "header_mismatch")
    return None
