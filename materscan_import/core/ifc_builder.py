"""Build an IFC4 model from a RoomModel with IfcOpenShell (the library inside Bonsai)."""
from __future__ import annotations

import math
from typing import Any, Optional

import numpy as np
import ifcopenshell
import ifcopenshell.api
import ifcopenshell.guid

from .model import RoomModel, Wall

SPACE_LABELS_IT = {
    "kitchen": "Cucina", "bedroom": "Camera", "bathroom": "Bagno", "livingRoom": "Soggiorno",
    "diningRoom": "Sala da pranzo", "unidentified": "Locale",
}
OBJECT_CLASS = {
    "stairs": ("IfcStair", None), "toilet": ("IfcSanitaryTerminal", "TOILETPAN"),
    "sink": ("IfcSanitaryTerminal", "SINK"), "bathtub": ("IfcSanitaryTerminal", "BATH"),
    "fireplace": ("IfcFurnishingElement", None),
}
OBJECT_NAME_IT = {
    "storage": "Contenitore", "refrigerator": "Frigorifero", "stove": "Piano cottura", "bed": "Letto",
    "sink": "Lavello", "washerDryer": "Lavatrice", "toilet": "WC", "bathtub": "Vasca", "oven": "Forno",
    "dishwasher": "Lavastoviglie", "table": "Tavolo", "sofa": "Divano", "chair": "Sedia",
    "fireplace": "Camino", "television": "TV", "stairs": "Scala",
}


WINDOW_OFFSET_SIGN = 1.0


def run(f, usecase, **kw):
    return ifcopenshell.api.run(usecase, f, **kw)


def build_ifc(model: RoomModel, *, name: str = "MaterScan", manifest: Optional[dict] = None,
              slab_thickness: float = 0.20, include_ceilings: bool = True,
              include_objects: bool = True, bonsai_walls: bool = True) -> ifcopenshell.file:
    f = ifcopenshell.file(schema="IFC4")
    project = run(f, "root.create_entity", ifc_class="IfcProject", name=name)
    run(f, "unit.assign_unit", length={"is_metric": True, "raw": "METERS"})
    model3d = run(f, "context.add_context", context_type="Model")
    body = run(f, "context.add_context", context_type="Model", context_identifier="Body",
               target_view="MODEL_VIEW", parent=model3d)

    site = run(f, "root.create_entity", ifc_class="IfcSite", name="Sito")
    building = run(f, "root.create_entity", ifc_class="IfcBuilding", name=name)
    run(f, "aggregate.assign_object", products=[site], relating_object=project)
    run(f, "aggregate.assign_object", products=[building], relating_object=site)

    storeys = {}
    for idx in sorted(model.stories):
        st = run(f, "root.create_entity", ifc_class="IfcBuildingStorey", name=model.stories[idx])
        st.Elevation = model.story_elevation(idx)
        run(f, "aggregate.assign_object", products=[st], relating_object=building)
        storeys[idx] = st

    if manifest:
        _georef(f, manifest.get("geo"))
        _project_pset(f, project, manifest)

    plan = run(f, "context.add_context", context_type="Plan")
    axis_ctx = run(f, "context.add_context", context_type="Plan", context_identifier="Axis",
                   target_view="GRAPH_VIEW", parent=plan)
    types: dict[int, Any] = {}
    ifc_walls = {}
    for w in model.walls:
        if bonsai_walls:
            w.extend_start = w.extend_end = 0.0   # corners are closed by the IFC joins instead
        ifc_walls[id(w)] = _wall(f, body, storeys[w.story], w, axis_ctx=axis_ctx if bonsai_walls else None,
                                 wall_type=_wall_type(f, types, w.thickness) if bonsai_walls else None)
    if bonsai_walls:
        # standard walls with layers + IfcRelConnectsPathElements: Bonsai mitres/butts the corners
        # and keeps them joined when a wall is edited
        for a, b, kind in model.joins:
            try:
                run(f, "geometry.connect_wall", wall1=ifc_walls[id(a)], wall2=ifc_walls[id(b)],
                    is_atpath=(kind == "T"))
            except Exception as e:  # noqa: BLE001
                model.notes.append(f"Giunzione {a.id[:8]}-{b.id[:8]} non creata: {e}")
        for w in model.walls:
            try:
                run(f, "geometry.regenerate_wall_representation", wall=ifc_walls[id(w)],
                    length=float(w.length), height=float(w.height))
            except Exception as e:  # noqa: BLE001
                model.notes.append(f"Muro {w.id[:8]}: geometria con giunzioni non rigenerata ({e}).")

    for fl in model.floors:
        st = storeys[fl.story]
        poly = _pts2(fl.polygon)
        slab = run(f, "root.create_entity", ifc_class="IfcSlab", name="Pavimento", predefined_type="FLOOR")
        rep = run(f, "geometry.add_slab_representation", context=body, depth=slab_thickness, polyline=poly)
        run(f, "geometry.assign_representation", product=slab, representation=rep)
        run(f, "geometry.edit_object_placement", product=slab, matrix=_m(0, 0, fl.elevation - slab_thickness))
        run(f, "spatial.assign_container", products=[slab], relating_structure=st)
        _pset(f, slab, "MaterScan", {"Origine": "RoomPlan", **_flat(fl.refine)})
        if include_ceilings and fl.ceiling is not None:
            c = run(f, "root.create_entity", ifc_class="IfcSlab", name="Solaio superiore", predefined_type="FLOOR")
            rep = run(f, "geometry.add_slab_representation", context=body, depth=slab_thickness, polyline=poly)
            run(f, "geometry.assign_representation", product=c, representation=rep)
            run(f, "geometry.edit_object_placement", product=c, matrix=_m(0, 0, fl.ceiling))
            run(f, "spatial.assign_container", products=[c], relating_structure=st)
            _pset(f, c, "MaterScan", {"Origine": "Nuvola (picco quote)"})

    for i, sp in enumerate(model.spaces, 1):
        st = storeys[sp.story]
        elev = model.story_elevation(sp.story)
        h = max((w.height for w in model.walls if w.story == sp.story), default=2.7)
        space = run(f, "root.create_entity", ifc_class="IfcSpace",
                    name=f"{SPACE_LABELS_IT.get(sp.label, sp.label)} {i}")
        rep = run(f, "geometry.add_slab_representation", context=body, depth=float(h),
                  polyline=_pts2(sp.polygon))
        run(f, "geometry.assign_representation", product=space, representation=rep)
        run(f, "geometry.edit_object_placement", product=space, matrix=_m(0, 0, elev))
        run(f, "aggregate.assign_object", products=[space], relating_object=st)

    if include_objects:
        for o in model.objects:
            cls, ptype = OBJECT_CLASS.get(o.category, ("IfcFurniture", None))
            kw = {"predefined_type": ptype} if ptype else {}
            el = run(f, "root.create_entity", ifc_class=cls,
                     name=OBJECT_NAME_IT.get(o.category, o.category), **kw)
            sx, sy, sz = (float(v) for v in o.size)
            verts, faces = _box(sx, sy, sz)
            rep = run(f, "geometry.add_mesh_representation", context=body, vertices=[verts], faces=[faces])
            run(f, "geometry.assign_representation", product=el, representation=rep)
            a = math.radians(o.rotation_deg)
            base = o.center - np.array([0, 0, sz / 2])
            run(f, "geometry.edit_object_placement", product=el,
                matrix=_m(base[0], base[1], base[2], a))
            run(f, "spatial.assign_container", products=[el], relating_structure=storeys[o.story])
            _pset(f, el, "MaterScan", {"Categoria RoomPlan": o.category, "Confidenza": o.confidence,
                                       "Nota": "Ingombro a scatola, non geometria reale"})
    return f


# ---------------------------------------------------------------- walls

def _wall_type(f, cache: dict, thickness: float):
    """One IfcWallType per thickness (mm), with a single-layer material set."""
    mm = int(round(thickness * 1000))
    if mm in cache:
        return cache[mm]
    wt = run(f, "root.create_entity", ifc_class="IfcWallType", name=f"Muro rilevato {mm / 10:g} cm",
             predefined_type="STANDARD")
    mat = run(f, "material.add_material", name="Muratura (da definire)", category="")
    ls = run(f, "material.add_material_set", name=wt.Name, set_type="IfcMaterialLayerSet")
    layer = run(f, "material.add_layer", layer_set=ls, material=mat)
    run(f, "material.edit_layer", layer=layer, attributes={"LayerThickness": mm / 1000.0})
    run(f, "material.assign_material", products=[wt], type="IfcMaterialLayerSet", material=ls)
    cache[mm] = wt
    return wt


def _wall(f, body, storey, w: Wall, axis_ctx=None, wall_type=None):
    # create_2pt_wall puts the thickness on the LEFT of p1->p2. Choose the direction
    # so that left == outside of the room.
    p1 = w.p1 - w.dir * w.extend_start
    p2 = w.p2 + w.dir * w.extend_end
    left = np.array([-w.dir[1], w.dir[0]])
    flipped = np.dot(left, w.out) < 0
    a, b = (p2, p1) if flipped else (p1, p2)
    L = float(np.linalg.norm(b - a))
    wall = run(f, "root.create_entity", ifc_class="IfcWall", name="Muro", predefined_type="STANDARD")
    rep = run(f, "geometry.create_2pt_wall", element=wall, context=body,
              p1=(float(a[0]), float(a[1])), p2=(float(b[0]), float(b[1])),
              elevation=float(w.base), height=float(w.height), thickness=float(w.thickness))
    run(f, "geometry.assign_representation", product=wall, representation=rep)
    if axis_ctx is not None:
        arep = run(f, "geometry.add_axis_representation", context=axis_ctx, axis=[(0.0, 0.0), (L, 0.0)])
        run(f, "geometry.assign_representation", product=wall, representation=arep)
    if wall_type is not None:
        run(f, "type.assign_type", related_objects=[wall], relating_type=wall_type)
    run(f, "spatial.assign_container", products=[wall], relating_structure=storey)
    _pset(f, wall, "MaterScan", {
        "Origine": "RoomPlan", "Confidenza": w.confidence,
        "Spessore": "misurato tra due locali" if "spessore_misurato_m" in w.refine else "valore di default, da verificare",
        "Tratto di muro curvo": w.from_curve, **_flat(w.refine)})

    # openings: local wall frame x along a->b, y outward (thickness), z up
    for op in w.openings:
        along_a = (w.extend_start + op.along) if not flipped else (w.extend_end + w.length - op.along)
        x0 = along_a - op.width / 2
        if x0 < -1e-3 or x0 + op.width > L + 1e-3 or op.width <= 0.05:
            _pset(f, wall, f"MaterScan_Apertura_{op.id[:8]}", {"Nota": "fuori dal muro, non inserita"})
            continue
        sill = float(max(op.sill, 0.0))
        hgt = float(min(op.height, w.height - sill))
        width = float(op.width)
        void = run(f, "root.create_entity", ifc_class="IfcOpeningElement", name="Foro")
        vrep = run(f, "geometry.add_wall_representation", context=body, length=width,
                   height=hgt, thickness=float(w.thickness) + 0.10)
        run(f, "geometry.assign_representation", product=void, representation=vrep)
        run(f, "geometry.edit_object_placement", product=void,
            matrix=_local(a, b, w.base, x0, -0.05, sill))
        run(f, "feature.add_feature", feature=void, element=wall)
        if op.type in ("door", "window"):
            cls = "IfcDoor" if op.type == "door" else "IfcWindow"
            el = run(f, "root.create_entity", ifc_class=cls, name="Porta" if op.type == "door" else "Finestra")
            el.OverallWidth, el.OverallHeight = width, hgt
            if op.type == "door":
                rep = run(f, "geometry.add_door_representation", context=body,
                          overall_width=width, overall_height=hgt,
                          lining_properties={"LiningDepth": float(w.thickness), "LiningThickness": 0.05,
                                             "LiningOffset": 0.0})
            else:
                rep = run(f, "geometry.add_window_representation", context=body,
                          overall_width=width, overall_height=hgt,
                          lining_properties={"LiningDepth": float(min(0.10, w.thickness)), "LiningThickness": 0.05,
                                             "LiningOffset": float(WINDOW_OFFSET_SIGN * (w.thickness - min(0.10, w.thickness)) / 2)})
            run(f, "geometry.assign_representation", product=el, representation=rep)
            run(f, "geometry.edit_object_placement", product=el,
                matrix=_local(a, b, w.base, x0, 0.0, sill))
            run(f, "feature.add_filling", opening=void, element=el)
            run(f, "spatial.assign_container", products=[el], relating_structure=storey)
            _pset(f, el, "MaterScan", {"Origine": "RoomPlan", "Confidenza": op.confidence,
                                       "Davanzale": round(sill, 3)})
    return wall


def _pts2(poly) -> list[tuple[float, float]]:
    """Plain Python floats: recent IfcOpenShell refuses numpy scalars in aggregates."""
    return [(float(p[0]), float(p[1])) for p in poly]


def _local(a, b, base, x, y, z) -> np.ndarray:
    d = (np.asarray(b) - np.asarray(a))
    d = d / np.linalg.norm(d)
    n = np.array([-d[1], d[0]])
    o = np.asarray(a) + d * x + n * y
    return np.array([[d[0], n[0], 0, o[0]], [d[1], n[1], 0, o[1]], [0, 0, 1, base + z], [0, 0, 0, 1]])


def _m(x, y, z, rot=0.0) -> np.ndarray:
    c, s = math.cos(rot), math.sin(rot)
    return np.array([[c, -s, 0, x], [s, c, 0, y], [0, 0, 1, z], [0, 0, 0, 1]], dtype=float)


def _box(sx, sy, sz):
    hx, hy = sx / 2, sy / 2
    v = [(-hx, -hy, 0), (hx, -hy, 0), (hx, hy, 0), (-hx, hy, 0),
         (-hx, -hy, sz), (hx, -hy, sz), (hx, hy, sz), (-hx, hy, sz)]
    fcs = [[0, 3, 2, 1], [4, 5, 6, 7], [0, 1, 5, 4], [1, 2, 6, 5], [2, 3, 7, 6], [3, 0, 4, 7]]
    return v, fcs


# ---------------------------------------------------------------- metadata

def _flat(d: dict) -> dict[str, Any]:
    out = {}
    for k, v in d.items():
        if isinstance(v, float):
            v = round(v, 4)
        out[str(k)] = v
    return out


def _pset(f, product, name: str, props: dict[str, Any]) -> None:
    props = {k: (v.item() if isinstance(v, np.generic) else v) for k, v in props.items()
             if v is not None and v != ""}
    if not props:
        return
    ps = run(f, "pset.add_pset", product=product, name=name)
    run(f, "pset.edit_pset", pset=ps, properties=props)


def _project_pset(f, project, m: dict) -> None:
    proc = m.get("processing") or {}
    _pset(f, project, "MaterScan_Rilievo", {
        "Progetto": m.get("project"), "Scansione": m.get("scan"), "VersionId": m.get("versionId"),
        "Versione": m.get("versionLabel"), "Esportato": m.get("exportedAt"),
        "Dispositivo": (m.get("device") or {}).get("model"),
        "FattoreScala": proc.get("scaleFactor"), "ResiduoScala_m": proc.get("scaleResidual_m"),
        "RMS_registrazione_m": proc.get("registrationRMS_m"),
        "Nota": "Modello da RoomPlan + nuvola LiDAR iPhone: precisione tipica 1-2 cm, verificare con misure di controllo.",
    })


def _georef(f, geo: Optional[dict]) -> None:
    if not geo or not geo.get("origin"):
        return
    o = geo["origin"]
    beta = math.radians(float(geo.get("bearingLocalY_deg", 0.0)))
    # Local +X in grid coordinates: E = x cosβ, N = -x sinβ  (formato-materscan-v1)
    run(f, "georeference.add_georeferencing")
    run(f, "georeference.edit_georeferencing",
        projected_crs={"Name": geo.get("crs", "EPSG:6707"),
                       "Description": "RDN2008 / UTM zone 32N"},
        coordinate_operation={"Eastings": float(o["E"]), "Northings": float(o["N"]),
                              "OrthogonalHeight": float(o.get("H", 0.0)),
                              "XAxisAbscissa": math.cos(beta), "XAxisOrdinate": -math.sin(beta),
                              "Scale": 1.0})
