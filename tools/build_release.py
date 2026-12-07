"""Build the release files of the Blender add-on into dist/:

    dist/materscan_import-<version>.zip   the extension (folder content at the zip root)
    dist/materscan_import.zip             same file, fixed name for "latest" links
    dist/index.json                       Blender extensions repository listing (API v1)
    dist/notes.md                         release notes, from CHANGELOG.md

    python3 tools/build_release.py [--tag vX.Y.Z]

With --tag the tag must match the version in blender_manifest.toml (the release workflow passes it).
Archive URL in index.json: the GitHub release asset of that version, so materscan.com/blender/index.json
can simply point (redirect) to the latest release.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import zipfile

try:
    import tomllib
except ImportError:  # Python < 3.11
    tomllib = None

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "materscan_import")
DIST = os.path.join(ROOT, "dist")
REPO = "materscan/materscan-import"


def manifest() -> dict:
    path = os.path.join(SRC, "blender_manifest.toml")
    if tomllib:
        with open(path, "rb") as fh:
            return tomllib.load(fh)
    out = {}
    for line in open(path, encoding="utf-8"):
        m = re.match(r'\s*(\w+)\s*=\s*(.+)$', line)
        if m:
            out[m.group(1)] = json.loads(m.group(2))
    return out


def build_zip(path: str) -> None:
    # fixed timestamps: the same sources always give the same bytes (same hash)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for root, dirs, files in os.walk(SRC):
            dirs[:] = sorted(d for d in dirs if d != "__pycache__" and not d.startswith("."))
            for name in sorted(files):
                if name.startswith(".") or name.endswith(".pyc"):
                    continue
                full = os.path.join(root, name)
                info = zipfile.ZipInfo(os.path.relpath(full, SRC).replace(os.sep, "/"), (2026, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                with open(full, "rb") as fh:
                    z.writestr(info, fh.read())


def notes(version: str) -> str:
    path = os.path.join(ROOT, "CHANGELOG.md")
    if not os.path.exists(path):
        return ""
    text = open(path, encoding="utf-8").read()
    m = re.search(rf"^## {re.escape(version)}\b.*?$(.*?)(?=^## |\Z)", text, re.M | re.S)
    return m.group(1).strip() if m else ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag")
    a = ap.parse_args()
    m = manifest()
    v = m["version"]
    if a.tag and a.tag.lstrip("v") != v:
        print(f"Il tag {a.tag} non corrisponde alla versione {v} di blender_manifest.toml", file=sys.stderr)
        return 1
    init = open(os.path.join(SRC, "__init__.py"), encoding="utf-8").read()
    if f'"version": ({", ".join(v.split("."))})' not in init:
        print(f"bl_info in __init__.py non riporta la versione {v}", file=sys.stderr)
        return 1
    os.makedirs(DIST, exist_ok=True)
    zp = os.path.join(DIST, f"materscan_import-{v}.zip")
    build_zip(zp)
    data = open(zp, "rb").read()
    with open(os.path.join(DIST, "materscan_import.zip"), "wb") as fh:
        fh.write(data)
    item = {k: m[k] for k in ("id", "version", "name", "tagline", "maintainer", "website", "type",
                              "blender_version_min", "license", "tags", "schema_version") if k in m}
    item.update({"archive_url": f"https://github.com/{REPO}/releases/download/v{v}/materscan_import-{v}.zip",
                 "archive_size": len(data), "archive_hash": "sha256:" + hashlib.sha256(data).hexdigest()})
    with open(os.path.join(DIST, "index.json"), "w", encoding="utf-8") as fh:
        json.dump({"version": "v1", "blocklist": [], "data": [item]}, fh, ensure_ascii=False, indent=2)
    with open(os.path.join(DIST, "notes.md"), "w", encoding="utf-8") as fh:
        fh.write(notes(v) + "\n\nInstallazione: Blender › Edit › Preferences › Get Extensions › ▾ › Install from Disk… "
                 "e scegli `materscan_import.zip`. Guida: https://materscan.com/blender\n")
    print(f"{v}: {zp} ({len(data)} byte)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
