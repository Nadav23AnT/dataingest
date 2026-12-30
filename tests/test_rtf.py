from app.extract import MAX_CHARS, extract, needs_parser


def test_rtf_formatting_and_length_limit(tmp_path):
    path = tmp_path / "report.rtf"
    path.write_bytes(br"{\rtf1\ansi Quarterly \b report\b0  for the finance team.\par " + b"x" * MAX_CHARS + b"}")
    text, problem = extract(path, ".rtf")
    assert problem is None
    assert text.startswith("Quarterly report for the finance team.\n")
    assert len(text) == MAX_CHARS
    assert needs_parser(".rtf")


def test_rtf_hebrew_codepage_and_unicode(tmp_path):
    path = tmp_path / "report.rtf"
    phrase = "שלום עולם " * 4
    escaped = "".join("\\'%02x" % byte for byte in phrase.encode("cp1255"))
    markup = r"{\rtf1\ansi\ansicpg1255 " + escaped + r"\u1513?\u1500?\u1493?\u1501?}"
    path.write_bytes(markup.encode("ascii"))
    assert extract(path, ".rtf") == (phrase + "שלום", None)


def test_rtf_missing_or_empty_document(tmp_path):
    path = tmp_path / "report.rtf"
    path.write_bytes(b"plain text with an RTF extension" * 3)
    assert extract(path, ".rtf") == (None, "corrupt")
    path.write_bytes(br"{\rtf1\ansi }")
    assert extract(path, ".rtf") == (None, "no_text")
