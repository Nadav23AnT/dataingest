"""Write THIRD-PARTY-LICENSES.txt from the packages installed in the build environment.

Run it with the Python that builds the binary:  python tools/third_party_licenses.py OUT
"""
import importlib.metadata as metadata
import re
import sys
from pathlib import Path

HERE = Path(__file__).parent / "licenses"
LICENSE_FILE = re.compile(r"(?i)^(licen[cs]es?|copying|notice|authors)([._-].*)?$")
# Packages whose wheel has no licence text; extra.txt carries it by hand.
BY_HAND = {"clr-loader", "proxy-tools"}
SKIP = {"pip"}


def read(path):
    return Path(path).read_text(encoding="utf-8", errors="replace").strip()


def package_texts(dist):
    texts = []
    for f in dist.files or []:
        if LICENSE_FILE.match(f.name) and f.suffix not in (".py", ".pyc"):
            path = Path(dist.locate_file(f))
            if path.is_file() and read(path) not in texts:
                texts.append(read(path))
    return texts


def declared(meta):
    value = meta.get("License-Expression") or (meta.get("License") or "").split("\n")[0]
    if not value:
        value = "; ".join(c.split(" :: ")[-1] for c in meta.get_all("Classifier", [])
                          if c.startswith("License"))
    return value or "not stated in the package metadata"


def section(title, body):
    return f"{'=' * 78}\n{title}\n{'=' * 78}\n\n{body}\n"


def main(out):
    parts = ["Third-party software in the Siftgrove programs. Each part keeps its own license.\n"]
    missing = []
    dists = {re.sub(r"[-_.]+", "-", d.metadata["Name"]).lower(): d for d in metadata.distributions()}
    for name in sorted(set(dists) - SKIP):
        dist = dists[name]
        texts = package_texts(dist)
        if not texts and name not in BY_HAND:
            missing.append(name)
        body = "\n\n".join(texts) or "The package ships no license text. See the notes added by hand below."
        parts.append(section(f"{dist.metadata['Name']} {dist.version} ({declared(dist.metadata)})", body))
    if missing:
        sys.exit("No license text for: " + ", ".join(missing) + ". Add it to tools/licenses/extra.txt.")

    base = Path(sys.base_prefix)
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    for path in (base / "LICENSE.txt", base / "lib" / f"python{version}" / "LICENSE.txt"):
        if path.is_file():
            parts.append(section(f"Python {sys.version.split()[0]}", read(path)))
            break
    else:
        sys.exit("Python's LICENSE.txt was not found.")

    parts.append(section("Added by hand", read(HERE / "extra.txt")))
    parts.append(section("GNU Lesser General Public License 2.1 (for libiconv)", read(HERE / "LGPL-2.1.txt")))
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text("\n".join(parts), encoding="utf-8")
    print(f"Wrote {out}: {len(dists.keys() - SKIP)} packages")


if __name__ == "__main__":
    main(sys.argv[1])
