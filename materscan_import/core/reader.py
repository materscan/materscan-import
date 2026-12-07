"""Read a .materscan exchange package (ZIP): manifest, rooms.json, points.bin.

No Blender dependency: usable from the CLI and from tests.
"""
from __future__ import annotations

import json
import zipfile
from dataclasses import dataclass, field
from typing import Any, Optional

import numpy as np

POINT_DTYPE = np.dtype([
    ("x", "<f4"), ("y", "<f4"), ("z", "<f4"),
    ("r", "u1"), ("g", "u1"), ("b", "u1"), ("i", "u1"),
])
assert POINT_DTYPE.itemsize == 16


@dataclass
class Package:
    path: str
    manifest: dict[str, Any]
    rooms: Optional[dict[str, Any]]
    point_count: int
    notes: list[str] = field(default_factory=list)

    @property
    def geo(self) -> Optional[dict[str, Any]]:
        return self.manifest.get("geo")

    @property
    def name(self) -> str:
        m = self.manifest
        return " - ".join(x for x in (m.get("project"), m.get("scan")) if x) or "MaterScan"


def open_package(path: str) -> Package:
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        if "manifest.json" not in names:
            raise ValueError("Pacchetto non valido: manca manifest.json")
        manifest = json.loads(zf.read("manifest.json"))
        if manifest.get("format") != "materscan-exchange":
            raise ValueError("Non è un pacchetto MaterScan (format diverso)")
        if int(manifest.get("formatVersion", 0)) != 1:
            raise ValueError(f"formatVersion {manifest.get('formatVersion')} non supportata")
        rooms_name = (manifest.get("rooms") or {}).get("file", "rooms.json")
        rooms = json.loads(zf.read(rooms_name)) if rooms_name in names else None
        pts = manifest.get("points") or {}
        count = 0
        pname = pts.get("file", "points.bin")
        if pname in names:
            count = zf.getinfo(pname).file_size // POINT_DTYPE.itemsize
        pkg = Package(path, manifest, rooms, count)
        if rooms is None:
            pkg.notes.append("Nessun dato RoomPlan (rooms.json): verrà importata solo la nuvola.")
        if pts.get("count") not in (None, count):
            pkg.notes.append(f"Il manifest dichiara {pts.get('count')} punti, il file ne contiene {count}.")
        return pkg


def read_points(pkg: Package, max_points: int = 2_000_000, chunk: int = 1_000_000) -> np.ndarray:
    """Return a structured array of at most ~max_points points (uniform stride).

    Reads points.bin in chunks so a 50M-point package never sits whole in memory.
    """
    if pkg.point_count == 0:
        return np.zeros(0, dtype=POINT_DTYPE)
    stride = max(1, int(np.ceil(pkg.point_count / max_points)))
    pname = (pkg.manifest.get("points") or {}).get("file", "points.bin")
    out = []
    taken = 0  # global index of the first record of the current chunk
    with zipfile.ZipFile(pkg.path) as zf, zf.open(pname) as f:
        while True:
            buf = f.read(chunk * POINT_DTYPE.itemsize)
            if not buf:
                break
            n = len(buf) // POINT_DTYPE.itemsize
            arr = np.frombuffer(buf[: n * POINT_DTYPE.itemsize], dtype=POINT_DTYPE)
            first = (-taken) % stride
            out.append(arr[first::stride].copy())
            taken += n
    return np.concatenate(out) if out else np.zeros(0, dtype=POINT_DTYPE)


def xyz(points: np.ndarray) -> np.ndarray:
    return np.stack([points["x"], points["y"], points["z"]], axis=1).astype(np.float64)


def iter_points(pkg: Package, chunk: int = 1_000_000):
    """Yield every point in chunks (structured arrays), streaming from the ZIP: for full exports."""
    if pkg.point_count == 0:
        return
    pname = (pkg.manifest.get("points") or {}).get("file", "points.bin")
    rest = b""
    with zipfile.ZipFile(pkg.path) as zf, zf.open(pname) as f:
        while True:
            buf = f.read(chunk * POINT_DTYPE.itemsize)
            if not buf:
                break
            buf = rest + buf
            n = len(buf) // POINT_DTYPE.itemsize
            rest = buf[n * POINT_DTYPE.itemsize:]
            if n:
                yield np.frombuffer(buf[: n * POINT_DTYPE.itemsize], dtype=POINT_DTYPE)
