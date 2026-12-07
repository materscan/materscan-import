"""Importa MaterScan: .materscan package (RoomPlan + LiDAR cloud) -> IFC model in Bonsai."""

bl_info = {
    "name": "Importa MaterScan",
    "author": "MaterScan (materscan.com)",
    "version": (0, 6, 5),
    "blender": (4, 2, 0),
    "location": "File > Importa > MaterScan (.materscan); Vista 3D > barra laterale (N) > MaterScan",
    "description": "Crea un modello IFC (muri, solai, porte, finestre, locali) da un rilievo MaterScan, con Bonsai",
    "category": "Import-Export",
}

import json
import os

import bpy
from bpy.props import BoolProperty, FloatProperty, IntProperty, StringProperty
from bpy_extras.io_utils import ImportHelper


class MATERSCAN_OT_import(bpy.types.Operator, ImportHelper):
    bl_idname = "materscan.import_package"
    bl_label = "Importa MaterScan"
    bl_description = "Importa un pacchetto .materscan come modello IFC e nuvola di riferimento"
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".materscan"
    filter_glob: StringProperty(default="*.materscan", options={"HIDDEN"})

    refine: BoolProperty(name="Riallinea sulla nuvola", default=True,
                         description="Sposta muri, pavimenti e soffitti sui piani della nuvola (correzioni piccole)")
    thickness: FloatProperty(name="Spessore muri di default", default=0.30, min=0.05, max=1.5,
                             unit="LENGTH", description="Usato dove lo spessore non si misura (muri esterni)")
    slab: FloatProperty(name="Spessore solai", default=0.20, min=0.02, max=1.0, unit="LENGTH")
    objects: BoolProperty(name="Arredi come ingombri", default=True)
    ceilings: BoolProperty(name="Solaio superiore dalla nuvola", default=True)
    cloud: BoolProperty(name="Importa la nuvola", default=True)
    cloud_points: IntProperty(name="Punti nuvola (max)", default=1_000_000, min=10_000, max=20_000_000)
    refine_points: IntProperty(name="Punti per il riallineamento", default=2_000_000, min=100_000, max=20_000_000)

    def draw(self, context):
        col = self.layout.column()
        col.prop(self, "refine")
        col.prop(self, "thickness")
        col.prop(self, "slab")
        col.prop(self, "ceilings")
        col.prop(self, "objects")
        col.separator()
        col.prop(self, "cloud")
        sub = col.column()
        sub.enabled = self.cloud
        sub.prop(self, "cloud_points")
        col.prop(self, "refine_points")

    def execute(self, context):
        try:
            import ifcopenshell  # noqa: F401  (comes with Bonsai)
        except ImportError:
            self.report({"ERROR"}, "IfcOpenShell non trovato: installa e attiva Bonsai, poi riprova.")
            return {"CANCELLED"}
        from .core import reader, model as mdl, ifc_builder, cli

        try:
            pkg = reader.open_package(self.filepath)
        except Exception as e:  # noqa: BLE001
            self.report({"ERROR"}, f"Pacchetto non leggibile: {e}")
            return {"CANCELLED"}

        pts = None
        if self.refine or self.cloud:
            pts = reader.read_points(pkg, max_points=max(self.refine_points, self.cloud_points))

        ifc_path = None
        if pkg.rooms is not None:
            m = mdl.from_rooms_json(pkg.rooms, default_thickness=self.thickness)
            if self.refine and pts is not None:
                mdl.refine_with_cloud(m, reader.xyz(_subsample(pts, self.refine_points)))
            mdl.finalize(m)
            f = ifc_builder.build_ifc(m, name=pkg.name, manifest=pkg.manifest,
                                      slab_thickness=self.slab, include_ceilings=self.ceilings,
                                      include_objects=self.objects)
            ifc_path = os.path.splitext(self.filepath)[0] + ".ifc"
            f.write(ifc_path)
            rep = cli.report(pkg, m)
        else:
            rep = {"note": pkg.notes}

        if ifc_path:
            try:
                try:
                    bpy.ops.bim.load_project(filepath=ifc_path, should_start_fresh_session=False)
                except TypeError:
                    bpy.ops.bim.load_project(filepath=ifc_path)
            except Exception as e:  # noqa: BLE001
                self.report({"WARNING"}, f"IFC salvato in {ifc_path}, ma Bonsai non l'ha aperto: {e}")

        if self.cloud and pts is not None and len(pts):
            _make_cloud(context, pkg.name, _subsample(pts, self.cloud_points))

        st = context.scene.materscan
        st.package_path = self.filepath
        st.ifc_path = ifc_path or ""
        st.walls = rep.get("muri", 0)
        st.openings = rep.get("aperture", 0)
        st.flagged = len([w for w in rep.get("dettaglio_muri", []) if w.get("status") not in ("riallineato", None)])

        txt = bpy.data.texts.get("MaterScan_resoconto") or bpy.data.texts.new("MaterScan_resoconto")
        txt.clear()
        txt.write(json.dumps(rep, indent=2, ensure_ascii=False))
        flagged = [w for w in rep.get("dettaglio_muri", []) if w.get("status") not in ("riallineato", None)]
        msg = f"MaterScan: {rep.get('muri', 0)} muri, {rep.get('aperture', 0)} aperture"
        if flagged:
            msg += f", {len(flagged)} muri da controllare (vedi testo MaterScan_resoconto)"
        self.report({"INFO"}, msg)
        return {"FINISHED"}


def _subsample(pts, n):
    import numpy as np
    if len(pts) <= n:
        return pts
    return pts[:: int(np.ceil(len(pts) / n))]


def _make_cloud(context, name, pts):
    import numpy as np
    me = bpy.data.meshes.new(f"{name} nuvola")
    co = np.stack([pts["x"], pts["y"], pts["z"]], axis=1).astype(np.float32)
    me.vertices.add(len(co))
    me.vertices.foreach_set("co", co.ravel())
    col = me.color_attributes.new("Col", "BYTE_COLOR", "POINT")
    rgba = np.ones((len(co), 4), dtype=np.float32)
    rgba[:, 0], rgba[:, 1], rgba[:, 2] = pts["r"] / 255.0, pts["g"] / 255.0, pts["b"] / 255.0
    col.data.foreach_set("color", rgba.ravel())
    me.update()
    ob = bpy.data.objects.new(f"{name} nuvola", me)
    coll = bpy.data.collections.get("MaterScan nuvola") or bpy.data.collections.new("MaterScan nuvola")
    if coll.name not in context.scene.collection.children:
        context.scene.collection.children.link(coll)
    coll.objects.link(ob)
    # show vertices as points in the viewport (Geometry Nodes: Mesh to Points)
    ng = bpy.data.node_groups.new("MaterScan punti", "GeometryNodeTree")
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    gi = ng.nodes.new("NodeGroupInput")
    go = ng.nodes.new("NodeGroupOutput")
    mp = ng.nodes.new("GeometryNodeMeshToPoints")
    mp.inputs["Radius"].default_value = 0.004
    ng.links.new(gi.outputs[0], mp.inputs["Mesh"])
    ng.links.new(mp.outputs["Points"], go.inputs[0])
    mod = ob.modifiers.new("Punti", "NODES")
    mod.node_group = ng
    ob.hide_select = True  # reference only: avoid moving it by mistake
    for area in context.screen.areas if context.screen else []:
        if area.type == "VIEW_3D":
            for sp in area.spaces:
                if sp.type == "VIEW_3D":
                    sp.shading.color_type = "VERTEX"  # shown as "Attribute" in the UI


from . import panel  # noqa: E402


def menu_func_import(self, context):
    self.layout.operator(MATERSCAN_OT_import.bl_idname, text="MaterScan (.materscan)")


def register():
    panel.register()
    bpy.utils.register_class(MATERSCAN_OT_import)
    bpy.types.TOPBAR_MT_file_import.append(menu_func_import)


def unregister():
    bpy.types.TOPBAR_MT_file_import.remove(menu_func_import)
    bpy.utils.unregister_class(MATERSCAN_OT_import)
    panel.unregister()
