"""Revit package: one folder with everything needed to share the survey with a Revit user.

<base>_Revit/
    <base>.ifc                 model for Revit (IFC2X3 CV2.0 or IFC4, see revit.py)
    Dynamo/                    <base>_modello_revit.json + MaterScan_in_Revit.dyn (+ .py): rebuilds the model as
                               native, editable Revit walls, doors, windows, floors and rooms
    DXF/Singoli, DXF/Unito     plans, sections, elevations (metres) for Inserisci › Collega CAD
    Nuvola/<base>.pts          optional (off from the panel): Revit needs ReCap to read it
    <base>_materscan_info.txt  survey sheet from the app, when found next to the package
    LEGGIMI.txt                what is inside and how to bring it into Revit
<base>_Revit.zip               the same folder zipped, ready to send

No Blender: usable from the CLI.
"""
from __future__ import annotations

import datetime as dt
import os
import shutil
import zipfile
from typing import Callable, Optional

import numpy as np

from . import drawings, reader, revit, revit_dynamo


def write_pts(pkg: reader.Package, path: str, progress: Optional[Callable[[float], None]] = None) -> int:
    """PTS for CloudCompare/ReCap: count, then 'x y z intensity r g b', '.' decimal, streamed."""
    pm = pkg.manifest.get("points") or {}
    off, scale = float(pm.get("ptsIntensityOffset", 0)), float(pm.get("ptsIntensityScale", 1))
    done = 0
    with open(path, "w", encoding="ascii", newline="\n") as fh:
        fh.write(f"{pkg.point_count}\n")
        for arr in reader.iter_points(pkg):
            inten = np.rint(arr["i"].astype(np.float64) * scale + off).astype(np.int64)
            block = np.column_stack([arr["x"], arr["y"], arr["z"]]).astype(np.float64)
            rows = np.column_stack([block, inten, arr["r"], arr["g"], arr["b"]])
            np.savetxt(fh, rows, fmt="%.4f %.4f %.4f %d %d %d %d")   # '%' formatting ignores the locale
            done += len(arr)
            if progress and pkg.point_count:
                progress(done / pkg.point_count)
    return done


SINGULAR = {"muri": "muro", "solai": "solaio", "porte": "porta", "finestre": "finestra", "locali": "locale",
            "arredi": "arredo"}


def _count(k: str, v: int) -> str:
    return f"{v} {SINGULAR.get(k, k) if v == 1 else k}"


def _readme(base: str, schema: str, pkg: Optional[reader.Package], f_counts: dict, has_dxf: bool,
            pts_count: int, info_name: Optional[str], dyn: Optional[dict] = None, dxf_cloud: bool = False) -> str:
    m = pkg.manifest if pkg else {}
    geo = (m.get("geo") or {}) if m else {}
    o = geo.get("origin") or {}
    dev = m.get("device") or {}
    proc = m.get("processing") or {}
    lines = [
        f"MaterScan – pacchetto per Revit: {base}",
        f"Creato il {dt.datetime.now().strftime('%d/%m/%Y %H:%M')} con l'add-on Blender \"Importa MaterScan\" (materscan.com)",
        "",
        "CONTENUTO",
        f"- {base}.ifc  modello BIM ({'IFC2x3 Coordination View 2.0' if schema == 'IFC2X3' else 'IFC4'}), unità: metri",
        "  " + ", ".join(_count(k, v) for k, v in f_counts.items() if v),
    ]
    if dyn:
        lines.append(f"- Dynamo/  script per ricreare il modello con elementi Revit veri e modificabili "
                     f"({dyn['walls']} muri, {dyn['openings']} aperture, {dyn['floors']} solai, {dyn['rooms']} locali)")
    if has_dxf:
        lines.append("- DXF/Singoli e DXF/Unito  piante, sezioni e prospetti in metri (DXF R12)")
        if dxf_cloud:
            lines.append("  con la fetta di nuvola a ±1 cm dal piano di taglio sul layer MS_NUVOLA: è il rilievo vero, "
                         "serve a controllare muri e spessori al posto della nuvola completa")
    if pts_count:
        n_it = f"{pts_count:,}".replace(",", ".")
        lines.append(f"- Nuvola/{base}.pts  nuvola di punti completa, {n_it} punti")
    if info_name:
        lines.append(f"- {info_name}  scheda del rilievo dall'app")
    lines += ["", "RILIEVO"]
    if m:
        names = list(dict.fromkeys(x for x in (m.get("project"), m.get("scan")) if x))
        lines += [f"- Rilievo: {' - '.join(names) or base}",
                  f"- Data del rilievo: {m.get('createdAt', '?')}  ·  versione: {m.get('versionLabel', '?')}",
                  f"- Dispositivo: {dev.get('model', '?')} ({dev.get('os', '?')})",
                  f"- Fattore di scala applicato: {proc.get('scaleFactor', 1)}"]
    if o:
        lines += [f"- Georeferenza: {geo.get('crs', 'EPSG:6707')} (RDN2008 / UTM 32N), origine del rilievo in "
                  f"E {float(o['E']):.3f}  N {float(o['N']):.3f}  quota {float(o.get('H', 0)):.3f} m",
                  f"  da GPS del telefono: accuratezza circa ±{float(geo.get('horizontalAccuracy_m', 0)):.1f} m, "
                  "quindi indicativa, non da rilievo topografico"]
    else:
        lines.append("- Sistema di riferimento: locale (metri, Z verso l'alto), nessuna georeferenza")
    lines += [
        "",
        "COME PORTARLO IN REVIT",
    ]
    k = 1
    if dyn:
        lines += [
            f"{k}. Modello modificabile (muri, porte, finestre, solai e locali veri di Revit), Revit 2022 o successivo, non LT:",
            "   - apri un progetto nuovo dal modello architettonico (con almeno una famiglia di porte e una di finestre caricate);",
            "   - Gestisci › Dynamo Player › cartella: questa cartella Dynamo › MaterScan in Revit › scegli il file",
            f"     {base}_modello_revit.json › Esegui. (In alternativa: Gestisci › Dynamo, apri MaterScan_in_Revit.dyn, Esegui.)",
            "   - crea i tipi \"MaterScan NN cm\" per i muri e \"MaterScan LxH\" per porte e finestre, poi li cambi come vuoi;",
            "   - se lo rilanci non duplica gli elementi già creati (li riconosce dal commento \"MaterScan:...\");",
            "   - se Dynamo non apre il .dyn: nuovo grafico, nodo Python Script, incolla materscan_revit.py, collega un nodo",
            "     File Path all'ingresso IN[0] ed esegui.",
            "   Muri sulla linea d'asse, spessori dei muri esterni stimati da RoomPlan: controllali sulla nuvola o sull'IFC.",
        ]
        k += 1
    lines += [
        f"{k}. Riferimento: Inserisci › Collega IFC, scegli il file .ifc. Posizionamento: \"Automatico - Da origine a origine\""
        + (" (oppure \"Da coordinate condivise\" se il progetto Revit è già georeferenziato in EPSG:6707)." if o else "."),
        "   È di sola lettura: Revit non rende modificabili i muri di un IFC che non viene da Revit (per quello serve il punto 1).",
        "   Revit crea un .ifc.RVT accanto all'IFC: tienilo nella stessa cartella.",
    ]
    k += 1
    if has_dxf:
        lines.append(f"{k}. Disegni: Inserisci › Collega CAD, Unità di importazione: Metri, Posizionamento: Da origine a origine."
                     + (" Accendi il layer MS_NUVOLA per confrontare i muri con i punti rilevati." if dxf_cloud else ""))
        k += 1
    if pts_count:
        lines.append(f"{k}. Nuvola: Revit legge solo .rcp/.rcs; apri {base}.pts in Autodesk ReCap, salva il progetto .rcp, poi in Revit "
                     "Inserisci › Nuvola di punti, Posizionamento: Da origine a origine.")
    lines += [
        "",
        "LIMITI",
        "- Rilievo con LiDAR di iPhone/iPad: precisione tipica ±1–2 cm a breve distanza, possibile deriva su ambienti lunghi.",
        "- Muri, solai e aperture vengono da RoomPlan riallineato sulla nuvola: spessori dei muri esterni stimati.",
        "- Revit importa la geometria per categoria (muri, porte, finestre, arredi), non come famiglie native modificabili.",
        "",
        "Contatti: info@materscan.com · materscan.com",
    ]
    return "\n".join(lines) + "\n"


def build_package(f, base_dir: str, base: str, *, schema: str = "IFC2X3", pkg_path: Optional[str] = None,
                  include_spaces: bool = True, include_furniture: bool = True,
                  with_dxf: bool = True, dxf_options: Optional[dict] = None,
                  with_cloud: bool = False, make_zip: bool = True, with_dynamo: bool = True,
                  progress: Optional[Callable[[str, float], None]] = None) -> dict:
    def step(label, frac=0.0):
        if progress:
            progress(label, frac)

    folder = os.path.join(base_dir, f"{base}_Revit")
    os.makedirs(folder, exist_ok=True)
    pkg = reader.open_package(pkg_path) if pkg_path and os.path.exists(pkg_path) else None
    notes: list[str] = []

    step("IFC", 0.0)
    ifc_path = os.path.join(folder, f"{base}.ifc")
    notes += revit.export_for_revit(f, ifc_path, schema=schema, geo=pkg.geo if pkg else None,
                                    include_spaces=include_spaces, include_furniture=include_furniture)
    import ifcopenshell
    out = ifcopenshell.open(ifc_path)
    counts = {"muri": len(out.by_type("IfcWall")), "solai": len(out.by_type("IfcSlab")),
              "porte": len(out.by_type("IfcDoor")), "finestre": len(out.by_type("IfcWindow")),
              "locali": len(out.by_type("IfcSpace")),
              "arredi": len(out.by_type("IfcFurnishingElement")) + len(out.by_type("IfcFlowTerminal"))}

    dyn = None
    if with_dynamo:
        step("Dynamo", 0.15)
        dyn = revit_dynamo.write_dynamo_folder(f, os.path.join(folder, "Dynamo"), base,
                                               name=pkg.name if pkg else base)
        notes += dyn["notes"]

    has_dxf = dxf_cloud = False
    if with_dxf:
        step("DXF", 0.2)
        o = dict(dxf_options or {})
        pts = None
        if pkg and o.pop("with_cloud_slice", True):
            pts = reader.xyz(reader.read_points(pkg, max_points=3_000_000))
        res = drawings.export_dxf(f, os.path.join(folder, "DXF"), base, pts,
                                  cut_height=o.get("cut_height", 1.10), with_cloud=pts is not None,
                                  unit="m", sections=o.get("sections"))
        notes += res.get("note", [])
        has_dxf, dxf_cloud = True, pts is not None

    pts_count = 0
    if with_cloud and pkg and pkg.point_count:
        os.makedirs(os.path.join(folder, "Nuvola"), exist_ok=True)
        pts_count = write_pts(pkg, os.path.join(folder, "Nuvola", f"{base}.pts"),
                              progress=lambda x: step("nuvola", 0.4 + 0.4 * x))

    info_name = None
    if pkg_path:
        info = os.path.splitext(pkg_path)[0] + "_materscan_info.txt"
        if os.path.exists(info):
            info_name = os.path.basename(info)
            shutil.copyfile(info, os.path.join(folder, info_name))

    with open(os.path.join(folder, "LEGGIMI.txt"), "w", encoding="utf-8") as fh:
        fh.write(_readme(base, schema, pkg, counts, has_dxf, pts_count, info_name, dyn, dxf_cloud))

    zip_path = None
    if make_zip:
        step("zip", 0.85)
        zip_path = os.path.join(base_dir, f"{base}_Revit.zip")
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
            for root, _, files in os.walk(folder):
                for name in sorted(files):
                    if name.startswith(".") or name.endswith(".ifc.RVT"):
                        continue
                    p = os.path.join(root, name)
                    z.write(p, os.path.join(os.path.basename(folder), os.path.relpath(p, folder)))
    step("fatto", 1.0)
    return {"folder": folder, "ifc": ifc_path, "zip": zip_path, "notes": notes, "points": pts_count, "counts": counts,
            "dynamo": dyn}
