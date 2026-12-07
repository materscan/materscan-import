"""Model for Revit native elements: what the Dynamo script rebuilds as real Revit walls, doors,
windows, floors and rooms (IFC geometry stays a reference only, Revit cannot edit it).

extract(f) reads the current IFC (Bonsai edits included) and returns plain data, metres, CAD Z-up,
same origin as the IFC: the Revit elements land on top of a linked IFC placed origin to origin.

- Walls: centre line from the solid (principal direction in plan; ends = mean of the two faces, so
  a mitred corner gives the crossing point of the centre lines), then ends snapped together at
  L corners and onto the host centre line at T joints, so Revit joins them.
- Doors / windows / free openings: host wall, centre along the wall, width, height, sill.
- Floors: outline of the top face of each slab, top elevation, thickness.
- Rooms: name and a point inside.
"""
from __future__ import annotations

import math
import os
from typing import Optional

import numpy as np

FORMAT = "materscan-revit"
VERSION = 1


def _shape(settings, e):
    import ifcopenshell.geom
    try:
        sh = ifcopenshell.geom.create_shape(settings, e)
    except Exception:  # noqa: BLE001
        return None
    v = np.array(sh.geometry.verts, dtype=np.float64).reshape(-1, 3)
    fc = np.array(sh.geometry.faces, dtype=np.int64).reshape(-1, 3)
    return (v, fc) if len(v) else None


def _r(x, n=4):
    return round(float(x), n)


# ---------------------------------------------------------------- walls

def _cross2(a, b) -> float:
    """z of the cross product of two 2D vectors (np.cross refuses 2D vectors from NumPy 2)."""
    return float(a[0] * b[1] - a[1] * b[0])


def _hull(pts: np.ndarray) -> np.ndarray:
    """Convex hull (monotone chain), counter-clockwise."""
    p = np.unique(np.round(pts, 9), axis=0)
    if len(p) < 3:
        return p
    p = p[np.lexsort((p[:, 1], p[:, 0]))]

    def half(seq):
        h = []
        for q in seq:
            while len(h) >= 2 and _cross2(h[-1] - h[-2], q - h[-2]) <= 0:
                h.pop()
            h.append(q)
        return h
    lower, upper = half(p), half(p[::-1])
    return np.array(lower[:-1] + upper[:-1])


def _thin_direction(xy: np.ndarray) -> np.ndarray:
    """Direction of the long faces: the hull edge whose perpendicular width is the smallest
    (rotating calipers). Exact for a straight wall, mitred ends included."""
    h = _hull(xy)
    if len(h) < 3:
        d = xy.max(axis=0) - xy.min(axis=0)
        return np.array([1.0, 0.0]) if d[0] >= d[1] else np.array([0.0, 1.0])
    best, u_best = np.inf, None
    for i in range(len(h)):
        e = h[(i + 1) % len(h)] - h[i]
        L = np.linalg.norm(e)
        if L < 1e-6:
            continue
        u = e / L
        n = np.array([-u[1], u[0]])
        w = np.ptp(h @ n)
        if w < best - 1e-9:
            best, u_best = w, u
    return u_best


def wall_centerline(v: np.ndarray, face_tol: float = 0.005):
    """(start (2,), end (2,), thickness, zmin, zmax) of a straight wall solid."""
    xy = v[:, :2]
    c = xy.mean(axis=0)
    u = _thin_direction(xy)
    if u[0] < -1e-9 or (abs(u[0]) <= 1e-9 and u[1] < 0):
        u = -u                                  # stable orientation: +X, else +Y
    n = np.array([-u[1], u[0]])
    su, sn = (xy - c) @ u, (xy - c) @ n
    nmin, nmax = sn.min(), sn.max()
    left, right = sn >= nmax - face_tol, sn <= nmin + face_tol
    if not left.any() or not right.any():
        left = right = np.ones(len(sn), bool)
    a = (su[left].min() + su[right].min()) / 2
    b = (su[left].max() + su[right].max()) / 2
    mid = (nmin + nmax) / 2
    p0, p1 = c + u * a + n * mid, c + u * b + n * mid
    return p0, p1, float(nmax - nmin), float(v[:, 2].min()), float(v[:, 2].max())


def _line_x(p, d, q, e):
    """Intersection of lines p + s·d and q + t·e (2D); None if parallel."""
    den = d[0] * e[1] - d[1] * e[0]
    if abs(den) < 1e-9:
        return None
    w = q - p
    s = (w[0] * e[1] - w[1] * e[0]) / den
    return p + s * d


def snap_joints(walls: list, reach: float = 0.45) -> None:
    """Move wall ends so Revit can join them: L corners to the crossing of the two centre lines,
    T joints onto the other wall's centre line. Ends are only moved by less than `reach` + half thickness."""
    ends = [(i, k) for i in range(len(walls)) for k in (0, 1)]
    P = {(i, k): np.array(walls[i]["start" if k == 0 else "end"], float) for i, k in ends}
    done = set()

    def dirn(i):
        s, e = np.array(walls[i]["start"]), np.array(walls[i]["end"])
        return (e - s) / max(np.linalg.norm(e - s), 1e-9)

    # L corners: pairs of ends close to each other, on non-parallel walls
    pairs = []
    for x in range(len(ends)):
        for y in range(x + 1, len(ends)):
            a, b = ends[x], ends[y]
            if a[0] == b[0]:
                continue
            dist = np.linalg.norm(P[a] - P[b])
            lim = reach + (walls[a[0]]["thickness"] + walls[b[0]]["thickness"]) / 2
            if dist < lim:
                pairs.append((dist, a, b))
    for dist, a, b in sorted(pairs, key=lambda t: t[0]):
        if a in done or b in done:
            continue
        da, db = dirn(a[0]), dirn(b[0])
        if abs(float(da @ db)) > math.cos(math.radians(20)):
            continue                                       # collinear: left to Revit
        x = _line_x(P[a], da, P[b], db)
        if x is None:
            continue
        lim = reach + max(walls[a[0]]["thickness"], walls[b[0]]["thickness"])
        if np.linalg.norm(x - P[a]) > lim or np.linalg.norm(x - P[b]) > lim:
            continue
        if any(np.linalg.norm(x - P[(w, 1 - k)]) < 0.05 for w, k in (a, b)):
            continue                                       # would shrink a wall to nothing
        P[a], P[b] = x, x.copy()
        done |= {a, b}
    # T joints: a free end close to another wall's centre line, inside its length
    for a in ends:
        if a in done:
            continue
        da = dirn(a[0])
        best = None
        for j in range(len(walls)):
            if j == a[0]:
                continue
            s, e = np.array(walls[j]["start"], float), np.array(walls[j]["end"], float)
            dj = dirn(j)
            if abs(float(da @ dj)) > math.cos(math.radians(20)):
                continue
            x = _line_x(P[a], da, s, dj)
            if x is None:
                continue
            t = float((x - s) @ dj)
            L = float(np.linalg.norm(e - s))
            if not (-0.01 <= t <= L + 0.01):
                continue
            dist = float(np.linalg.norm(x - P[a]))
            if np.linalg.norm(x - P[(a[0], 1 - a[1])]) < 0.05:
                continue
            if dist < reach + walls[j]["thickness"] and (best is None or dist < best[0]):
                best = (dist, x)
        if best is not None:
            P[a] = best[1]
            done.add(a)
    for (i, k), p in P.items():
        walls[i]["start" if k == 0 else "end"] = [_r(p[0]), _r(p[1])]


def merge_collinear(walls: list, ang_deg: float = 3.0, off: float = 0.05, gap: float = 0.05,
                    dt: float = 0.02) -> int:
    """RoomPlan splits a wall per room, often with overlapping pieces: merge pieces on the same line
    (same level, thickness within dt, angle < ang_deg, offset < off, overlapping or closer than gap).
    The longer piece gives the line; the merged wall keeps its id and collects the others in "_ifcs"."""
    merged = 0
    changed = True
    while changed:
        changed = False
        for i in range(len(walls)):
            for j in range(len(walls)):
                if i == j:
                    continue
                a, b = walls[i], walls[j]
                if a.get("level") != b.get("level") or abs(a["thickness"] - b["thickness"]) > dt:
                    continue
                pa, qa = np.array(a["start"], float), np.array(a["end"], float)
                pb, qb = np.array(b["start"], float), np.array(b["end"], float)
                La, Lb = np.linalg.norm(qa - pa), np.linalg.norm(qb - pb)
                if La < Lb:
                    continue                                  # i is the longer one
                u = (qa - pa) / La
                ub = (qb - pb) / max(Lb, 1e-9)
                if abs(float(u @ ub)) < math.cos(math.radians(ang_deg)):
                    continue
                n = np.array([-u[1], u[0]])
                if max(abs(float((pb - pa) @ n)), abs(float((qb - pa) @ n))) > off:
                    continue
                tb = sorted((float((pb - pa) @ u), float((qb - pa) @ u)))
                if tb[0] > La + gap or tb[1] < -gap:
                    continue
                t0, t1 = min(0.0, tb[0]), max(La, tb[1])
                a["start"] = [_r(x) for x in pa + u * t0]
                a["end"] = [_r(x) for x in pa + u * t1]
                a["_ifcs"] = a.get("_ifcs", []) + [b.get("_ifc")] + b.get("_ifcs", [])
                a["height"] = max(a["height"], b["height"])
                walls.pop(j)
                merged += 1
                changed = True
                break
            if changed:
                break
    return merged


# ---------------------------------------------------------------- floors

def top_outline(v: np.ndarray, fc: np.ndarray, tol: float = 1e-4) -> list:
    """Closed loops [(x, y), ...] of the top face of a slab, outer loop first."""
    zmax = v[:, 2].max()
    tri = v[fc]
    nrm = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    top = (np.abs(tri[:, :, 2] - zmax) < 1e-4).all(axis=1) & (nrm[:, 2] > 0)
    if not top.any():
        return []
    key = np.round(v[:, :2] / tol).astype(np.int64)
    _, weld = np.unique(key, axis=0, return_inverse=True)
    weld = weld.ravel()
    pts = {}
    for i, w in enumerate(weld):
        pts.setdefault(int(w), v[i, :2])
    count: dict = {}
    for f in fc[top]:
        a, b, c = (int(weld[k]) for k in f)
        for e in ((a, b), (b, c), (c, a)):
            k = (min(e), max(e))
            count[k] = count.get(k, 0) + 1
    # directed boundary edges (used once), oriented as in the triangles (CCW seen from above)
    nxt = {}
    for f in fc[top]:
        a, b, c = (int(weld[k]) for k in f)
        for e in ((a, b), (b, c), (c, a)):
            if count[(min(e), max(e))] == 1:
                nxt[e[0]] = e[1]
    loops = []
    seen = set()
    for s in list(nxt):
        if s in seen:
            continue
        loop, cur = [], s
        while cur not in seen and cur in nxt:
            seen.add(cur)
            loop.append(cur)
            cur = nxt[cur]
        if len(loop) >= 3:
            loops.append(_simplify([pts[k] for k in loop]))
    loops = [lp for lp in loops if len(lp) >= 3]
    loops.sort(key=lambda lp: -abs(_area(lp)))
    return [[[_r(x), _r(y)] for x, y in lp] for lp in loops]


def _area(lp) -> float:
    a = np.array(lp)
    return 0.5 * float(np.dot(a[:, 0], np.roll(a[:, 1], -1)) - np.dot(a[:, 1], np.roll(a[:, 0], -1)))


def _simplify(lp, tol: float = 1e-3) -> list:
    """Drop collinear and duplicate vertices of a closed loop."""
    out = [np.asarray(p, float) for p in lp]
    changed = True
    while changed and len(out) > 3:
        changed = False
        for i in range(len(out)):
            a, b, c = out[i - 1], out[i], out[(i + 1) % len(out)]
            ab, bc = b - a, c - b
            if np.linalg.norm(ab) < tol or abs(ab[0] * bc[1] - ab[1] * bc[0]) < tol * max(np.linalg.norm(ab) + np.linalg.norm(bc), 1e-9):
                out.pop(i)
                changed = True
                break
    return out


def inside_point(v: np.ndarray, fc: np.ndarray):
    """A plan point surely inside a space: area centroid of its floor if inside, else centre of the
    largest floor triangle (L-shaped rooms)."""
    zmin = v[:, 2].min()
    tri = v[fc]
    flat = (np.abs(tri[:, :, 2] - zmin) < 1e-4).all(axis=1)
    t = tri[flat][:, :, :2]
    if not len(t):
        return None
    a = 0.5 * np.abs((t[:, 1, 0] - t[:, 0, 0]) * (t[:, 2, 1] - t[:, 0, 1]) - (t[:, 2, 0] - t[:, 0, 0]) * (t[:, 1, 1] - t[:, 0, 1]))
    cen = t.mean(axis=1)
    c = (cen * a[:, None]).sum(axis=0) / max(a.sum(), 1e-12)
    for tr in t:
        d = [_cross2(tr[(k + 1) % 3] - tr[k], c - tr[k]) for k in range(3)]
        if all(x >= -1e-9 for x in d) or all(x <= 1e-9 for x in d):
            return c
    return cen[int(np.argmax(a))]


# ---------------------------------------------------------------- extract

def extract(f, name: str = "MaterScan") -> dict:
    import ifcopenshell.geom
    import ifcopenshell.util.element as ue
    s = ifcopenshell.geom.settings()
    s.set(s.USE_WORLD_COORDS, True)

    storeys = sorted(f.by_type("IfcBuildingStorey"), key=lambda st: st.Elevation or 0.0)
    levels = [{"name": st.Name or f"Livello {i}", "elevation": _r(st.Elevation or 0.0)} for i, st in enumerate(storeys)]
    if not levels:
        levels = [{"name": "Piano terra", "elevation": 0.0}]
    sid = {st.id(): i for i, st in enumerate(storeys)}

    def level_of(e) -> int:
        c = ue.get_container(e) or ue.get_aggregate(e)
        while c is not None and not c.is_a("IfcBuildingStorey"):
            c = ue.get_aggregate(c)
        return sid.get(c.id(), 0) if c is not None else 0

    notes = []
    walls = []
    for w in f.by_type("IfcWall"):
        g = _shape(s, w)
        if g is None:
            notes.append(f"muro {w.GlobalId}: geometria non leggibile")
            continue
        p0, p1, t, z0, z1 = wall_centerline(g[0])
        if np.linalg.norm(p1 - p0) < 0.05:
            continue
        lv = level_of(w)
        ms = ue.get_pset(w, "MaterScan") or {}
        walls.append({"_ifc": w.id(), "id": w.GlobalId, "level": lv, "start": [_r(p0[0]), _r(p0[1])], "end": [_r(p1[0]), _r(p1[1])],
                      "thickness": _r(t, 3), "base": _r(z0 - levels[lv]["elevation"]), "height": _r(z1 - z0),
                      "thickness_measured": not str(ms.get("Spessore", "")).startswith("valore di default")})
    # RoomPlan leaves short connecting pieces: shorter than their own thickness they only spoil the joints
    keep = []
    for w in walls:
        L = math.dist(w["start"], w["end"])
        if L < max(0.2, w["thickness"]):
            notes.append(f"muro {w['id']} lungo {L * 100:.0f} cm tolto (pezzo di raccordo)")
            continue
        keep.append(w)
    walls[:] = keep
    if merge_collinear(walls):
        notes.append("muri spezzati da RoomPlan sulla stessa linea riuniti")
    snap_joints(walls)
    wall_idx = {}
    for i, w in enumerate(walls):
        for k in [w.pop("_ifc")] + w.pop("_ifcs", []):
            wall_idx[k] = i

    openings = []

    def add_opening(e, kind, host):
        if host is None or host.id() not in wall_idx:
            notes.append(f"{kind} {e.GlobalId}: muro ospite non trovato")
            return
        g = _shape(s, e)
        if g is None:
            return
        v = g[0]
        wi = wall_idx[host.id()]
        a, b = np.array(walls[wi]["start"]), np.array(walls[wi]["end"])
        u = (b - a) / max(np.linalg.norm(b - a), 1e-9)
        tt = (v[:, :2] - a) @ u
        width = float(getattr(e, "OverallWidth", None) or (tt.max() - tt.min()))
        height = float(getattr(e, "OverallHeight", None) or (v[:, 2].max() - v[:, 2].min()))
        tc = (tt.max() + tt.min()) / 2
        c = a + u * tc
        lv = walls[wi]["level"]
        openings.append({"id": e.GlobalId, "type": kind, "wall": walls[wi]["id"], "level": lv,
                         "center": [_r(c[0]), _r(c[1])], "width": _r(width, 3), "height": _r(height, 3),
                         "sill": _r(v[:, 2].min() - levels[lv]["elevation"], 3), "name": e.Name or ""})

    def host_of_fill(e):
        for rel in getattr(e, "FillsVoids", None) or []:
            for rv in rel.RelatingOpeningElement.VoidsElements or []:
                return rv.RelatingBuildingElement
        return None

    for d in f.by_type("IfcDoor"):
        add_opening(d, "door", host_of_fill(d))
    for wdw in f.by_type("IfcWindow"):
        add_opening(wdw, "window", host_of_fill(wdw))
    for op in f.by_type("IfcOpeningElement"):
        if op.HasFillings:
            continue
        host = op.VoidsElements[0].RelatingBuildingElement if op.VoidsElements else None
        add_opening(op, "opening", host)

    floors = []
    for sl in f.by_type("IfcSlab"):
        g = _shape(s, sl)
        if g is None:
            continue
        loops = top_outline(*g)
        if not loops:
            notes.append(f"solaio {sl.GlobalId}: contorno non trovato")
            continue
        lv = level_of(sl)
        z0, z1 = g[0][:, 2].min(), g[0][:, 2].max()
        floors.append({"id": sl.GlobalId, "name": sl.Name or "Solaio", "level": lv, "loops": loops,
                       "top": _r(z1 - levels[lv]["elevation"]), "thickness": _r(z1 - z0, 3)})

    rooms = []
    for sp in f.by_type("IfcSpace"):
        g = _shape(s, sp)
        if g is None:
            continue
        c = inside_point(*g)
        if c is None:
            continue
        rooms.append({"id": sp.GlobalId, "name": sp.Name or sp.LongName or "Locale", "level": level_of(sp),
                      "point": [_r(c[0]), _r(c[1])]})

    return {"format": FORMAT, "formatVersion": VERSION, "name": name, "units": "m",
            "frame": "come l'IFC (origine a origine)", "levels": levels, "walls": walls,
            "openings": openings, "floors": floors, "rooms": rooms, "notes": notes}


# ---------------------------------------------------------------- Dynamo graph

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "dynamo", "materscan_revit.py")


def script_source() -> str:
    with open(SCRIPT, encoding="utf-8") as fh:
        return fh.read()


def _gid(seed: str) -> str:
    import hashlib
    return hashlib.md5(("materscan-" + seed).encode()).hexdigest()


def dyn_graph(code: Optional[str] = None) -> dict:
    """Dynamo 2.x/3.x/4.x graph: File Path -> Python Script (CPython3; Dynamo 4 migrates it to
    PythonNet3 by itself) -> Watch. File Path is a Dynamo Player input, Watch its output."""
    code = code if code is not None else script_source()
    fp, fpo = _gid("fp"), _gid("fp-out")
    py, pyi, pyo = _gid("py"), _gid("py-in"), _gid("py-out")
    wt, wti, wto = _gid("watch"), _gid("watch-in"), _gid("watch-out")

    def port(i, name, desc):
        return {"Id": i, "Name": name, "Description": desc, "UsingDefaultValue": False, "Level": 2,
                "UseLevels": False, "KeepListStructure": False}

    return {
        "Uuid": "6d2b7f6c-3f3a-4c1e-9b7a-6d61746572a1", "IsCustomNode": False,
        "Description": "MaterScan: crea in Revit muri, porte, finestre, solai e locali nativi dal file _modello_revit.json",
        "Name": "MaterScan in Revit", "ElementResolver": {"ResolutionMap": {}},
        "Inputs": [{"Id": fp, "Name": "File modello MaterScan (.json)", "Type": "string", "Type2": "string",
                    "Value": "", "Description": "Il file <rilievo>_modello_revit.json del pacchetto MaterScan"}],
        "Outputs": [{"Id": wt, "Name": "Resoconto", "Type": "unknown", "InitialValue": "",
                     "Description": "Cosa e' stato creato e cosa no"}],
        "Nodes": [
            {"ConcreteType": "CoreNodeModels.Input.Filename, CoreNodeModels", "HintPath": "", "InputValue": "",
             "NodeType": "ExtensionNode", "Id": fp, "Inputs": [], "Outputs": [port(fpo, "", "File Path")],
             "Replication": "Disabled", "Description": "Allows you to select a file on the system to get its file path."},
            {"ConcreteType": "PythonNodeModels.PythonNode, PythonNodeModels", "Code": code,
             "Engine": "CPython3", "EngineName": "CPython3", "VariableInputPorts": True,
             "NodeType": "PythonScriptNode", "Id": py, "Inputs": [port(pyi, "IN[0]", "Input #0")],
             "Outputs": [port(pyo, "OUT", "Result of the python script")], "Replication": "Disabled",
             "Description": "Runs an embedded Python script."},
            {"ConcreteType": "CoreNodeModels.Watch, CoreNodeModels", "NodeType": "ExtensionNode", "Id": wt,
             "Inputs": [port(wti, "", "Node to show output from")], "Outputs": [port(wto, "", "Node output")],
             "Replication": "Disabled", "Description": "Visualizes a node's output"},
        ],
        "Connectors": [{"Start": fpo, "End": pyi, "Id": _gid("c1"), "IsHidden": "False"},
                       {"Start": pyo, "End": wti, "Id": _gid("c2"), "IsHidden": "False"}],
        "Dependencies": [], "NodeLibraryDependencies": [], "Bindings": [], "Author": "MaterScan (materscan.com)",
        "View": {
            "Dynamo": {"ScaleFactor": 1.0, "HasRunWithoutCrash": True, "IsVisibleInDynamoLibrary": True,
                       "Version": "2.10.0.0", "RunType": "Manual", "RunPeriod": "1000"},
            "Camera": {"Name": "Background Preview", "EyeX": -17.0, "EyeY": 24.0, "EyeZ": 50.0, "LookX": 12.0,
                       "LookY": -13.0, "LookZ": -58.0, "UpX": 0.0, "UpY": 1.0, "UpZ": 0.0},
            "NodeViews": [
                {"Name": "File modello MaterScan (.json)", "ShowGeometry": True, "Id": fp, "IsSetAsInput": True,
                 "IsSetAsOutput": False, "Excluded": False, "X": 0.0, "Y": 0.0},
                {"Name": "MaterScan in Revit", "ShowGeometry": True, "Id": py, "IsSetAsInput": False,
                 "IsSetAsOutput": False, "Excluded": False, "X": 420.0, "Y": 0.0},
                {"Name": "Resoconto", "ShowGeometry": True, "Id": wt, "IsSetAsInput": False,
                 "IsSetAsOutput": True, "Excluded": False, "X": 700.0, "Y": 0.0},
            ],
            "Annotations": [], "X": 0.0, "Y": 0.0, "Zoom": 1.0,
        },
    }


def write_dynamo_folder(f, folder: str, base: str, name: str = "MaterScan") -> dict:
    """<folder>/<base>_modello_revit.json + MaterScan_in_Revit.dyn + materscan_revit.py (same code, to paste
    into a Python Script node if a Dynamo version refuses the graph)."""
    import json
    os.makedirs(folder, exist_ok=True)
    model = extract(f, name)
    jp = os.path.join(folder, f"{base}_modello_revit.json")
    with open(jp, "w", encoding="utf-8") as fh:
        json.dump(model, fh, ensure_ascii=False, indent=1)
    code = script_source()
    with open(os.path.join(folder, "MaterScan_in_Revit.dyn"), "w", encoding="utf-8") as fh:
        json.dump(dyn_graph(code), fh, ensure_ascii=False, indent=2)
    with open(os.path.join(folder, "materscan_revit.py"), "w", encoding="utf-8", newline="\r\n") as fh:
        fh.write(code)
    return {"json": jp, "walls": len(model["walls"]), "openings": len(model["openings"]),
            "floors": len(model["floors"]), "rooms": len(model["rooms"]), "notes": model["notes"]}
