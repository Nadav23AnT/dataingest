"""Fail when a built binary holds something it must not, or lacks its license files.

Run it with the Python that has PyInstaller:  python tools/check_binary.py dist/Siftgrove
"""
import re
import sys

from PyInstaller.archive.readers import CArchiveReader

# GNU Readline and GDBM are GPL; test tools have no place in a release.
GPL = re.compile(r"(?i)(readline|libhistory|gdbm)")
TEST_TOOLS = {"pytest", "_pytest", "pluggy", "iniconfig"}
REQUIRED = {"LICENSE", "NOTICE", "THIRD-PARTY-LICENSES.txt"}


def main(path):
    archive = CArchiveReader(path)
    names = [n.replace("\\", "/") for n in archive.toc]
    modules = []
    for name in archive.toc:
        if name.endswith(".pyz"):
            modules += archive.open_embedded_archive(name).toc
    if not modules:
        sys.exit("No Python modules found in the binary, so it cannot be checked.")
    # Only files can be the GNU libraries; Python has its own modules with such names.
    bad = sorted({n for n in names if GPL.search(n)})
    bad += sorted({n for n in names + modules if re.split(r"[./]", n)[0] in TEST_TOOLS})
    missing = sorted(REQUIRED - set(names))
    if bad or missing:
        sys.exit(f"Binary check failed. Must not be there: {bad}. Missing: {missing}.")
    print(f"Binary check passed: {len(names)} files, {len(modules)} modules.")


if __name__ == "__main__":
    main(sys.argv[1])
