from zipfile import ZipFile

import pytest

from app import extract, rules


def write_document(path, contents):
    with ZipFile(path, "w") as archive:
        archive.writestr("content.xml", contents)
        archive.writestr("meta.xml", "<title>Not document text</title>")


@pytest.mark.parametrize("kind, ext", [("word", ".odt"), ("excel", ".ods"), ("ppt", ".odp")])
def test_opendocument(tmp_path, kind, ext):
    path = tmp_path / ("report" + ext)
    write_document(path, """<doc xmlns:t="urn:oasis:names:tc:opendocument:xmlns:text:1.0">
        <t:h>Quarterly report</t:h>
        <t:p>Sales <t:span>increased</t:span> by 10%.</t:p>
        <t:p>Region<t:tab/>Total<t:line-break/>צפון<t:s/>42</t:p>
    </doc>""")
    assert ext in rules.FILE_TYPES[kind]
    assert rules.check_header(path, ext) is None
    assert extract.needs_parser(ext)
    assert extract.extract(path, ext) == (
        "Quarterly report\nSales increased by 10%.\nRegion\tTotal\nצפון 42", None
    )


def test_broken_opendocument(tmp_path):
    path = tmp_path / "broken.odt"
    path.write_bytes(b"broken")
    assert rules.check_header(path, ".odt") == ("review", "header_mismatch")
    assert extract.extract(path, ".odt") == (None, "corrupt")
    write_document(path, "<!DOCTYPE doc><doc/>")
    assert extract.extract(path, ".odt") == (None, "corrupt")
    write_document(path, "<doc>")
    assert extract.extract(path, ".odt") == (None, "corrupt")


def test_opendocument_unpack_limit(tmp_path, monkeypatch):
    path = tmp_path / "large.ods"
    monkeypatch.setattr(extract, "MAX_ODF_BYTES", 100)
    write_document(path, "<doc>" + "x" * 100 + "</doc>")
    assert extract.extract(path, ".ods") == (None, "too_large")
