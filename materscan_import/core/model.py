"""Room model built from rooms.json, plus point-cloud refinement.

All coordinates: metres, CAD local frame, Z up. Pure numpy.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Optional

import numpy as np


@dataclass
class Opening:
    id: str
    type: str            # door | window | opening
    center: np.ndarray   # 3D, on the wall inner face
    width: float
    height: float
    confidence: str = "high"
    wall_id: Optional[str] = None
    # filled by attach(): position along the host wall
    along: float = 0.0   # distance from wall start to opening centre
    sill: float = 0.0    # bottom of opening above wall base


@dataclass
class Wall:
    id: str
    story: int
    p1: np.ndarray       # 2D, inner face, base line
    p2: np.ndarray
    base: float
    height: float
    confidence: str = "high"
    thickness: float = 0.30
    out: Optional[np.ndarray] = None   # unit 2D normal pointing away from the room
    openings: list[Opening] = field(default_factory=list)
    extend_start: float = 0.0          # extra length added at corners (outer closure)
    extend_end: float = 0.0
    refine: dict[str, Any] = field(default_factory=dict)
    from_curve: bool = False

    @property
    def length(self) -> float:
        return float(np.linalg.norm(self.p2 - self.p1))

    @property
    def dir(self) -> np.ndarray:
        return (self.p2 - self.p1) / max(self.length, 1e-9)


@dataclass
class Floor:
    id: str
    story: int
    polygon: np.ndarray  # (n, 2)
    elevation: float
    ceiling: Optional[float] = None
    refine: dict[str, Any] = field(default_factory=dict)


@dataclass
class Space:
    id: str
    story: int
    label: str
    polygon: np.ndarray


@dataclass
class Obj:
    id: str
    story: int
    category: str
    center: np.ndarray
    size: np.ndarray
    rotation_deg: float
    confidence: str = "medium"


@dataclass
class RoomModel:
    stories: dict[int, str]
    walls: list[Wall]
    floors: list[Floor]
    spaces: list[Space]
    objects: list[Obj]
    notes: list[str] = field(default_factory=list)
    # wall joins for Bonsai: (wall_a, wall_b, "L" | "T"); for "T" the end of wall_a sits on wall_b's path
    joins: list = field(default_factory=list)

    def story_elevation(self, s: int) -> float:
        zs = [f.elevation for f in self.floors if f.story == s] or \
             [w.base for w in self.walls if w.story == s]
        return float(min(zs)) if zs else 0.0


# ---------------------------------------------------------------- parsing

def _v(a) -> np.ndarray:
    return np.asarray(a, dtype=np.float64)


def _arc_points(curve: dict, max_seg: float) -> list[np.ndarray]:
    c = _v(curve["center"])[:2]
    r = float(curve["radius"])
    a0 = math.radians(curve["startAngle_deg"])
    a1 = math.radians(curve["endAngle_deg"])
    n = max(1, int(math.ceil(abs(a1 - a0) * r / max_seg)))
    return [c + r * np.array([math.cos(a), math.sin(a)]) for a in np.linspace(a0, a1, n + 1)]


def from_rooms_json(rooms: dict, default_thickness: float = 0.30) -> RoomModel:
    notes: list[str] = []
    stories = {int(s["index"]): s.get("name") or f"Piano {s['index']}" for s in rooms.get("stories", [])}
    walls: list[Wall] = []
    for w in rooms.get("walls", []):
        story = int(w.get("story", 0))
        stories.setdefault(story, f"Piano {story}")
        p1, p2 = _v(w["start"]), _v(w["end"])
        base = float(min(p1[2], p2[2]))
        height = float(w["height"])
        if w.get("polygon"):
            vmax = max(float(v[1]) for v in w["polygon"])
            notes.append(f"Muro {w['id'][:8]}: profilo non rettangolare semplificato (altezza {vmax:.2f} m).")
            height = vmax
        if w.get("curve"):
            pts = _arc_points(w["curve"], 0.30)
            for i in range(len(pts) - 1):
                walls.append(Wall(f"{w['id']}#{i}", story, pts[i], pts[i + 1], base, height,
                                  w.get("confidence", "high"), default_thickness, from_curve=True))
            notes.append(f"Muro curvo {w['id'][:8]} spezzato in {len(pts) - 1} tratti.")
            continue
        walls.append(Wall(w["id"], story, p1[:2], p2[:2], base, height,
                          w.get("confidence", "high"), default_thickness))

    floors = []
    for f in rooms.get("floors", []):
        poly = _v(f["polygon"])
        elev = float(np.median(poly[:, 2])) if poly.shape[1] > 2 else 0.0
        floors.append(Floor(f["id"], int(f.get("story", 0)), poly[:, :2], elev))
    spaces = [Space(s["id"], int(s.get("story", 0)), s.get("label", "unidentified"), _v(s["polygon"])[:, :2])
              for s in rooms.get("spaces", [])]
    objects = [Obj(o["id"], int(o.get("story", 0)), o.get("category", "object"), _v(o["center"]),
                   _v(o["size"]), float(o.get("rotationZ_deg", 0.0)), o.get("confidence", "medium"))
               for o in rooms.get("objects", [])]

    model = RoomModel(stories or {0: "Piano terra"}, walls, floors, spaces, objects, notes)
    _orient_walls(model)
    _attach_openings(model, rooms.get("openings", []))
    return model


# ------------------------------------------------------------ geometry utils

def point_in_polygon(pts: np.ndarray, poly: np.ndarray) -> np.ndarray:
    """Vectorised even-odd test. pts (n,2), poly (m,2)."""
    x, y = pts[:, 0], pts[:, 1]
    inside = np.zeros(len(pts), dtype=bool)
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        cond = (yi > y) != (yj > y)
        with np.errstate(divide="ignore", invalid="ignore"):
            xint = (xj - xi) * (y - yi) / (yj - yi) + xi
        inside ^= cond & (x < xint)
        j = i
    return inside


def _left(d: np.ndarray) -> np.ndarray:
    return np.array([-d[1], d[0]])


def _orient_walls(model: RoomModel) -> None:
    """Find for every wall the side away from the room (where the thickness goes)."""
    for s in model.stories:
        polys = [f.polygon for f in model.floors if f.story == s] + \
                [sp.polygon for sp in model.spaces if sp.story == s]
        ws = [w for w in model.walls if w.story == s]
        if not ws:
            continue
        centroid = np.mean([(w.p1 + w.p2) / 2 for w in ws], axis=0)
        for w in ws:
            mid = (w.p1 + w.p2) / 2
            n = _left(w.dir)
            probe = np.array([mid + 0.25 * n, mid - 0.25 * n])
            side = None
            for poly in polys:
                ins = point_in_polygon(probe, poly)
                if ins[0] != ins[1]:
                    side = -n if ins[0] else n   # interior on the +n side -> out = -n
                    break
            if side is None:
                side = n if np.dot(mid - centroid, n) > 0 else -n
            w.out = side


def _attach_openings(model: RoomModel, openings: list[dict]) -> None:
    by_id = {w.id: w for w in model.walls}
    for o in openings:
        op = Opening(o["id"], o.get("type", "opening"), _v(o["center"]), float(o["width"]),
                     float(o["height"]), o.get("confidence", "high"), o.get("wall"))
        host = by_id.get(op.wall_id) if op.wall_id else None
        if host is None:
            host = min(model.walls, key=lambda w: _dist_to_segment(op.center[:2], w.p1, w.p2), default=None)
            if host is None:
                model.notes.append(f"Apertura {op.id[:8]} senza muri: scartata.")
                continue
            if op.wall_id:
                model.notes.append(f"Apertura {op.id[:8]}: muro {op.wall_id[:8]} non trovato, uso il più vicino.")
        op.wall_id = host.id
        op.along = float(np.dot(op.center[:2] - host.p1, host.dir))
        op.sill = float(op.center[2] - op.height / 2 - host.base)
        host.openings.append(op)


def _dist_to_segment(p, a, b) -> float:
    ab = b - a
    t = np.clip(np.dot(p - a, ab) / max(np.dot(ab, ab), 1e-12), 0, 1)
    return float(np.linalg.norm(p - (a + t * ab)))


# ------------------------------------------------------------ refinement

def refine_with_cloud(model: RoomModel, pts: np.ndarray, *, band: float = 0.15,
                      max_shift: float = 0.10, max_angle_deg: float = 3.0,
                      min_points: int = 300) -> None:
    """Snap walls, floors and ceilings to the point cloud (pts: (n,3) CAD Z-up).

    A wall is moved only if enough points support it and the correction is small;
    otherwise it keeps the RoomPlan geometry and is flagged in w.refine.
    """
    if len(pts) == 0:
        model.notes.append("Nuvola assente: nessun riallineamento.")
        return
    xy, z = pts[:, :2], pts[:, 2]

    for f in model.floors:
        inside = point_in_polygon(xy, f.polygon)
        zf = z[inside]
        fl = _peak(zf, f.elevation, 0.15)
        if fl is not None:
            f.refine["floorShift_m"] = fl - f.elevation
            f.elevation = fl
        hs = [w.height for w in model.walls if w.story == f.story]
        if hs:
            ce = _peak(zf, f.elevation + float(np.median(hs)), 0.25)
            if ce is not None:
                f.ceiling = ce
                f.refine["ceiling_m"] = ce

    for w in model.walls:
        L = w.length
        if L < 0.3:
            w.refine["status"] = "corto"
            continue
        d, n = w.dir, _left(w.dir)
        rel = xy - w.p1
        t = rel @ d
        s = rel @ n
        m = (t > 0.10) & (t < L - 0.10) & (np.abs(s) < band) & \
            (z > w.base + 0.15) & (z < w.base + w.height - 0.15)
        # skip opening areas: points there belong to reveals, frames, glass
        for op in w.openings:
            zb = w.base + op.sill
            m &= ~((np.abs(t - op.along) < op.width / 2 + 0.05) & (z > zb - 0.05) & (z < zb + op.height + 0.05))
        sel = np.stack([t[m], s[m]], axis=1)
        if len(sel) < min_points:
            w.refine.update(status="pochi punti", points=int(len(sel)))
            continue
        # robust 2D line fit in (t, s), two trimming passes
        keep = np.ones(len(sel), dtype=bool)
        for _ in range(3):
            c = sel[keep].mean(axis=0)
            _, _, vt = np.linalg.svd(sel[keep] - c, full_matrices=False)
            dirv = vt[0] if vt[0][0] >= 0 else -vt[0]
            nv = np.array([-dirv[1], dirv[0]])
            res = (sel - c) @ nv
            mad = np.median(np.abs(res[keep])) * 1.4826 + 1e-4
            keep = np.abs(res) < max(3 * mad, 0.01)
        rms = float(np.sqrt(np.mean(res[keep] ** 2)))
        ang = math.degrees(math.atan2(dirv[1], dirv[0]))
        # new line in world coords
        c_w = w.p1 + c[0] * d + c[1] * n
        d_w = dirv[0] * d + dirv[1] * n
        shift = float(abs(np.dot(c_w - (w.p1 + c[0] * d), n)))
        w.refine.update(points=int(keep.sum()), rms_m=rms, angle_deg=ang, shift_m=shift)
        if abs(ang) > max_angle_deg or shift > max_shift:
            w.refine["status"] = "scarto alto, non spostato"
            continue
        # project old endpoints on the new line
        w.p1 = c_w + np.dot(w.p1 - c_w, d_w) * d_w
        w.p2 = c_w + np.dot(w.p2 - c_w, d_w) * d_w
        w.refine["status"] = "riallineato"
        # keep openings on the new line
        for op in w.openings:
            op.center[:2] = w.p1 + op.along * w.dir

def finalize(model: RoomModel, *, max_partition: float = 0.60) -> None:
    """Merge the two faces of shared partitions, close corners, sit walls on floors.
    Call after refine_with_cloud (or alone, without a cloud)."""
    for w in model.walls:  # keep 'out' exactly perpendicular to the (refined) wall
        n = _left(w.dir)
        w.out = n if np.dot(n, w.out) > 0 else -n
    _merge_partitions(model, max_partition)
    _merge_collinear(model, max_partition)
    model.joins = []
    _close_corners(model)
    _find_tees(model)
    for w in model.walls:
        fl = [f for f in model.floors if f.story == w.story and point_in_polygon(
            np.array([(w.p1 + w.p2) / 2 - 0.2 * w.out]), f.polygon)[0]]
        if fl:
            f = fl[0]
            dz = f.elevation - w.base
            w.base = f.elevation
            for op in w.openings:
                op.sill -= dz
            if f.ceiling is not None:
                w.height = f.ceiling - f.elevation


def _merge_partitions(model: RoomModel, max_gap: float) -> None:
    """Two rooms scanned together give two RoomPlan walls for one partition, one per
    face. Their distance is the real thickness: keep one wall with that thickness."""
    removed: set[int] = set()
    for a in model.walls:
        if id(a) in removed:
            continue
        for b in model.walls:
            if b is a or id(b) in removed or b.story != a.story:
                continue
            if abs(float(np.dot(a.dir, b.dir))) < math.cos(math.radians(3)):
                continue
            if float(np.dot(a.out, b.out)) > -0.9:
                continue  # must face each other
            gap = float(np.dot((b.p1 + b.p2) / 2 - a.p1, a.out))
            if not 0.04 < gap < max_gap:
                continue
            tb = sorted([float(np.dot(b.p1 - a.p1, a.dir)), float(np.dot(b.p2 - a.p1, a.dir))])
            ov = min(a.length, tb[1]) - max(0.0, tb[0])
            if ov < 0.5 * min(a.length, tb[1] - tb[0]):
                continue
            # merge b into a
            lo, hi = min(0.0, tb[0]), max(a.length, tb[1])
            d = a.dir.copy()
            a.p1, a.p2 = a.p1 + d * lo, a.p1 + d * hi
            a.thickness = gap
            a.refine["spessore_misurato_m"] = gap
            for op in b.openings:
                along = float(np.dot(op.center[:2] - a.p1, d))
                dup = any(o.type == op.type and abs(o.along - along) < 0.3 for o in a.openings)
                if dup:
                    continue
                op.center[:2] = a.p1 + along * d
                op.wall_id = a.id
                op.along = along
                a.openings.append(op)
            for o in a.openings:
                o.along = float(np.dot(o.center[:2] - a.p1, d))
            removed.add(id(b))
            model.notes.append(f"Tramezzo: muri {a.id[:8]} e {b.id[:8]} uniti, spessore misurato {gap:.3f} m.")
    model.walls = [w for w in model.walls if id(w) not in removed]


def _peak(z: np.ndarray, guess: float, win: float, bin_m: float = 0.005) -> Optional[float]:
    zz = z[np.abs(z - guess) < win]
    if len(zz) < 200:
        return None
    hist, edges = np.histogram(zz, bins=max(1, int(2 * win / bin_m)))
    k = int(np.argmax(hist))
    lo, hi = edges[max(k - 1, 0)], edges[min(k + 2, len(edges) - 1)]
    return float(np.median(zz[(zz >= lo) & (zz <= hi)]))


def _intersect(p, d, q, e) -> Optional[np.ndarray]:
    den = d[0] * e[1] - d[1] * e[0]
    if abs(den) < math.sin(math.radians(10)):
        return None
    t = ((q[0] - p[0]) * e[1] - (q[1] - p[1]) * e[0]) / den
    return p + t * d


def _close_corners(model: RoomModel, tol: float = 0.25) -> None:
    """Join wall ends that meet within tol: inner faces meet exactly, and one wall
    of each pair is extended by the other's thickness so the outer corner closes."""
    ends = [(w, k) for w in model.walls for k in (0, 1)]
    used = set()
    for i, (wa, ka) in enumerate(ends):
        if (id(wa), ka) in used:
            continue
        pa = wa.p1 if ka == 0 else wa.p2
        best = None
        for wb, kb in ends[i + 1:]:
            if wb is wa or wb.story != wa.story or (id(wb), kb) in used:
                continue
            pb = wb.p1 if kb == 0 else wb.p2
            dist = float(np.linalg.norm(pa - pb))
            if dist < tol and (best is None or dist < best[0]):
                best = (dist, wb, kb)
        if best is None:
            continue
        _, wb, kb = best
        x = _intersect(wa.p1, wa.dir, wb.p1, wb.dir)
        if x is None:
            continue
        for w, k in ((wa, ka), (wb, kb)):
            if k == 0:
                w.p1 = x.copy()
            else:
                w.p2 = x.copy()
            used.add((id(w), k))
        model.joins.append((wa, wb, "L"))
        # extend wa past the corner if wb lies on wa's outer side
        if np.dot(wb.out, wa.dir if ka == 1 else -wa.dir) > 0.5:
            if ka == 0:
                wa.extend_start = wb.thickness
            else:
                wa.extend_end = wb.thickness
        elif np.dot(wa.out, wb.dir if kb == 1 else -wb.dir) > 0.5:
            if kb == 0:
                wb.extend_start = wa.thickness
            else:
                wb.extend_end = wa.thickness
    for w in model.walls:
        for op in w.openings:
            op.along = float(np.dot(op.center[:2] - w.p1, w.dir))


def _merge_collinear(model: RoomModel, max_gap: float) -> None:
    """RoomPlan splits a straight wall at every room; walls on the same line, facing the same
    way and with a gap smaller than a partition become one wall (the partition will T-join it)."""
    changed = True
    while changed:
        changed = False
        for a in model.walls:
            for b in model.walls:
                if b is a or b.story != a.story:
                    continue
                if abs(float(np.dot(a.dir, b.dir))) < math.cos(math.radians(1.5)):
                    continue
                if float(np.dot(a.out, b.out)) < 0.99:
                    continue
                n = _left(a.dir)
                if abs(float(np.dot(b.p1 - a.p1, n))) > 0.03 or abs(float(np.dot(b.p2 - a.p1, n))) > 0.03:
                    continue
                d = a.dir
                tb = sorted([float(np.dot(b.p1 - a.p1, d)), float(np.dot(b.p2 - a.p1, d))])
                gap = max(tb[0] - a.length, -tb[1])  # >0: b after a / before a
                if gap > max_gap:
                    continue
                lo, hi = min(0.0, tb[0]), max(a.length, tb[1])
                a.p1, a.p2 = a.p1 + d * lo, a.p1 + d * hi
                a.height = max(a.height, b.height)
                a.thickness = max(a.thickness, b.thickness)
                for op in b.openings:
                    op.wall_id = a.id
                    op.center[:2] = a.p1 + float(np.dot(op.center[:2] - a.p1, d)) * d
                    a.openings.append(op)
                for op in a.openings:
                    op.along = float(np.dot(op.center[:2] - a.p1, d))
                model.walls.remove(b)
                model.notes.append(f"Muri {a.id[:8]} e {b.id[:8]} allineati: uniti in un solo muro.")
                changed = True
                break
            if changed:
                break


def _find_tees(model: RoomModel, tol: float = 0.25) -> None:
    """A wall end that lands on the middle of another wall (partition against an outer wall):
    snap it onto that wall's reference line and record a T join."""
    joined = {(id(a), id(b)) for a, b, _ in model.joins} | {(id(b), id(a)) for a, b, _ in model.joins}
    for a in model.walls:
        for k in (0, 1):
            p = a.p1 if k == 0 else a.p2
            for b in model.walls:
                if b is a or b.story != a.story or (id(a), id(b)) in joined:
                    continue
                if abs(float(np.dot(a.dir, b.dir))) > math.cos(math.radians(30)):
                    continue
                t = float(np.dot(p - b.p1, b.dir))
                s_ = float(np.dot(p - b.p1, _left(b.dir)))
                if not (0.05 < t < b.length - 0.05) or abs(s_) > tol:
                    continue
                x = _intersect(a.p1, a.dir, b.p1, b.dir)
                if x is None:
                    continue
                if k == 0:
                    a.p1 = x
                else:
                    a.p2 = x
                model.joins.append((a, b, "T"))
                joined.add((id(a), id(b)))
                break
    for w in model.walls:
        for op in w.openings:
            op.along = float(np.dot(op.center[:2] - w.p1, w.dir))
