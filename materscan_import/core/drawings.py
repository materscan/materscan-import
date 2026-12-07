"""CAD drawings from the IFC model, as DXF: plans per storey, sections, four elevations.

- Sections: the ones placed by the user (straight or jogged, see sections.py) or, if there are
  none, A/B through the middle of the model. A jogged section is cut segment by segment and
  developed along its trace.

- Cut: what the plane crosses (MS_SEZIONE, MS_APERTURE, MS_ARREDI), joints between solids removed.
- Projection: visible edges beyond the plane (MS_PROIEZIONE), hidden lines removed with a
  depth buffer (pixel ≈ 1 cm): plans show what is below the cut, sections what is behind it,
  elevations the whole facade.
- Plans carry the section traces (dash-dot, MS_TRACCIA_SEZ) with letters and view arrows.
- Units: m, cm or mm (coordinates and text scaled). DXF R12 (AC1009): no extra library needed;
  R12 has no units field, so the chosen unit is written in each title.
- Single files in <base>_DXF/Singoli/, all views side by side in <base>_DXF/Unito/.

No Blender: geometry from ifcopenshell.geom, everything else numpy.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

LAYERS = {  # name: (ACI colour, linetype). No yellow/white defaults, as in the app.
    "MS_SEZIONE": (1, "CONTINUOUS"),      # walls, slabs cut by the plane
    "MS_APERTURE": (4, "CONTINUOUS"),     # doors, windows
    "MS_ARREDI": (30, "CONTINUOUS"),      # furniture cut
    "MS_PROIEZIONE": (8, "CONTINUOUS"),   # visible edges beyond the plane
    "MS_TRACCIA_SEZ": (6, "DASHDOT"),     # section traces in plan
    "MS_LOCALI": (3, "CONTINUOUS"),       # space names and areas
    "MS_NUVOLA": (9, "CONTINUOUS"),       # point-cloud slice (check)
    "MS_CARTIGLIO": (7, "CONTINUOUS"),    # view titles
}
CLASS_LAYER = {
    "IfcWall": "MS_SEZIONE", "IfcWallStandardCase": "MS_SEZIONE", "IfcSlab": "MS_SEZIONE",
    "IfcDoor": "MS_APERTURE", "IfcWindow": "MS_APERTURE",
    "IfcFurniture": "MS_ARREDI", "IfcFurnishingElement": "MS_ARREDI", "IfcFlowTerminal": "MS_ARREDI",
    "IfcSanitaryTerminal": "MS_ARREDI", "IfcStair": "MS_SEZIONE",
}
UNITS = {"m": 1.0, "cm": 100.0, "mm": 1000.0}


@dataclass
class Mesh:
    layer: str
    verts: np.ndarray   # (n,3)
    faces: np.ndarray   # (m,3) int
    _edges: Optional[np.ndarray] = None

    def feature_edges(self, angle_deg: float = 20.0) -> np.ndarray:
        """Edges between faces bent more than angle_deg, plus open boundaries: (k, 2) vertex ids.
        Triangulation diagonals of flat faces are dropped."""
        if self._edges is not None:
            return self._edges
        v, f = self.verts, self.faces
        n = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
        n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
        # weld duplicated vertices (ifcopenshell splits them per face)
        key = np.round(v / 1e-5).astype(np.int64)
        _, weld = np.unique(key, axis=0, return_inverse=True)
        weld = weld.ravel()
        fw = weld[f]
        e = np.concatenate([fw[:, [0, 1]], fw[:, [1, 2]], fw[:, [2, 0]]])
        fid = np.tile(np.arange(len(f)), 3)
        e_sorted = np.sort(e, axis=1)
        order = np.lexsort((e_sorted[:, 1], e_sorted[:, 0]))
        e_sorted, fid = e_sorted[order], fid[order]
        out = []
        cosmax = math.cos(math.radians(angle_deg))
        i = 0
        while i < len(e_sorted):
            j = i + 1
            while j < len(e_sorted) and (e_sorted[j] == e_sorted[i]).all():
                j += 1
            faces_here = fid[i:j]
            if j - i == 1:
                out.append(e_sorted[i])
            else:
                nn = n[faces_here]
                if (nn @ nn[0]).min() < cosmax:
                    out.append(e_sorted[i])
            i = j
        # back to real coordinates: pick one original vertex per welded id
        rep = np.zeros(weld.max() + 1, dtype=np.int64)
        rep[weld] = np.arange(len(weld))
        self._edges = rep[np.array(out, dtype=np.int64)] if out else np.zeros((0, 2), dtype=np.int64)
        return self._edges


@dataclass
class View:
    name: str
    title: str
    origin: np.ndarray       # point on the cutting plane (or the viewing plane for elevations)
    normal: np.ndarray       # viewing direction
    u: np.ndarray            # drawing X axis (world)
    v: np.ndarray            # drawing Y axis (world)
    depth: float = 50.0      # how far beyond the plane the projection looks
    cut: bool = True         # elevations: no cut, projection only
    lines: dict = field(default_factory=dict)    # layer -> list[(x1,y1,x2,y2)]
    points: list = field(default_factory=list)   # cloud slice (x, y)
    texts: list = field(default_factory=list)    # (layer, x, y, h, text)
    parts: list = field(default_factory=list)    # sections.Part: one cutting plane per segment (sections)

    def bbox(self):
        xs, ys = [], []
        for segs in self.lines.values():
            for x1, y1, x2, y2 in segs:
                xs += [x1, x2]
                ys += [y1, y2]
        for _, x, y, _, _ in self.texts:
            xs.append(x)
            ys.append(y)
        if not xs:
            return 0.0, 0.0, 1.0, 1.0
        return min(xs), min(ys), max(xs), max(ys)


def meshes_from_ifc(f) -> list[Mesh]:
    import ifcopenshell.geom
    s = ifcopenshell.geom.settings()
    s.set(s.USE_WORLD_COORDS, True)
    out = []
    seen = set()
    for cls, layer in CLASS_LAYER.items():
        try:
            elems = f.by_type(cls, include_subtypes=False)
        except Exception:  # noqa: BLE001  (class not in this schema)
            continue
        for e in elems:
            if e.id() in seen:
                continue
            seen.add(e.id())
            try:
                sh = ifcopenshell.geom.create_shape(s, e)
            except Exception:  # noqa: BLE001
                continue
            v = np.array(sh.geometry.verts, dtype=np.float64).reshape(-1, 3)
            fc = np.array(sh.geometry.faces, dtype=np.int64).reshape(-1, 3)
            if len(fc):
                out.append(Mesh(layer, v, fc))
    return out


# ---------------------------------------------------------------- cut

def cut(view: View, meshes: list[Mesh]) -> None:
    tagged: dict = {}
    for mi, m in enumerate(meshes):
        d = (m.verts - view.origin) @ view.normal
        tri = d[m.faces]
        cross = (tri.min(axis=1) < 0) & (tri.max(axis=1) > 0)
        segs = []
        for k in np.nonzero(cross)[0]:
            ids = m.faces[k]
            dd = tri[k]
            pts = []
            for a, b in ((0, 1), (1, 2), (2, 0)):
                if (dd[a] < 0) != (dd[b] < 0):
                    t = dd[a] / (dd[a] - dd[b])
                    pts.append(m.verts[ids[a]] + t * (m.verts[ids[b]] - m.verts[ids[a]]))
            if len(pts) == 2:
                p, q = pts
                segs.append((float(p @ view.u), float(p @ view.v), float(q @ view.u), float(q @ view.v), mi))
        tagged.setdefault(m.layer, []).extend(segs)
    for layer, segs in tagged.items():
        view.lines.setdefault(layer, []).extend(merge_collinear(segs, drop_shared=(layer == "MS_SEZIONE")))


# ---------------------------------------------------------------- projection (hidden lines removed)

def project(view: View, meshes: list[Mesh], px: Optional[float] = None) -> None:
    """Visible feature edges beyond the plane, within view.depth, by depth buffer."""
    if not meshes:
        return
    allv = np.vstack([m.verts for m in meshes])
    t_all = (allv - view.origin) @ view.normal
    keep = (t_all > -1e-6) & (t_all < view.depth)
    if not keep.any():
        return
    U, V = allv[keep] @ view.u, allv[keep] @ view.v
    u0, v0, u1, v1 = U.min() - 0.05, V.min() - 0.05, U.max() + 0.05, V.max() + 0.05
    if px is None:
        px = max(0.005, max(u1 - u0, v1 - v0) / 2500)
    W, H = int(math.ceil((u1 - u0) / px)) + 1, int(math.ceil((v1 - v0) / px)) + 1
    zbuf = np.full((H, W), np.inf)
    back = np.zeros((H, W), dtype=bool)   # nearest surface is a back face → we are inside a cut solid

    # 1) rasterise every triangle (depth >= 0 only)
    for m in meshes:
        P = np.stack([(m.verts @ view.u - u0) / px, (m.verts @ view.v - v0) / px,
                      (m.verts - view.origin) @ view.normal], axis=1)
        tri_n = np.cross(m.verts[m.faces[:, 1]] - m.verts[m.faces[:, 0]], m.verts[m.faces[:, 2]] - m.verts[m.faces[:, 0]])
        facing_away = tri_n @ view.normal > 0
        for fi, f in enumerate(m.faces):
            a, b, c = P[f]
            if max(a[2], b[2], c[2]) < 0 or min(a[2], b[2], c[2]) > view.depth:
                continue
            xmin, xmax = int(max(math.floor(min(a[0], b[0], c[0])), 0)), int(min(math.ceil(max(a[0], b[0], c[0])), W - 1))
            ymin, ymax = int(max(math.floor(min(a[1], b[1], c[1])), 0)), int(min(math.ceil(max(a[1], b[1], c[1])), H - 1))
            if xmax < xmin or ymax < ymin:
                continue
            den = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
            if abs(den) < 1e-12:
                continue   # triangle seen edge-on
            xs, ys = np.meshgrid(np.arange(xmin, xmax + 1) + 0.5, np.arange(ymin, ymax + 1) + 0.5)
            w0 = ((b[1] - c[1]) * (xs - c[0]) + (c[0] - b[0]) * (ys - c[1])) / den
            w1 = ((c[1] - a[1]) * (xs - c[0]) + (a[0] - c[0]) * (ys - c[1])) / den
            w2 = 1 - w0 - w1
            inside = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6)
            z = w0 * a[2] + w1 * b[2] + w2 * c[2]
            inside &= z >= 0
            if not inside.any():
                continue
            sub = zbuf[ymin:ymax + 1, xmin:xmax + 1]
            closer = inside & (z < sub)
            sub[closer] = z[closer]
            back[ymin:ymax + 1, xmin:xmax + 1][closer] = facing_away[fi]
    if view.cut:
        zbuf[back] = 0.0   # solid material at the cut (poché): hides what is inside walls and slabs

    # 2) sample feature edges, keep the visible runs
    tol = 3 * px + 0.005
    for m in meshes:
        E = m.feature_edges()
        if not len(E):
            continue
        p, q = m.verts[E[:, 0]], m.verts[E[:, 1]]
        segs = []
        for a, b in zip(p, q):
            ta, tb = (a - view.origin) @ view.normal, (b - view.origin) @ view.normal
            if max(ta, tb) < 0 or min(ta, tb) > view.depth:
                continue
            ua, va, ub, vb = a @ view.u, a @ view.v, b @ view.u, b @ view.v
            n = max(2, int(math.hypot(ub - ua, vb - va) / px) + 1)
            s = np.linspace(0, 1, n)
            uu, vv, tt = ua + (ub - ua) * s, va + (vb - va) * s, ta + (tb - ta) * s
            ix = np.clip(((uu - u0) / px).astype(int), 0, W - 1)
            iy = np.clip(((vv - v0) / px).astype(int), 0, H - 1)
            # an edge on a surface is "visible" if nothing is clearly in front of it
            near = zbuf[iy, ix]
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                near = np.minimum(near, zbuf[np.clip(iy + dy, 0, H - 1), np.clip(ix + dx, 0, W - 1)])
            vis = (tt >= -1e-6) & (tt <= view.depth) & (tt <= near + tol)
            if view.cut:
                vis &= tt > 0.002      # on the plane itself: that is the cut, drawn already
            # runs of visible samples → segments
            k = 0
            while k < n:
                if not vis[k]:
                    k += 1
                    continue
                j = k
                while j + 1 < n and vis[j + 1]:
                    j += 1
                if j > k:
                    segs.append((float(uu[k]), float(vv[k]), float(uu[j]), float(vv[j])))
                k = j + 1
        view.lines.setdefault("MS_PROIEZIONE", []).extend(segs)
    view.lines["MS_PROIEZIONE"] = merge_collinear(view.lines.get("MS_PROIEZIONE", []), off_tol=2e-3, gap=2 * px)
    # do not draw projection over the cut
    cutlines = [s for L, segs in view.lines.items() if L not in ("MS_PROIEZIONE", "MS_TRACCIA_SEZ") for s in segs]
    if cutlines:
        view.lines["MS_PROIEZIONE"] = _subtract(view.lines["MS_PROIEZIONE"], cutlines, 2e-3)


def _subtract(segs: list, cover: list, tol: float) -> list:
    """Parts of segs not lying on any cover segment (same line within tol)."""
    out = []
    for x1, y1, x2, y2 in segs:
        L = math.hypot(x2 - x1, y2 - y1)
        if L < 1e-6:
            continue
        ux, uy = (x2 - x1) / L, (y2 - y1) / L
        cuts = []
        for a1, b1, a2, b2 in cover:
            # cover segment on the same line?
            d1 = abs(-uy * (a1 - x1) + ux * (b1 - y1))
            d2 = abs(-uy * (a2 - x1) + ux * (b2 - y1))
            if d1 > tol or d2 > tol:
                continue
            t1, t2 = sorted((ux * (a1 - x1) + uy * (b1 - y1), ux * (a2 - x1) + uy * (b2 - y1)))
            if t2 > 0 and t1 < L:
                cuts.append((max(t1, 0), min(t2, L)))
        cuts.sort()
        t = 0.0
        for c1, c2 in cuts:
            if c1 > t + tol:
                out.append((x1 + ux * t, y1 + uy * t, x1 + ux * c1, y1 + uy * c1))
            t = max(t, c2)
        if L - t > tol:
            out.append((x1 + ux * t, y1 + uy * t, x2, y2))
    return out


# ---------------------------------------------------------------- views

def _storeys(f):
    return sorted(f.by_type("IfcBuildingStorey"), key=lambda st: st.Elevation or 0.0)


def standard_views(f, meshes: list[Mesh], cut_height: float = 1.10, sections: Optional[list] = None,
                   notes: Optional[list] = None) -> list[View]:
    """From the IFC (Bonsai edits included). Same axis convention as MaterScan: u = d × Z,
    coordinates absolute (plans in X, Y; sections and elevations in u·p, Z)."""
    import ifcopenshell.geom
    Z = np.array([0.0, 0.0, 1.0])
    s = ifcopenshell.geom.settings()
    s.set(s.USE_WORLD_COORDS, True)
    walls = [m for m in meshes if m.layer == "MS_SEZIONE"]
    allv = np.vstack([m.verts for m in (walls or meshes)]) if meshes else np.zeros((1, 3))
    lo, hi = allv.min(axis=0), allv.max(axis=0)
    c = (lo + hi) / 2
    views: list[View] = []

    storeys = _storeys(f)
    for i, st in enumerate(storeys):
        z0 = float(st.Elevation or 0.0)
        nxt = float(storeys[i + 1].Elevation) if i + 1 < len(storeys) else None
        name = f"Pianta_{st.Name or 'piano'}".replace(" ", "_")
        view = View(name, f"PIANTA {(st.Name or '').upper()} (taglio a {cut_height:.2f} m)",
                    np.array([0, 0, z0 + cut_height]), np.array([0, 0, -1.0]),
                    np.array([1.0, 0, 0]), np.array([0, 1.0, 0]), depth=cut_height + 0.05)
        for rel in getattr(st, "IsDecomposedBy", []) or []:
            for e in rel.RelatedObjects:
                if e.is_a("IfcSpace"):
                    try:
                        sh = ifcopenshell.geom.create_shape(s, e)
                    except Exception:  # noqa: BLE001
                        continue
                    lab = _space_label(Mesh("", np.array(sh.geometry.verts).reshape(-1, 3),
                                            np.array(sh.geometry.faces, dtype=np.int64).reshape(-1, 3)))
                    if lab:
                        area, cc = lab
                        view.texts.append(("MS_LOCALI", float(cc[0]), float(cc[1]) - 0.4, 0.15,
                                           f"{e.Name or ''} {area:.2f} m2"))
        views.append(view)

    depth_all = float(np.linalg.norm(hi - lo)) + 2
    sec = []
    if sections:
        from . import sections as S
        for spec in sections:
            try:
                trace, parts, d = S.layout(spec, lo, hi)
            except ValueError as e:
                if notes is not None:
                    notes.append(f"Sezione {spec.letter}: {e}")
                continue
            if not parts:
                if notes is not None:
                    notes.append(f"Sezione {spec.letter}: nessun tratto taglia (tutti paralleli al verso di vista)")
                continue
            p0 = parts[0]
            jog = len(parts) > 1 or len(trace) > 2
            v = View(f"Sezione_{spec.letter}", f"SEZIONE {spec.letter}-{spec.letter}" + (" (spezzata)" if jog else ""),
                     p0.origin, p0.normal, p0.u, Z.copy(), depth=float(spec.depth) or depth_all)
            v.parts = parts
            views.append(v)
            sec.append((spec.letter, trace, parts))
    else:
        # sections through the middle: A looks +Y (plane XZ), B looks +X (plane YZ)
        for letter, d in (("A", np.array([0, 1.0, 0])), ("B", np.array([1.0, 0, 0]))):
            u = np.cross(d, Z)
            v = View(f"Sezione_{letter}", f"SEZIONE {letter}-{letter}", np.array([c[0], c[1], 0.0]), d, u, Z.copy(),
                     depth=depth_all)
            views.append(v)
            sec.append((letter, v))
    # elevations: viewer outside, looking at the facade
    m = 1.0
    for name, title, o, d in (("Prospetto_Sud", "PROSPETTO SUD", (c[0], lo[1] - m, 0), (0, 1.0, 0)),
                              ("Prospetto_Nord", "PROSPETTO NORD", (c[0], hi[1] + m, 0), (0, -1.0, 0)),
                              ("Prospetto_Ovest", "PROSPETTO OVEST", (lo[0] - m, c[1], 0), (1.0, 0, 0)),
                              ("Prospetto_Est", "PROSPETTO EST", (hi[0] + m, c[1], 0), (-1.0, 0, 0))):
        d = np.array(d)
        views.append(View(name, title, np.array(o, dtype=float), d,
                          np.cross(d, Z), Z.copy(), depth=depth_all, cut=False))

    # section traces on every plan
    for pv in [v for v in views if v.name.startswith("Pianta_")]:
        for item in sec:
            if len(item) == 3:
                _trace_poly(pv, *item)
            else:
                _trace(pv, item[0], item[1], lo, hi)
    return views


def _trace_poly(plan: View, letter: str, trace, parts, h: float = 0.25) -> None:
    """User section: the whole polyline (jogs included), arrows on the end segments, letters at the ends."""
    L = plan.lines.setdefault("MS_TRACCIA_SEZ", [])
    for p, q in zip(trace[:-1], trace[1:]):
        L.append((float(p[0]), float(p[1]), float(q[0]), float(q[1])))
    for p, prev, part in ((trace[0], trace[1], parts[0]), (trace[-1], trace[-2], parts[-1])):
        d2 = part.normal[:2]
        along = np.array([-d2[1], d2[0]])
        tip = p + d2 * 0.5
        L.append((float(p[0]), float(p[1]), float(tip[0]), float(tip[1])))
        for side in (1, -1):
            b = tip - d2 * 0.15 + along * 0.08 * side
            L.append((float(tip[0]), float(tip[1]), float(b[0]), float(b[1])))
        out = p - prev
        out = out / max(float(np.hypot(*out)), 1e-9)
        lab = p + out * 0.3
        plan.texts.append(("MS_TRACCIA_SEZ", float(lab[0]), float(lab[1]), h, letter))


def _trace(plan: View, letter: str, sv: View, lo, hi, over: float = 0.8, h: float = 0.25) -> None:
    """Dash-dot line of the section plane, letter at both ends, arrows towards the viewing direction."""
    d2 = sv.normal[:2]
    along = np.array([-d2[1], d2[0]])
    o = sv.origin[:2]
    ext = np.array([[lo[0], lo[1]], [hi[0], lo[1]], [hi[0], hi[1]], [lo[0], hi[1]]])
    t = (ext - o) @ along
    p1, p2 = o + along * (t.min() - over), o + along * (t.max() + over)
    plan.lines.setdefault("MS_TRACCIA_SEZ", []).append((p1[0], p1[1], p2[0], p2[1]))
    for p, sgn in ((p1, 1), (p2, -1)):
        tip = p + d2 * 0.5
        plan.lines["MS_TRACCIA_SEZ"].append((p[0], p[1], tip[0], tip[1]))
        for side in (1, -1):   # arrow head
            b = tip - d2 * 0.15 + along * 0.08 * side
            plan.lines["MS_TRACCIA_SEZ"].append((tip[0], tip[1], b[0], b[1]))
        lab = p - along * sgn * 0.3
        plan.texts.append(("MS_TRACCIA_SEZ", float(lab[0]), float(lab[1]), h, letter))


# ---------------------------------------------------------------- export

def run_view(v: View, meshes: list[Mesh], pts: Optional[np.ndarray] = None, with_cloud: bool = True) -> None:
    """Cut + projection. A view with parts (user section) is done segment by segment: each segment
    cuts with its own plane, keeps only its stretch of the drawing and is moved to its developed place."""
    if not v.parts:
        if v.cut:
            cut(v, meshes)
            if with_cloud:
                cloud_slice(v, pts)
        project(v, meshes)
        return
    from .sections import clip_shift
    for p in v.parts:
        sv = View(v.name, v.title, p.origin, p.normal, p.u, v.v, depth=v.depth)
        # orthographic view: only solids reaching this stretch can appear (or hide) in it
        ms = [m for m in meshes if (m.verts @ p.u).max() >= p.a - 0.01 and (m.verts @ p.u).min() <= p.b + 0.01]
        cut(sv, ms)
        if with_cloud:
            cloud_slice(sv, pts)
        project(sv, ms)
        for layer, segs in sv.lines.items():
            v.lines.setdefault(layer, []).extend(clip_shift(segs, p.a, p.b, p.offset))
        v.points += [(x - p.a + p.offset, y) for x, y in sv.points if p.a <= x <= p.b]


def build(f, cut_height: float = 1.10, pts: Optional[np.ndarray] = None, with_cloud: bool = True,
          sections: Optional[list] = None, notes: Optional[list] = None) -> list[View]:
    meshes = meshes_from_ifc(f)
    views = standard_views(f, meshes, cut_height, sections=sections, notes=notes)
    for v in views:
        run_view(v, meshes, pts, with_cloud)
    return views


def export_dxf(f, folder: str, base: str, pts: Optional[np.ndarray] = None, cut_height: float = 1.10,
               with_cloud: bool = True, unit: str = "m", sections: Optional[list] = None) -> dict:
    k = UNITS[unit]
    notes: list = []
    views = build(f, cut_height, pts, with_cloud, sections=sections, notes=notes)
    single = os.path.join(folder, "Singoli")
    merged = os.path.join(folder, "Unito")
    os.makedirs(single, exist_ok=True)
    os.makedirs(merged, exist_ok=True)
    paths = []
    for v in views:
        p = os.path.join(single, f"{base}_{v.name}.dxf")
        write_dxf_r12(p, [(v, 0.0, 0.0)], k, unit)
        paths.append(p)
    # merged: plans in the first row, sections in the second, elevations in the third
    rows = [[v for v in views if v.name.startswith("Pianta_")],
            [v for v in views if v.name.startswith("Sezione_")],
            [v for v in views if v.name.startswith("Prospetto_")]]
    placed, y, gap = [], 0.0, 3.0
    for row in rows:
        if not row:
            continue
        x, hmax = 0.0, 0.0
        for v in row:
            x0, y0, x1, y1 = v.bbox()
            placed.append((v, x - x0, y - y1))   # top-left aligned
            x += (x1 - x0) + gap
            hmax = max(hmax, y1 - y0)
        y -= hmax + gap + 1.0
    mp = os.path.join(merged, f"{base}_Unito.dxf")
    write_dxf_r12(mp, placed, k, unit)
    return {"singoli": paths, "unito": mp, "viste": len(views), "note": notes}


def write_dxf_r12(path: str, placed: list, k: float, unit: str) -> None:
    """placed: [(view, dx, dy)] in metres; everything is scaled by k (m → chosen unit)."""
    def g(code, val):
        return f"{code}\n{val}\n"
    fmt = (lambda v: f"{v * k:.4f}") if k == 1 else (lambda v: f"{v * k:.2f}")
    dash = 0.3 * k   # dash-dot pattern in drawing units (30 cm in the model)
    out = [g(0, "SECTION"), g(2, "HEADER"), g(9, "$ACADVER"), g(1, "AC1009"),
           g(9, "$INSBASE"), g(10, 0.0), g(20, 0.0), g(30, 0.0), g(9, "$LTSCALE"), g(40, 1.0),
           g(0, "ENDSEC"), g(0, "SECTION"), g(2, "TABLES"),
           g(0, "TABLE"), g(2, "LTYPE"), g(70, 2),
           g(0, "LTYPE"), g(2, "CONTINUOUS"), g(70, 0), g(3, "Solid line"), g(72, 65), g(73, 0), g(40, 0.0),
           g(0, "LTYPE"), g(2, "DASHDOT"), g(70, 0), g(3, "Dash dot __ . __ . __"), g(72, 65), g(73, 4),
           g(40, f"{dash * 1.6:.4f}"), g(49, f"{dash:.4f}"), g(49, f"{-dash * 0.3:.4f}"), g(49, "0.0"),
           g(49, f"{-dash * 0.3:.4f}"),
           g(0, "ENDTAB"), g(0, "TABLE"), g(2, "LAYER"), g(70, len(LAYERS))]
    for name, (col, lt) in LAYERS.items():
        out += [g(0, "LAYER"), g(2, name), g(70, 0), g(62, col), g(6, lt)]
    out += [g(0, "ENDTAB"), g(0, "ENDSEC"), g(0, "SECTION"), g(2, "ENTITIES")]
    for v, dx, dy in placed:
        for layer, segs in v.lines.items():
            for x1, y1, x2, y2 in segs:
                out += [g(0, "LINE"), g(8, layer), g(10, fmt(x1 + dx)), g(20, fmt(y1 + dy)), g(30, "0.0"),
                        g(11, fmt(x2 + dx)), g(21, fmt(y2 + dy)), g(31, "0.0")]
        for x, y in v.points:
            out += [g(0, "POINT"), g(8, "MS_NUVOLA"), g(10, fmt(x + dx)), g(20, fmt(y + dy)), g(30, "0.0")]
        for layer, x, y, h, text in v.texts:
            out += [g(0, "TEXT"), g(8, layer), g(10, fmt(x + dx)), g(20, fmt(y + dy)), g(30, "0.0"),
                    g(40, fmt(h)), g(1, text.replace("\n", " ")), g(72, 1), g(73, 2),
                    g(11, fmt(x + dx)), g(21, fmt(y + dy)), g(31, "0.0")]
        x0, y0, x1, y1 = v.bbox()
        tx, ty = x0 + dx, y0 + dy - 0.7
        out += [g(0, "TEXT"), g(8, "MS_CARTIGLIO"), g(10, fmt(tx)), g(20, fmt(ty)), g(30, "0.0"), g(40, fmt(0.3)),
                g(1, f"{v.title} - unita: {unit}")]
    out += [g(0, "ENDSEC"), g(0, "EOF")]
    with open(path, "w", encoding="ascii", errors="replace", newline="\r\n") as fh:
        fh.write("".join(out))


def merge_collinear(segs: list, ang_tol: float = 1e-3, off_tol: float = 5e-4, gap: float = 1e-4,
                    drop_shared: bool = False) -> list:
    """Triangulated faces give many pieces of the same line: group by line, union the intervals.
    Segments may carry a 5th item, the id of the solid they come from. With drop_shared, a stretch
    covered by two different solids (wall against wall at a mitre, wall standing on a slab) is an
    internal joint, not an edge of the section, and is removed."""
    groups: dict = {}
    for sg in segs:
        x1, y1, x2, y2 = sg[:4]
        src = sg[4] if len(sg) > 4 else 0
        dx, dy = x2 - x1, y2 - y1
        L = math.hypot(dx, dy)
        if L < 1e-6:
            continue
        a = math.atan2(dy, dx) % math.pi
        ux, uy = math.cos(a), math.sin(a)
        off = -uy * x1 + ux * y1
        key = (round(a / ang_tol), round(off / off_tol))
        t1, t2 = sorted((ux * x1 + uy * y1, ux * x2 + uy * y2))
        groups.setdefault(key, (a, off, []))[2].append((t1, t2, src))
    out = []
    for a, off, iv in groups.values():
        ux, uy = math.cos(a), math.sin(a)
        if drop_shared and len({s_ for _, _, s_ in iv}) > 1:
            iv = _single_cover(iv, gap)
        else:
            iv = [(t1, t2) for t1, t2, _ in iv]
        if not iv:
            continue
        iv.sort()
        cur = list(iv[0])
        for t1, t2 in iv[1:] + [(math.inf, math.inf)]:
            if t1 <= cur[1] + gap:
                cur[1] = max(cur[1], t2)
                continue
            out.append((ux * cur[0] - uy * off, uy * cur[0] + ux * off,
                        ux * cur[1] - uy * off, uy * cur[1] + ux * off))
            cur = [t1, t2]
    return out


def _single_cover(iv: list, gap: float) -> list:
    """Parts of the line covered by exactly one source solid."""
    per: dict = {}
    for t1, t2, s_ in iv:
        per.setdefault(s_, []).append((t1, t2))
    events = []
    for lst in per.values():   # union per solid first, so a solid never counts twice
        lst.sort()
        cur = list(lst[0])
        for t1, t2 in lst[1:] + [(math.inf, math.inf)]:
            if t1 <= cur[1] + gap:
                cur[1] = max(cur[1], t2)
                continue
            events += [(cur[0], 1), (cur[1], -1)]
            cur = [t1, t2]
    events.sort()
    out, n, start = [], 0, None
    for t, dn in events:
        if n == 1 and start is not None and t - start > gap:
            out.append((start, t))
        n += dn
        start = t
    return out


def cloud_slice(view: View, pts: np.ndarray, half: float = 0.01, cell: float = 0.01, cap: int = 60000) -> None:
    if pts is None or not len(pts):
        return
    d = (pts - view.origin) @ view.normal
    sel = pts[np.abs(d) < half]
    if not len(sel):
        return
    uv = np.stack([sel @ view.u, sel @ view.v], axis=1)
    uv = np.unique(np.round(uv / cell), axis=0) * cell     # one point per cm cell
    if len(uv) > cap:
        uv = uv[:: int(math.ceil(len(uv) / cap))]
    view.points = [tuple(p) for p in uv]



def _space_label(m: Mesh):
    """Floor area and centroid of a space from its downward-facing triangles at the bottom."""
    v, fc = m.verts, m.faces
    zmin = v[:, 2].min()
    tri = v[fc]
    flat = np.all(np.abs(tri[:, :, 2] - zmin) < 1e-4, axis=1)
    t = tri[flat][:, :, :2]
    if not len(t):
        return None
    a = 0.5 * np.abs((t[:, 1, 0] - t[:, 0, 0]) * (t[:, 2, 1] - t[:, 0, 1]) -
                     (t[:, 2, 0] - t[:, 0, 0]) * (t[:, 1, 1] - t[:, 0, 1]))
    c = (t.mean(axis=1) * a[:, None]).sum(axis=0) / max(a.sum(), 1e-9)
    return float(a.sum()), c


