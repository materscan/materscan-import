"""IFC prepared for Revit (Inserisci › Collega IFC, or File › Apri › IFC).

Starts from the current model (Bonsai edits included) and writes a separate file; the working
IFC is never changed. What it does:
- removes what Revit cannot use: Bonsai drawing cameras, drawing groups, sheets;
- optional: leaves out spaces and furniture boxes;
- IFC2X3 Coordination View (default, the most reliable import in Revit) or IFC4;
- IFC2X3 has no IfcMapConversion: the georeference goes into IfcSite (lat/lon/elevation) and into
  ePset_MapConversion / ePset_ProjectedCRS, the buildingSMART convention for 2x3;
- one owner history (MaterScan) for every object, as IFC2X3 requires;
- layered walls → IfcWallStandardCase, Pset_WallCommon.IsExternal from the survey;
- IFC4-only geometry (written by Bonsai) rebuilt before migrating to IFC2X3, which has no
  equivalent and would make the migrator fail ("Entity with name '' not found in schema"):
  IfcIndexedPolyCurve → IfcPolyline, IfcPolygonalFaceSet / IfcTriangulatedFaceSet → IfcFacetedBrep.
"""
from __future__ import annotations

import math
from typing import Optional

import ifcopenshell
import ifcopenshell.api
import ifcopenshell.guid
import ifcopenshell.util.element as ue
import ifcopenshell.util.schema


def _run(f, usecase, **kw):
    return ifcopenshell.api.run(usecase, f, **kw)


def _dms(deg: float):
    """IfcCompoundPlaneAngleMeasure: degrees, minutes, seconds, millionths of a second."""
    sign = -1 if deg < 0 else 1
    us = int(round(abs(deg) * 3600e6))          # whole microseconds of arc, so no 60" / 1e6 carry errors
    D, us = divmod(us, 3600 * 10**6)
    M, us = divmod(us, 60 * 10**6)
    S, U = divmod(us, 10**6)
    return [sign * D, sign * M, sign * S, sign * U]


def _clean(g, include_spaces: bool, include_furniture: bool) -> list[str]:
    notes = []
    # Bonsai drawings / sheets
    ann = [a for a in g.by_type("IfcAnnotation") if (a.ObjectType or "") == "DRAWING"]
    for a in ann:
        _run(g, "root.remove_product", product=a)
    for grp in g.by_type("IfcGroup"):
        if (grp.ObjectType or "") in ("DRAWING", "DRAWINGS"):
            _run(g, "group.remove_group", group=grp)
    for doc in list(g.by_type("IfcDocumentInformation")):
        try:
            _run(g, "document.remove_information", information=doc)
        except Exception:  # noqa: BLE001
            pass
    if ann:
        notes.append(f"Tolte {len(ann)} viste di disegno di Bonsai")
    if not include_spaces:
        for s in g.by_type("IfcSpace"):
            _run(g, "root.remove_product", product=s)
    furn = g.by_type("IfcFurniture") + g.by_type("IfcSanitaryTerminal") + g.by_type("IfcFurnishingElement")
    if not include_furniture:
        for e in set(furn):
            _run(g, "root.remove_product", product=e)
    return notes


def _replace_everywhere(g, old, new) -> None:
    for inv in g.get_inverse(old):
        ue.replace_attribute(inv, old, new)


def _remove_if_unused(g, *items) -> None:
    for it in items:
        if it is not None and not g.get_inverse(it):
            g.remove(it)


def _polycurves_to_polylines(g) -> int:
    """IfcIndexedPolyCurve (IFC4) → IfcPolyline. Arc segments keep their three points (chord)."""
    n = 0
    for c in list(g.by_type("IfcIndexedPolyCurve")):
        co = c.Points.CoordList
        idx: list[int] = []
        if c.Segments:
            for seg in c.Segments:
                ids = [int(i) for i in seg.wrappedValue]
                if idx and ids and ids[0] == idx[-1]:
                    ids = ids[1:]
                idx += ids
        else:
            idx = list(range(1, len(co) + 1))
        closed_needed = any(inv.is_a("IfcArbitraryClosedProfileDef") for inv in g.get_inverse(c))
        if closed_needed and idx and idx[0] != idx[-1]:
            idx.append(idx[0])
        pts = [g.createIfcCartesianPoint(tuple(float(x) for x in co[i - 1])) for i in idx]
        new = g.createIfcPolyline(pts)
        _replace_everywhere(g, c, new)
        pl = c.Points
        g.remove(c)
        _remove_if_unused(g, pl)
        n += 1
    return n


def _facesets_to_breps(g) -> int:
    """IfcPolygonalFaceSet / IfcTriangulatedFaceSet (IFC4 tessellation) → IfcFacetedBrep."""
    n = 0
    for fs in list(g.by_type("IfcTessellatedFaceSet")):
        co = fs.Coordinates.CoordList
        pn = list(getattr(fs, "PnIndex", None) or [])
        P = [g.createIfcCartesianPoint(tuple(float(x) for x in p)) for p in co]

        def pt(i):
            return P[(pn[i - 1] if pn else i) - 1]

        loops = []
        if fs.is_a("IfcTriangulatedFaceSet"):
            loops = [([pt(i) for i in tri], []) for tri in fs.CoordIndex]
        else:
            for face in fs.Faces:
                inner = [[pt(i) for i in ring] for ring in (getattr(face, "InnerCoordIndices", None) or [])]
                loops.append(([pt(i) for i in face.CoordIndex], inner))
        faces = []
        for outer, inner in loops:
            bounds = [g.createIfcFaceOuterBound(g.createIfcPolyLoop(outer), True)]
            bounds += [g.createIfcFaceBound(g.createIfcPolyLoop(r), True) for r in inner]
            faces.append(g.createIfcFace(bounds))
        brep = g.createIfcFacetedBrep(g.createIfcClosedShell(faces))
        for inv in g.get_inverse(fs):
            if inv.is_a("IfcShapeRepresentation") and inv.RepresentationType in ("Tessellation", "Triangulation"):
                inv.RepresentationType = "Brep"
        _replace_everywhere(g, fs, brep)
        old_faces = list(fs.Faces) if fs.is_a("IfcPolygonalFaceSet") else []
        coords = fs.Coordinates
        g.remove(fs)
        for fc in old_faces:
            _remove_if_unused(g, fc)
        _remove_if_unused(g, coords)
        n += 1
    return n


def _fill_optional_positions(g) -> int:
    """IFC4 lets IfcSweptAreaSolid.Position be empty (= origin); IFC2X3 requires it."""
    n = 0
    origin = None
    for e in g.by_type("IfcSweptAreaSolid"):
        if e.Position is None:
            if origin is None:
                origin = g.createIfcAxis2Placement3D(g.createIfcCartesianPoint((0.0, 0.0, 0.0)), None, None)
            e.Position = origin
            n += 1
    return n


def _to_2x3(g):
    import ifcpatch
    # classes with no IFC2X3 occurrence: map to the closest one Revit understands
    for e in g.by_type("IfcFurniture"):
        ue_type = e.ObjectType or e.Name or "Arredo"
        e = ifcopenshell.util.schema.reassign_class(g, e, "IfcFurnishingElement")
        e.ObjectType = ue_type
    for e in g.by_type("IfcSanitaryTerminal"):
        ot = e.ObjectType or e.Name or "Sanitario"
        e = ifcopenshell.util.schema.reassign_class(g, e, "IfcFlowTerminal")
        e.ObjectType = ot
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):   # the migrator prints every entity
        return ifcpatch.execute({"input": "materscan", "file": g, "recipe": "Migrate", "arguments": ["IFC2X3"]})


def _single_owner_history(out) -> None:
    person = out.create_entity("IfcPerson", FamilyName="MaterScan")
    org = out.create_entity("IfcOrganization", Name="MaterScan")
    po = out.create_entity("IfcPersonAndOrganization", ThePerson=person, TheOrganization=org)
    app = out.create_entity("IfcApplication", ApplicationDeveloper=org, Version="1",
                            ApplicationFullName="MaterScan Blender add-on", ApplicationIdentifier="MaterScan")
    oh = out.create_entity("IfcOwnerHistory", OwningUser=po, OwningApplication=app,
                           ChangeAction="ADDED", CreationDate=int(__import__("time").time()))
    old = set(out.by_type("IfcOwnerHistory")) - {oh}
    for e in out.by_type("IfcRoot"):
        e.OwnerHistory = oh
    # remove the migrator's histories and what only they referenced
    for h in old:
        out.remove(h)
    for cls in ("IfcApplication", "IfcPersonAndOrganization", "IfcPerson", "IfcOrganization"):
        for e in out.by_type(cls):
            if e not in (app, po, person, org) and not out.get_total_inverses(e):
                out.remove(e)


def _georef_2x3(out, geo: Optional[dict]) -> None:
    if not geo:
        return
    site = (out.by_type("IfcSite") or [None])[0]
    if site is None:
        return
    if geo.get("lat") is not None and geo.get("lon") is not None:
        site.RefLatitude = _dms(float(geo["lat"]))
        site.RefLongitude = _dms(float(geo["lon"]))
    o = geo.get("origin") or {}
    if o:
        site.RefElevation = float(o.get("H", 0.0))
        beta = math.radians(float(geo.get("bearingLocalY_deg", 0.0)))
        _run(out, "pset.edit_pset", pset=_run(out, "pset.add_pset", product=site, name="ePset_MapConversion"),
             properties={"Eastings": float(o["E"]), "Northings": float(o["N"]),
                         "OrthogonalHeight": float(o.get("H", 0.0)),
                         "XAxisAbscissa": math.cos(beta), "XAxisOrdinate": -math.sin(beta), "Scale": 1.0})
        _run(out, "pset.edit_pset", pset=_run(out, "pset.add_pset", product=site, name="ePset_ProjectedCRS"),
             properties={"Name": geo.get("crs", "EPSG:6707"), "Description": "RDN2008 / UTM zone 32N",
                         "GeodeticDatum": "RDN2008", "MapProjection": "UTM", "MapZone": "32N"})


def _wall_props(out) -> None:
    for w in out.by_type("IfcWall"):
        mats = ue.get_material(w)
        if mats is not None and mats.is_a("IfcMaterialLayerSetUsage") and w.is_a() == "IfcWall" \
                and out.schema == "IFC2X3":
            w = ifcopenshell.util.schema.reassign_class(out, w, "IfcWallStandardCase")
        ms = ue.get_pset(w, "MaterScan") or {}
        internal = "spessore_misurato_m" in ms or str(ms.get("Spessore", "")).startswith("misurato")
        ps = ue.get_pset(w, "Pset_WallCommon")
        pset = out.by_id(ps["id"]) if ps else _run(out, "pset.add_pset", product=w, name="Pset_WallCommon")
        _run(out, "pset.edit_pset", pset=pset, properties={"IsExternal": not internal, "Reference": "Rilievo MaterScan"})


def export_for_revit(src: ifcopenshell.file, path: str, *, schema: str = "IFC2X3",
                     geo: Optional[dict] = None, include_spaces: bool = True,
                     include_furniture: bool = True) -> list[str]:
    g = ifcopenshell.file.from_string(src.to_string())   # never touch the working model
    notes = _clean(g, include_spaces, include_furniture)
    if schema == "IFC2X3":
        if g.by_type("IfcMapConversion") or g.by_type("IfcProjectedCRS"):
            _run(g, "georeference.remove_georeferencing")
        _polycurves_to_polylines(g)
        _facesets_to_breps(g)
        _fill_optional_positions(g)
        out = _to_2x3(g)
        _georef_2x3(out, geo)
    else:
        out = g
        site = (out.by_type("IfcSite") or [None])[0]
        if site is not None and geo and geo.get("lat") is not None:
            site.RefLatitude, site.RefLongitude = _dms(float(geo["lat"])), _dms(float(geo["lon"]))
    _wall_props(out)
    if schema == "IFC2X3":
        _single_owner_history(out)   # last: the steps above may add their own histories
    out.header.file_description.description = (
        ("ViewDefinition [CoordinationView_V2.0]",) if schema == "IFC2X3" else ("ViewDefinition [DesignTransferView]",))
    out.write(path)
    return notes
