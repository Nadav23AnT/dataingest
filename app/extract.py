"""Layer 2: local text extraction. Returns (text, problem); no network."""
import email
import email.policy

MAX_CHARS = 4000
MAX_ODF_BYTES = 8 * 1024 * 1024
TEXT_EXTS = {".txt", ".md", ".csv"}
NEEDS_TEXT = {".pdf", ".docx", ".pptx", ".txt", ".md"}
IMAGE_EXTS = {".tif", ".tiff", ".jpg", ".jpeg", ".png"}


def _decode(raw: bytes) -> str:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    for enc in ("utf-8-sig", "cp1255"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("latin-1")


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


def _opendocument(path):
    from xml.parsers import expat
    from zipfile import ZipFile

    with ZipFile(path) as archive:
        with archive.open("content.xml") as content:
            data = content.read(MAX_ODF_BYTES + 1)
    if len(data) > MAX_ODF_BYTES:
        return None, "too_large"

    # Writer, Calc and Impress all store visible text in paragraphs and headings.
    ns = "urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
    paragraphs = {ns + "p", ns + "h"}
    separators = {ns + "tab": "\t", ns + "line-break": "\n", ns + "s": " "}
    parts, size, depth = [], 0, 0

    def text(value):
        nonlocal size
        if depth and size < MAX_CHARS:
            value = value[:MAX_CHARS - size]
            parts.append(value)
            size += len(value)

    def start(name, attrs):
        nonlocal depth
        if name in paragraphs:
            depth += 1
        elif name in separators:
            text(separators[name])

    def end(name):
        nonlocal depth
        if name in paragraphs:
            text("\n")
            depth -= 1

    def reject_doctype(*args):
        raise ValueError("Unexpected document type in content.xml")

    parser = expat.ParserCreate(namespace_separator="}")
    parser.StartDoctypeDeclHandler = reject_doctype
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = text
    parser.Parse(data, True)
    return "".join(parts), None


def _eml(path):
    with open(path, "rb") as f:
        msg = email.message_from_binary_file(f, policy=email.policy.default)
    body = msg.get_body(preferencelist=("plain", "html"))
    return f"{msg.get('subject', '')}\n{body.get_content() if body else ''}", None


HANDLERS = {
    ".pdf": _pdf, ".docx": _docx, ".xlsx": _xlsx, ".pptx": _pptx, ".eml": _eml,
    ".odt": _opendocument, ".ods": _opendocument, ".odp": _opendocument,
}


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
                text, problem = _decode(f.read(64 * 1024)), None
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
