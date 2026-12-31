import pytest

from app.extract import extract


@pytest.mark.parametrize(("text", "encoding"), [
    ("на столе лежит документ с планом работ отдела за квартал", "cp1251"),
    ("רשימת מסמכים לדוגמה לבדיקת קריאה נכונה של טקסט בעברית", "cp1255"),
    ("שלום", "cp1255"),  # A short byte sequence can also be valid Cyrillic.
    ("A single byte outside Windows-1255: ÿ", "latin-1"),
    ("שלום, привет!", "utf-8-sig"),
    ("שלום, привет!", "utf-16"),
    ("filename,amount", "ascii"),
], ids=["russian", "hebrew", "ambiguous", "latin1", "utf8-bom", "utf16", "ascii"])
def test_plain_text_encoding(tmp_path, text, encoding):
    path = tmp_path / "sample.csv"
    path.write_bytes(text.encode(encoding))

    assert extract(path, ".csv") == (text, None)
