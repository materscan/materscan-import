"""MaterScan side panel (3D view › N › MaterScan): views for Bonsai and DXF export."""
from __future__ import annotations

import json
import os

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty, StringProperty


class MaterScanSceneProps(bpy.types.PropertyGroup):
    package_path: StringProperty(name="Pacchetto", subtype="FILE_PATH")
    ifc_path: StringProperty(name="IFC", subtype="FILE_PATH")
    walls: IntProperty()
    openings: IntProperty()
    flagged: IntProperty()
    cut_height: FloatProperty(name="Quota di taglio pianta", default=1.10, min=0.3, max=2.5, unit="LENGTH",
                              description="Altezza del piano di taglio sopra il pavimento di ogni piano (DXF)")
    dxf_cloud: BoolProperty(name="Fetta di nuvola nel DXF", default=True,
                            description="Punti della nuvola a ±1 cm dal piano di taglio, layer MS_NUVOLA, per il controllo")
    views_plans: BoolProperty(name="Piante", default=True)
    views_elevations: BoolProperty(name="Prospetti", default=True)
    views_sections: BoolProperty(name="Sezioni", default=True,
                                 description="Sezioni verticali: le tue (riquadro Sezioni verticali) oppure, se non ne hai "
                                             "messe, due automatiche a croce al centro del modello (A-A e B-B)")
    margin: FloatProperty(name="Spazio attorno al modello", default=1.5, min=0.2, max=10, unit="LENGTH",
                          description="Bordo vuoto lasciato intorno al modello in ogni vista e tavola, per lato: "
                                      "lo spazio per quote e scritte. Con 1,5 m il disegno arriva a 1,5 m dal bordo "
                                      "della vista. Non cambia il modello né la scala")
    last_dxf_folder: StringProperty(subtype="DIR_PATH")
    dxf_unit: EnumProperty(name="Unità DXF", default="m", items=[
        ("m", "Metri", "1 unità = 1 m"), ("cm", "Centimetri", "1 unità = 1 cm"), ("mm", "Millimetri", "1 unità = 1 mm")])
    sheet_size: EnumProperty(name="Formato tavole", default="A3", items=[
        ("A3", "A3", ""), ("A2", "A2", ""), ("A1", "A1", ""), ("A4", "A4", "")])
    revit_schema: EnumProperty(name="Formato", default="IFC2X3", items=[
        ("IFC2X3", "IFC2x3 (consigliato)", "Coordination View 2.0: l'import più affidabile in Revit"),
        ("IFC4", "IFC4", "Per Revit 2024 e successivi; mantiene IfcMapConversion"),
    ])
    revit_spaces: BoolProperty(name="Locali", default=True, description="Includi gli IfcSpace (locali con nome e area)")
    revit_furniture: BoolProperty(name="Arredi", default=True, description="Includi gli ingombri degli arredi")
    revit_dxf: BoolProperty(name="DXF", default=True,
                            description="Piante, sezioni e prospetti in metri nella sottocartella DXF")
    revit_dynamo: BoolProperty(name="Dynamo", default=True,
                               description="Script Dynamo che ricrea in Revit muri, porte, finestre, solai e locali "
                                           "veri e modificabili (Revit 2022+, non LT)")
    revit_zip: BoolProperty(name="Zip", default=True, description="Crea anche <rilievo>_Revit.zip da condividere")
    last_revit_path: StringProperty(subtype="FILE_PATH")
    last_revit_zip: StringProperty(subtype="FILE_PATH")
    last_revit_dir: StringProperty(subtype="DIR_PATH")


# ---------------------------------------------------------------- helpers

def _bonsai_file():
    try:
        import bonsai.tool as tool
        return tool.Ifc.get()
    except Exception:  # noqa: BLE001
        return None


def _ifc_file(st):
    f = _bonsai_file()
    if f is not None:
        return f
    if st.ifc_path and os.path.exists(bpy.path.abspath(st.ifc_path)):
        import ifcopenshell
        return ifcopenshell.open(bpy.path.abspath(st.ifc_path))
    return None


def _rename_drawing(f, cam, name: str) -> None:
    """Rename a Bonsai drawing everywhere (annotation, group, document, SVG path, camera)."""
    import bonsai.tool as tool
    import ifcopenshell.api
    el = tool.Ifc.get_entity(cam)
    if el is None:
        return
    ifcopenshell.api.attribute.edit_attributes(f, product=el, attributes={"Name": name})
    for rel in getattr(el, "HasAssignments", None) or []:
        g = getattr(rel, "RelatingGroup", None)
        if g is not None and (g.ObjectType or "") == "DRAWING":
            ifcopenshell.api.attribute.edit_attributes(f, product=g, attributes={"Name": name})
    ref = tool.Drawing.get_drawing_document(el)
    if ref is not None:
        info = getattr(ref, "ReferencedDocument", None)
        if info is None and getattr(ref, "ReferenceToDocument", None):
            info = ref.ReferenceToDocument[0]
        if info is not None:
            ifcopenshell.api.document.edit_information(f, information=info, attributes={"Name": name})
        ifcopenshell.api.document.edit_reference(f, reference=ref,
                                                 attributes={"Location": tool.Drawing.get_default_drawing_path(name)})
    cam.name = f"IfcAnnotation/{name}"
    cam.data.name = cam.name


def _orient_section_camera(cam, part, z: float) -> None:
    """Section camera on the plane of `part`, looking along its normal, up = Z; placement written to IFC."""
    from mathutils import Matrix, Vector
    n = Vector(tuple(part.normal))
    right = n.cross(Vector((0.0, 0.0, 1.0)))
    M = Matrix((tuple(right), (0.0, 0.0, 1.0), tuple(-n))).transposed().to_4x4()
    M.translation = Vector((float(part.origin[0]), float(part.origin[1]), float(z)))
    cam.matrix_world = M
    bpy.context.view_layer.update()
    bpy.ops.bim.edit_object_placement(obj=cam.name)


def _walls_bbox(f):
    import numpy as np
    import ifcopenshell.geom
    s = ifcopenshell.geom.settings()
    s.set(s.USE_WORLD_COORDS, True)
    vs = []
    for w in f.by_type("IfcWall"):
        try:
            sh = ifcopenshell.geom.create_shape(s, w)
            vs.append(np.array(sh.geometry.verts).reshape(-1, 3))
        except Exception:  # noqa: BLE001
            pass
    if not vs:
        return None
    v = np.vstack(vs)
    return v.min(axis=0), v.max(axis=0)


# ---------------------------------------------------------------- operators

class MATERSCAN_OT_create_views(bpy.types.Operator):
    bl_idname = "materscan.create_views"
    bl_label = "Crea viste"
    bl_description = ("Crea in Bonsai le viste di disegno: una pianta per piano, i 4 prospetti e le sezioni "
                      "(quelle che hai messo in Sezioni verticali, altrimenti A e B in mezzo al modello). "
                      "Poi in Bonsai › Disegni si generano SVG/PDF e tavole")
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if _bonsai_file() is None:
            cls.poll_message_set("Serve un progetto IFC aperto in Bonsai (importa prima il rilievo)")
            return False
        return True

    def execute(self, context):
        import bonsai.tool as tool
        st = context.scene.materscan
        f = tool.Ifc.get()
        bb = _walls_bbox(f)
        if bb is None:
            self.report({"ERROR"}, "Nessun muro nel modello")
            return {"CANCELLED"}
        lo, hi = bb
        cx, cy, cz = (lo + hi) / 2
        size = hi - lo
        m = st.margin
        props = tool.Drawing.get_document_props()
        cursor = context.scene.cursor
        saved = cursor.location.copy()
        made, failed, jogged, user = [], [], [], []
        from . import sections_ui as secui
        from .core import sections as S

        def add(target, hint, loc, ortho, depth):
            before = {o.name for o in bpy.data.objects if o.type == "CAMERA"}
            cursor.location = loc
            try:
                props.target_view = target
                props.location_hint = hint
                bpy.ops.bim.add_drawing()
            except Exception as e:  # noqa: BLE001
                failed.append(f"{target} {hint}: {e}")
                return []
            new = [o for o in bpy.data.objects if o.type == "CAMERA" and o.name not in before]
            for cam in new:
                cam.data.ortho_scale = float(ortho)
                if depth:
                    cam.data.clip_end = float(depth)
                made.append(cam.name)
            return new

        try:
            if st.views_plans:
                for storey in sorted(f.by_type("IfcBuildingStorey"), key=lambda s: s.Elevation or 0.0):
                    add("PLAN_VIEW", str(storey.id()), (cx, cy, 0.0), max(size[0], size[1]) + 2 * m, None)
            if st.views_elevations:
                w_x, w_y = size[0] + 2 * m, size[1] + 2 * m
                hgt = size[2] + 2 * m
                add("ELEVATION_VIEW", "NORTH", (cx, hi[1] + m, cz), max(w_x, hgt), size[1] + 2 * m)
                add("ELEVATION_VIEW", "SOUTH", (cx, lo[1] - m, cz), max(w_x, hgt), size[1] + 2 * m)
                add("ELEVATION_VIEW", "EAST", (hi[0] + m, cy, cz), max(w_y, hgt), size[0] + 2 * m)
                add("ELEVATION_VIEW", "WEST", (lo[0] - m, cy, cz), max(w_y, hgt), size[0] + 2 * m)
            user = secui.specs(context.scene) if st.views_sections else []
            if user:
                import numpy as np
                corners = np.array([(x, y) for x in (lo[0], hi[0]) for y in (lo[1], hi[1])])
                for sp in user:
                    try:
                        trace, parts, _ = S.layout(sp, lo, hi)
                    except ValueError:
                        parts = []
                    if not parts:
                        failed.append(f"Sezione {sp.letter}: nessun tratto taglia")
                        continue
                    p = parts[0]
                    width = float(np.ptp(corners @ p.u[:2]))
                    depth = sp.depth or float(((corners - p.origin[:2]) @ p.normal[:2]).max()) + m
                    for cam in add("SECTION_VIEW", "NORTH", (p.origin[0], p.origin[1], cz),
                                   max(width, size[2]) + 2 * m, depth):
                        made.remove(cam.name)
                        _orient_section_camera(cam, p, cz)
                        _rename_drawing(f, cam, f"SEZIONE {sp.letter}-{sp.letter}")
                        made.append(cam.name)
                    if len(parts) > 1 or len(trace) > 2:
                        jogged.append(sp.letter)
            elif st.views_sections:
                # section plane = camera position; NORTH looks +Y (section along X), EAST looks +X
                add("SECTION_VIEW", "NORTH", (cx, cy, cz), max(size[0], size[2]) + 2 * m, size[1] / 2 + m)
                add("SECTION_VIEW", "EAST", (cx, cy, cz), max(size[1], size[2]) + 2 * m, size[0] / 2 + m)
        finally:
            cursor.location = saved
        if user:
            try:
                tool.Drawing.import_drawings()
            except Exception:  # noqa: BLE001
                pass
        if jogged:
            failed.append("sezioni spezzate " + ", ".join(jogged) + ": in Bonsai solo il primo tratto, "
                          "complete nell'Esporta DXF")
        if failed:
            self.report({"WARNING"}, f"Viste create: {len(made)}; non create: {'; '.join(failed)[:300]}")
        else:
            self.report({"INFO"}, f"Viste create: {len(made)}. Le trovi in Bonsai › Documentazione › Disegni")
        return {"FINISHED"}


class MATERSCAN_OT_export_dxf(bpy.types.Operator):
    bl_idname = "materscan.export_dxf"
    bl_label = "Esporta DXF"
    bl_description = ("Piante (una per piano, con tracce di sezione), sezioni (le tue, anche spezzate, o A/B "
                      "automatiche) e 4 prospetti, con le parti proiettate. "
                      "File singoli in Singoli/ e tutte le viste in Unito/. Usa il modello IFC attuale, "
                      "comprese le modifiche fatte in Bonsai")

    @classmethod
    def poll(cls, context):
        st = context.scene.materscan
        return _bonsai_file() is not None or bool(st.ifc_path)

    def execute(self, context):
        from .core import drawings, reader
        st = context.scene.materscan
        f = _ifc_file(st)
        if f is None:
            self.report({"ERROR"}, "Modello IFC non trovato")
            return {"CANCELLED"}
        pkg_path = bpy.path.abspath(st.package_path) if st.package_path else ""
        base_dir = os.path.dirname(pkg_path) if pkg_path else (bpy.path.abspath("//") or os.path.expanduser("~"))
        base = os.path.splitext(os.path.basename(pkg_path))[0] if pkg_path else "MaterScan"
        folder = os.path.join(base_dir, f"{base}_DXF")
        pts = None
        if st.dxf_cloud and pkg_path and os.path.exists(pkg_path):
            try:
                pkg = reader.open_package(pkg_path)
                pts = reader.xyz(reader.read_points(pkg, max_points=3_000_000))
            except Exception as e:  # noqa: BLE001
                self.report({"WARNING"}, f"Nuvola non letta: {e}")
        from . import sections_ui as secui
        user = secui.specs(context.scene) if st.views_sections else []
        res = drawings.export_dxf(f, folder, base, pts, cut_height=st.cut_height, with_cloud=st.dxf_cloud,
                                  unit=st.dxf_unit, sections=user or None)
        st.last_dxf_folder = folder
        msg = f"{len(res['singoli'])} DXF in Singoli/ + 1 in Unito/ ({st.dxf_unit}) · {folder}"
        if res.get("note"):
            self.report({"WARNING"}, msg + " · " + "; ".join(res["note"]))
        else:
            self.report({"INFO"}, msg)
        return {"FINISHED"}


SCALES = (20, 50, 100, 200, 500)


def _drawing_annotations(f):
    return [a for a in f.by_type("IfcAnnotation") if (a.ObjectType or "") == "DRAWING"]


def _model_box(f):
    bb = _walls_bbox(f)
    return bb if bb is not None else (None, None)


def _center_in_layout(layout_path: str, drawing_guid: str, band_ratio: float = 0.15, margin: float = 20.0) -> None:
    """Move the drawing (and its title) to the middle of the free area above the title block."""
    import xml.etree.ElementTree as ET
    ET.register_namespace("", "http://www.w3.org/2000/svg")
    ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    tree = ET.parse(layout_path)
    root = tree.getroot()

    def mm(v):
        return float(str(v).replace("mm", ""))
    W, H = mm(root.attrib.get("width", "594")), mm(root.attrib.get("height", "420"))
    free_h = H - H * band_ratio - 2 * margin
    for g in root.iter("{http://www.w3.org/2000/svg}g"):
        if g.attrib.get("data-type") != "drawing" or g.attrib.get("data-drawing") != drawing_guid:
            continue
        fg = title = None
        for im in g:
            if im.attrib.get("data-type") == "foreground":
                fg = im
            elif im.attrib.get("data-type") == "view-title":
                title = im
        if fg is None:
            continue
        w, h = float(fg.attrib["width"]), float(fg.attrib["height"])
        x = (W - w) / 2
        y = margin + max(0.0, (free_h - h - 15) / 2)
        fg.attrib["x"], fg.attrib["y"] = f"{x:.2f}", f"{y:.2f}"
        if title is not None:
            title.attrib["x"], title.attrib["y"] = f"{x:.2f}", f"{y + h + 5:.2f}"
    tree.write(layout_path)


SHEET_TITLES_IT = {"PLAN": "PIANTA", "NORTH ELEVATION": "PROSPETTO NORD", "SOUTH ELEVATION": "PROSPETTO SUD",
                   "EAST ELEVATION": "PROSPETTO EST", "WEST ELEVATION": "PROSPETTO OVEST",
                   "NORTH SECTION": "SEZIONE A-A", "EAST SECTION": "SEZIONE B-B"}


def _title_it(name: str) -> str:
    n = (name or "").upper()
    if n in SHEET_TITLES_IT:
        return SHEET_TITLES_IT[n]
    if n.endswith(" PLAN"):
        return "PIANTA " + n[:-5]
    return n


class MATERSCAN_OT_create_sheets(bpy.types.Operator):
    bl_idname = "materscan.create_sheets"
    bl_label = "Crea tavole"
    bl_description = ("Per ogni vista: inquadratura sul modello, scala standard che entra nel formato, "
                      "disegno generato, una tavola con cartiglio e disegno centrato, tavole composte in SVG "
                      "(PDF se in Bonsai è impostato il comando svg2pdf). Lavora un passo alla volta")
    bl_options = {"REGISTER"}

    _timer = None

    @classmethod
    def poll(cls, context):
        if _bonsai_file() is None:
            cls.poll_message_set("Serve un progetto IFC aperto in Bonsai")
            return False
        return True

    def invoke(self, context, event):
        import bonsai.tool as tool
        f = tool.Ifc.get()
        st = context.scene.materscan
        if not _drawing_annotations(f):
            try:
                bpy.ops.materscan.create_views()
            except Exception as e:  # noqa: BLE001
                self.report({"ERROR"}, f"Viste non create: {e}")
                return {"CANCELLED"}
        self.problems, self.made = [], 0
        self.steps = self._plan(context, f, st)
        if not self.steps:
            self.report({"ERROR"}, "Nessuna vista di disegno trovata")
            return {"CANCELLED"}
        self.total = len(self.steps)
        wm = context.window_manager
        wm.progress_begin(0, self.total)
        self._timer = wm.event_timer_add(0.05, window=context.window)
        wm.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type != "TIMER":
            return {"PASS_THROUGH"}
        if not self.steps:
            return self._finish(context)
        label, fn = self.steps.pop(0)
        context.workspace.status_text_set(f"MaterScan tavole: {label} ({self.total - len(self.steps)}/{self.total})")
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            self.problems.append(f"{label}: {e}")
        context.window_manager.progress_update(self.total - len(self.steps))
        return {"RUNNING_MODAL"}

    def _finish(self, context):
        wm = context.window_manager
        wm.event_timer_remove(self._timer)
        wm.progress_end()
        context.workspace.status_text_set(None)
        st = context.scene.materscan
        msg = f"Tavole: {self.made} ({st.sheet_size}). Bonsai › Documentazione › Tavole; file in sheets/ accanto all'IFC"
        if self.problems:
            print("MaterScan tavole:", *self.problems, sep="\n  ")
            self.report({"WARNING"}, msg + " · Problemi: " + "; ".join(self.problems)[:400])
        else:
            self.report({"INFO"}, msg)
        return {"FINISHED"}

    def _plan(self, context, f, st):
        import bonsai.tool as tool
        import ifcopenshell.api
        props = tool.Drawing.get_document_props()
        W, H = {"A4": (297, 210), "A3": (420, 297), "A2": (594, 420), "A1": (841, 594)}[st.sheet_size]
        uw, uh = W - 50, H - H * 0.15 - 55
        lo, hi = _model_box(f)
        if lo is None:
            return []
        size = hi - lo
        m = 2 * st.margin
        steps = []
        annots = _drawing_annotations(f)

        for a in annots:
            def frame(a=a):
                cam = tool.Ifc.get_object(a)
                if cam is None:
                    raise RuntimeError("camera non trovata")
                cp = tool.Drawing.get_camera_props(cam.data)
                if cp.target_view in ("PLAN_VIEW", "REFLECTED_PLAN_VIEW"):
                    w, h = size[0] + m, size[1] + m
                else:   # any horizontal direction (user sections can be rotated)
                    import numpy as np
                    right = cam.matrix_world.to_3x3().col[0]
                    cs = np.array([(x, y) for x in (lo[0], hi[0]) for y in (lo[1], hi[1])])
                    w, h = float(np.ptp(cs @ np.array([right[0], right[1]]))) + m, size[2] + m
                sc = next((k for k in SCALES if w * 1000 / k <= uw and h * 1000 / k <= uh), SCALES[-1])
                cp.width, cp.height = float(w), float(h)
                cp.diagram_scale = f"1:{sc}|1/{sc}"
            steps.append((f"inquadratura {a.Name}", frame))

            def generate(a=a):
                bpy.ops.bim.activate_drawing(drawing=a.id())
                bpy.ops.bim.create_drawing()
            steps.append((f"disegno {a.Name}", generate))

            def sheet(a=a):
                from bonsai.bim.module.drawing import sheeter
                titles = [t for t in self._titleblocks(props) if t.upper().startswith(st.sheet_size)]
                if titles:
                    props.titleblock = titles[0]
                before = {d.id() for d in f.by_type("IfcDocumentInformation")}
                bpy.ops.bim.add_sheet()
                new = [d for d in f.by_type("IfcDocumentInformation") if d.id() not in before and d.Scope == "SHEET"]
                if not new:
                    raise RuntimeError("tavola non creata")
                sh = new[0]
                ifcopenshell.api.document.edit_information(f, information=sh, attributes={"Name": _title_it(a.Name)})
                dref = tool.Drawing.get_drawing_document(a)
                ref = ifcopenshell.api.document.add_reference(f, information=sh)
                attrs = tool.Drawing.generate_reference_attributes(ref, Identification="1", Location=dref.Location,
                                                                   Description="DRAWING")
                ifcopenshell.api.document.edit_reference(f, reference=ref, attributes=attrs)
                sheeter.SheetBuilder().add_drawing(ref, a, sh)
                _center_in_layout(tool.Drawing.get_document_uri(sh, "LAYOUT"), a.GlobalId)
                self.made += 1
            steps.append((f"tavola {a.Name}", sheet))

        def build():
            tool.Drawing.import_sheets()
            for i, it in enumerate(props.sheets):
                if getattr(it, "is_sheet", False):
                    it.is_selected = True
                    props.active_sheet_index = i
            bpy.ops.bim.create_sheets(create_all=True)
        steps.append(("composizione tavole", build))
        return steps

    @staticmethod
    def _titleblocks(props):
        try:
            from bonsai.bim.module.drawing.data import SheetsData
            if not SheetsData.is_loaded:
                SheetsData.load()
            return [t[0] for t in SheetsData.data["titleblocks"]]
        except Exception:  # noqa: BLE001
            return []


class MATERSCAN_OT_export_revit(bpy.types.Operator):
    bl_idname = "materscan.export_revit"
    bl_label = "Esporta pacchetto per Revit"
    bl_description = ("Chiede dove salvare, poi crea lì la cartella <rilievo>_Revit con l'IFC per Revit (senza le viste "
                      "di Bonsai, IFC2x3 CV2.0 o IFC4, georeferenza leggibile da Revit), lo script Dynamo per i muri "
                      "modificabili, i DXF, la scheda del rilievo e un LEGGIMI con le istruzioni; più lo zip da "
                      "condividere. Il modello di lavoro non viene modificato")

    directory: StringProperty(subtype="DIR_PATH", options={"SKIP_SAVE"})
    filter_folder: BoolProperty(default=True, options={"HIDDEN", "SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        st = context.scene.materscan
        return _bonsai_file() is not None or bool(st.ifc_path)

    @staticmethod
    def _default_dir(st) -> str:
        for p in (st.last_revit_dir, os.path.dirname(bpy.path.abspath(st.package_path)) if st.package_path else "",
                  os.path.dirname(bpy.path.abspath(st.ifc_path)) if st.ifc_path else ""):
            if p and os.path.isdir(p):
                return p
        return os.path.expanduser("~")

    def invoke(self, context, event):
        # folder chooser: the package folder <rilievo>_Revit and the zip are written inside the chosen folder
        self.directory = os.path.join(self._default_dir(context.scene.materscan), "")
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        from .core import revit_package
        from . import sections_ui as secui
        st = context.scene.materscan
        f = _ifc_file(st)
        if f is None:
            self.report({"ERROR"}, "Modello IFC non trovato")
            return {"CANCELLED"}
        pkg_path = bpy.path.abspath(st.package_path) if st.package_path else ""
        base_dir = bpy.path.abspath(self.directory) if self.directory else self._default_dir(st)
        if not os.path.isdir(base_dir):
            self.report({"ERROR"}, f"Cartella non trovata: {base_dir}")
            return {"CANCELLED"}
        st.last_revit_dir = base_dir
        base = os.path.splitext(os.path.basename(pkg_path or st.ifc_path))[0] or "MaterScan"
        wm = context.window_manager
        wm.progress_begin(0, 100)

        def progress(label, frac):
            wm.progress_update(int(frac * 100))
            context.workspace.status_text_set(f"MaterScan pacchetto Revit: {label}")

        try:
            res = revit_package.build_package(
                f, base_dir, base, schema=st.revit_schema, pkg_path=pkg_path or None,
                include_spaces=st.revit_spaces, include_furniture=st.revit_furniture,
                with_dxf=st.revit_dxf,
                dxf_options={"cut_height": st.cut_height, "with_cloud_slice": st.dxf_cloud,
                             "sections": (secui.specs(context.scene) if st.views_sections else None) or None},
                with_cloud=False, make_zip=st.revit_zip, with_dynamo=st.revit_dynamo, progress=progress)
        except ImportError:
            self.report({"ERROR"}, "ifcpatch non trovato (arriva con Bonsai): usa il formato IFC4")
            return {"CANCELLED"}
        except Exception as e:  # noqa: BLE001
            self.report({"ERROR"}, f"Export non riuscito: {e}")
            return {"CANCELLED"}
        finally:
            wm.progress_end()
            context.workspace.status_text_set(None)
        st.last_revit_path = res["ifc"]
        st.last_revit_zip = res["zip"] or ""
        msg = f"Cartella {os.path.basename(res['folder'])} pronta ({st.revit_schema})"
        if res["zip"]:
            msg += f" + {os.path.basename(res['zip'])}"
        if res["notes"]:
            msg += ". " + "; ".join(res["notes"])
        self.report({"INFO"}, msg)
        return {"FINISHED"}


class MATERSCAN_OT_open_folder(bpy.types.Operator):
    bl_idname = "materscan.open_folder"
    bl_label = "Apri cartella"
    which: StringProperty(default="dxf")

    def execute(self, context):
        st = context.scene.materscan
        p = st.last_dxf_folder if self.which == "dxf" else os.path.dirname(st.last_revit_path)
        if p:
            bpy.ops.wm.path_open(filepath=p)
        return {"FINISHED"}


class MATERSCAN_OT_show_report(bpy.types.Operator):
    bl_idname = "materscan.show_report"
    bl_label = "Muri da controllare"
    bl_description = "Seleziona nella vista i muri che non sono stati riallineati sulla nuvola"

    def execute(self, context):
        try:
            import bonsai.tool as tool
            import ifcopenshell.util.element as ue
        except Exception:  # noqa: BLE001
            return {"CANCELLED"}
        f = tool.Ifc.get()
        n = 0
        for o in context.view_layer.objects:
            o.select_set(False)
        for w in f.by_type("IfcWall"):
            ps = ue.get_pset(w, "MaterScan") or {}
            if ps.get("status") not in (None, "riallineato"):
                obj = tool.Ifc.get_object(w)
                if obj:
                    obj.select_set(True)
                    n += 1
        self.report({"INFO"}, f"{n} muri da controllare selezionati (dettagli nel pset MaterScan)")
        return {"FINISHED"}


# ---------------------------------------------------------------- panel

def _draw_sections(lay, context):
    from . import sections_ui as secui
    box = lay.box()
    box.label(text="Sezioni verticali", icon="MOD_LINEART")
    rs = secui.roots(context.scene)
    act = secui.root_of(context.active_object)
    if not rs:
        col = box.column(align=True)
        col.label(text="Già fatte in automatico:", icon="INFO")
        col.label(text="A-A e B-B, a croce al centro")
        col.label(text="Aggiungi le tue per sceglierle tu")
    else:
        box.label(text="Al posto di A-A e B-B automatiche", icon="INFO")
    for r in rs:
        k = len(secui.jogs(r))
        letter = r.get("ms_letter", "?")
        row = box.row(align=True)
        op = row.operator("materscan.section_select", depress=(r == act), icon="EMPTY_SINGLE_ARROW",
                          text=f"{letter}-{letter}  " + (f"spezzata ({k + 1} punti)" if k else "dritta"))
        op.name = r.name
        row.operator("materscan.section_flip", text="", icon="ARROW_LEFTRIGHT").name = r.name
        row.operator("materscan.section_remove", text="", icon="X").name = r.name
        if r == act:
            col = box.column(align=True)
            row = col.row(align=True)
            row.operator("materscan.section_add_step", text="Scalino", icon="IPO_CONSTANT").name = r.name
            row.operator("materscan.section_add_point", text="Punto", icon="LAYER_ACTIVE").name = r.name
            sub = row.row(align=True)
            sub.enabled = k > 0
            sub.operator("materscan.section_pop_point", text="", icon="REMOVE").name = r.name
            col.prop(r, '["ms_depth"]', text="Profondità (0 = tutto)")
    box.operator("materscan.section_add", icon="ADD")
    if rs:
        box.label(text="G sposta · R Z ruota · freccia = verso", icon="INFO")


class MATERSCAN_PT_panel(bpy.types.Panel):
    bl_label = "MaterScan"
    bl_idname = "MATERSCAN_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "MaterScan"

    def draw(self, context):
        st = context.scene.materscan
        lay = self.layout
        col = lay.column(align=True)
        col.operator("materscan.import_package", icon="IMPORT", text="Importa rilievo…")
        if st.package_path:
            box = lay.box()
            box.label(text=os.path.basename(st.package_path), icon="FILE_3D")
            box.label(text=f"{st.walls} muri · {st.openings} aperture")
            if st.flagged:
                box.operator("materscan.show_report", icon="ERROR", text=f"{st.flagged} muri da controllare")

        box = lay.box()
        box.label(text="Viste di disegno (Bonsai)", icon="CAMERA_DATA")
        row = box.row(align=True)
        row.prop(st, "views_plans", toggle=True)
        row.prop(st, "views_elevations", toggle=True)
        row.prop(st, "views_sections", toggle=True)
        box.prop(st, "margin")
        box.operator("materscan.create_views", icon="OUTLINER_OB_CAMERA")
        row = box.row(align=True)
        row.prop(st, "sheet_size", text="")
        row.operator("materscan.create_sheets", icon="DOCUMENTS")

        _draw_sections(lay, context)

        box = lay.box()
        box.label(text="DXF per AutoCAD", icon="EXPORT")
        box.prop(st, "dxf_unit")
        box.prop(st, "cut_height")
        box.prop(st, "dxf_cloud")
        box.operator("materscan.export_dxf", icon="FILE")
        if st.last_dxf_folder:
            box.operator("materscan.open_folder", icon="FILEBROWSER", text="Apri cartella DXF").which = "dxf"

        box = lay.box()
        box.label(text="IFC per Revit", icon="LINKED")
        box.prop(st, "revit_schema")
        row = box.row(align=True)
        row.prop(st, "revit_spaces", toggle=True)
        row.prop(st, "revit_furniture", toggle=True)
        row = box.row(align=True)
        row.prop(st, "revit_dynamo", toggle=True)
        row.prop(st, "revit_dxf", toggle=True)
        row.prop(st, "revit_zip", toggle=True)
        box.operator("materscan.export_revit", icon="EXPORT", text="Esporta pacchetto per Revit…")
        if st.last_revit_path:
            box.operator("materscan.open_folder", icon="FILEBROWSER", text="Apri cartella Revit").which = "revit"
            box.label(text="Muri modificabili: Dynamo Player (vedi LEGGIMI)", icon="INFO")


classes = (MaterScanSceneProps, MATERSCAN_OT_create_views, MATERSCAN_OT_export_dxf, MATERSCAN_OT_export_revit,
           MATERSCAN_OT_create_sheets,
           MATERSCAN_OT_open_folder, MATERSCAN_OT_show_report, MATERSCAN_PT_panel)


def register():
    from . import sections_ui
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Scene.materscan = PointerProperty(type=MaterScanSceneProps)
    sections_ui.register()


def unregister():
    from . import sections_ui
    sections_ui.unregister()
    del bpy.types.Scene.materscan
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
