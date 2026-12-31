import pytest

from app.extract import extract


@pytest.mark.parametrize("pad", ["", "x"])
def test_utf8_cut_inside_a_character(tmp_path, pad):
    path = tmp_path / "big.txt"
    path.write_bytes((pad + "שלום " * 20000).encode("utf-8"))

    text, problem = extract(str(path), ".txt")

    assert problem is None and text.startswith(pad + "שלום")
