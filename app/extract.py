"""Layer 2: local text extraction. Returns (text, problem); no network."""
import codecs
import email
import email.policy
import re

from charset_normalizer import from_bytes

MAX_CHARS = 4000
READ_BYTES = 64 * 1024
TEXT_EXTS = {".txt", ".md", ".csv"}
NEEDS_TEXT = {".pdf", ".docx", ".rtf", ".pptx", ".txt", ".md"}
IMAGE_EXTS = {".tif", ".tiff", ".jpg", ".jpeg", ".png"}
HEBREW_MEDIAL_FINAL = re.compile(r"[\u05da\u05dd\u05df\u05e3\u05e5][\u05d0-\u05ea]+")


def _decode(raw: bytes) -> str:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    try:
        # A full read may end inside a character; only then is an unfinished tail allowed.
        return codecs.getincrementaldecoder("utf-8-sig")().decode(raw, final=len(raw) < READ_BYTES)
    except UnicodeDecodeError:
        pass

    try:
        fallback = raw.decode("cp1255")
    except UnicodeDecodeError:
        fallback = raw.decode("latin-1")
    else:
        # A final-form Hebrew letter followed by another letter in the same
        # word is unusual. One such word alone is not enough to switch encodings.
        if len(HEBREW_MEDIAL_FINAL.findall(fallback)) < 2:
            return fallback

    match = from_bytes(raw).best()
    if match is not None and match.encoding == "cp1251" and match.coherence >= 0.4:
        return str(match)
    return fallback


def _pdf(path):
    from pypdf import PdfReader
    reader = PdfReader(path)
    if reader.is_encrypted:
        try:
            if not reader.decrypt(""):
                return None, "password_protected"
        except Exception:
            return None, "password_protected"
    parts, size = [], 0
    for page in reader.pages[:5]:
        t = page.extract_text() or ""
        parts.append(t)
        size += len(t)
        if size > MAX_CHARS:
            break
    text = "\n".join(parts).strip()
    if len(text) < 30:
        return None, "scanned_no_text"
    return text, None


def _docx(path):
    from docx import Document
    out, size = [], 0
    for p in Document(path).paragraphs:
        if p.text.strip():
            out.append(p.text)
            size += len(p.text)
            if size > MAX_CHARS:
                break
    return "\n".join(out), None


def _rtf(path):
    from striprtf.striprtf import rtf_to_text
    with open(path, "rb") as f:
        raw = f.read()
    if not raw.startswith(br"{\rtf"):
        return None, "corrupt"
    # Preserve bytes one-to-one. The RTF parser handles code pages and Unicode escapes.
    return rtf_to_text(raw.decode("latin-1")), None


def _xlsx(path):
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        out = []
        for ws in wb.worksheets[:3]:
            out.append(f"[{ws.title}]")
            for row in ws.iter_rows(max_row=40, values_only=True):
                cells = [str(c) for c in row if c is not None]
                if cells:
                    out.append(" | ".join(cells))
        return "\n".join(out), None
    finally:
        wb.close()


def _pptx(path):
    from pptx import Presentation
    out = []
    for slide in list(Presentation(path).slides)[:15]:
        for shape in slide.shapes:
            if shape.has_text_frame and shape.text_frame.text.strip():
                out.append(shape.text_frame.text)
    return "\n".join(out), None


def _eml(path):
    with open(path, "rb") as f:
        msg = email.message_from_binary_file(f, policy=email.policy.default)
    body = msg.get_body(preferencelist=("plain", "html"))
    return f"{msg.get('subject', '')}\n{body.get_content() if body else ''}", None


HANDLERS = {".pdf": _pdf, ".docx": _docx, ".rtf": _rtf, ".xlsx": _xlsx, ".pptx": _pptx, ".eml": _eml}


def needs_parser(ext: str) -> bool:
    """Document formats go to a separate process; the rest is a plain read or nothing at all."""
    return ext in HANDLERS


def extract(path: str, ext: str):
    """(text, problem). Both None means this type has no local extractor yet."""
    try:
        if ext in IMAGE_EXTS:
            return None, "scanned_no_text"
        if ext in TEXT_EXTS:
            with open(path, "rb") as f:
                text, problem = _decode(f.read(READ_BYTES)), None
        elif ext in HANDLERS:
            text, problem = HANDLERS[ext](path)
        else:
            return None, None
    except PermissionError:
        return None, "no_access"
    except Exception:
        return None, "corrupt"
    if problem:
        return None, problem
    text = (text or "").strip()[:MAX_CHARS]
    if ext in NEEDS_TEXT and len(text) < 30:
        return None, "no_text"
    return text, None
