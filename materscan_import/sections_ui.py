"""User sections as empties (3D view › N › MaterScan › Sezioni verticali).

- Section origin: an empty "Sezione X" drawn as a single arrow. Its arrow (local +Z, kept horizontal)
  is the viewing direction; move it with G, turn it with R Z.
- Jogged section: child empties "Sezione X.1", "X.2"… are the corners of the trace, in order.
  They are parented to the origin, so turning the origin turns the whole trace.
- The trace (stretched to the model, as in the DXF) is drawn in the viewport with the letters.
Geometry lives in core/sections.py (no Blender), shared with the DXF export.
"""
from __future__ import annotations

import math
import time

import bpy
import numpy as np
from bpy.props import StringProperty
from mathutils import Matrix, Vector

from .core import sections as S

COLL = "MaterScan sezioni"
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


# ---------------------------------------------------------------- data from the scene

def roots(scene) -> list:
    return sorted((o for o in scene.objects if o.get("ms_section")), key=lambda o: str(o.get("ms_letter", "")))


def root_of(obj):
    if obj is None:
        return None
    if obj.get("ms_section"):
        return obj
    if obj.get("ms_jog") and obj.parent is not None and obj.parent.get("ms_section"):
        return obj.parent
    return None


def jogs(root) -> list:
    return sorted((c for c in root.children if c.get("ms_jog")), key=lambda c: int(c.get("ms_index", 0)))


def view_dir(root) -> tuple:
    z = root.matrix_world.to_3x3().col[2]
    return (float(z.x), float(z.y))


def spec(root) -> S.SectionSpec:
    pts = [tuple(root.matrix_world.translation.xy)] + [tuple(c.matrix_world.translation.xy) for c in jogs(root)]
    return S.SectionSpec(str(root.get("ms_letter", "?")), pts, view_dir(root), float(root.get("ms_depth", 0.0)))


def specs(scene) -> list:
    out = []
    for r in roots(scene):
        d = view_dir(r)
        if math.hypot(*d) > 1e-6:
            out.append(spec(r))
    return out


_box_cache = {"t": 0.0, "box": None}


def model_box(context=None, force=False):
    """(lo, hi) of the walls in the scene (Bonsai objects IfcWall…), else of the point cloud; cached 1 s."""
    now = time.monotonic()
    if not force and now - _box_cache["t"] < 1.0:
        return _box_cache["box"]
    scene = (context or bpy.context).scene
    cs = []
    for o in scene.objects:
        if o.type == "MESH" and o.name.startswith("IfcWall"):
            mw = o.matrix_world
            cs += [mw @ Vector(c) for c in o.bound_box]
    if not cs:
        for o in scene.objects:
            if o.type == "MESH" and o.name.endswith("nuvola"):
                mw = o.matrix_world
                cs += [mw @ Vector(c) for c in o.bound_box]
    box = None
    if cs:
        a = np.array([tuple(c) for c in cs])
        box = (a.min(axis=0), a.max(axis=0))
    _box_cache.update(t=now, box=box)
    return box


def box_or_around(root, context=None):
    b = model_box(context)
    if b is not None:
        return b
    p = np.array(root.matrix_world.translation)
    return p - 3.0, p + 3.0


# ---------------------------------------------------------------- objects

def _collection(context):
    coll = bpy.data.collections.get(COLL)
    if coll is None:
        coll = bpy.data.collections.new(COLL)
    if coll.name not in context.scene.collection.children:
        context.scene.collection.children.link(coll)
    return coll


def _select_only(context, obj):
    for o in context.view_layer.objects:
        o.select_set(False)
    obj.hide_set(False)
    obj.select_set(True)
    context.view_layer.objects.active = obj


def _add_jog(context, root, location) -> bpy.types.Object:
    n = len(jogs(root)) + 1
    ob = bpy.data.objects.new(f"Sezione {root['ms_letter']}.{n}", None)
    ob.empty_display_type = "SPHERE"
    ob.empty_display_size = 0.12
    ob.show_in_front = True
    ob.show_name = True
    ob.hide_render = True
    ob.lock_rotation = (True, True, True)
    ob["ms_jog"] = 1
    ob["ms_index"] = n
    for c in root.users_collection:
        c.objects.link(ob)
    ob.parent = root
    ob.matrix_parent_inverse = root.matrix_world.inverted()
    ob.location = location
    return ob


def _last_direction(root, context):
    """Direction in which the trace continues from its last point (2D), and the room left to the model edge."""
    sp = spec(root)
    d = np.array(sp.direction) / max(math.hypot(*sp.direction), 1e-9)
    u = np.array([d[1], -d[0]])
    pts = [np.array(p) for p in sp.points]
    e = u
    if len(pts) > 1:
        seg = pts[-1] - pts[-2]
        if not S.is_jog(pts[-2], pts[-1], d):
            e = seg / np.linalg.norm(seg)
        elif float((pts[-1] - pts[0]) @ u) < 0:
            e = -u
    lo, hi = box_or_around(root, context)
    tt = S.line_box(pts[-1], e, lo[:2], hi[:2])
    room = tt[1] if tt is not None and tt[1] > 0 else 4.0
    return pts[-1], e, d, room


# ---------------------------------------------------------------- operators

class _Named:
    """Mixin: `name` (declared in every operator, Blender does not read annotations from mixins)."""

    def root(self, context):
        ob = bpy.data.objects.get(self.name) if self.name else root_of(context.active_object)
        return root_of(ob)


class MATERSCAN_OT_section_add(bpy.types.Operator):
    bl_idname = "materscan.section_add"
    bl_label = "Aggiungi sezione"
    bl_description = ("Aggiunge una sezione verticale dritta: un empty con la freccia nel verso di vista, "
                      "al cursore 3D (o al centro del modello se il cursore è nell'origine). "
                      "Spostala con G, ruotala con R Z")
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        used = {str(r.get("ms_letter")) for r in roots(context.scene)}
        letter = next((c for c in LETTERS if c not in used), None)
        if letter is None:
            self.report({"ERROR"}, "Lettere finite (A–Z)")
            return {"CANCELLED"}
        box = model_box(context, force=True)
        loc = context.scene.cursor.location.copy()
        if box is not None:
            lo, hi = box
            if loc.length < 1e-6:
                loc = Vector(((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, 0.0))
            loc.z = float(lo[2] + hi[2]) / 2
        ob = bpy.data.objects.new(f"Sezione {letter}", None)
        ob.empty_display_type = "SINGLE_ARROW"
        ob.empty_display_size = 1.0
        ob.show_in_front = True
        ob.show_name = True
        ob.hide_render = True
        ob.rotation_euler = (-math.pi / 2, 0.0, 0.0)   # arrow (local +Z) horizontal, looking +Y
        ob.lock_rotation = (True, True, False)          # only R Z: the plane stays vertical
        ob.location = loc
        ob["ms_section"] = 1
        ob["ms_letter"] = letter
        ob["ms_depth"] = 0.0
        ui = ob.id_properties_ui("ms_depth")
        ui.update(min=0.0, soft_max=50.0, subtype="DISTANCE",
                  description="Quanto guarda oltre il piano di taglio; 0 = fino in fondo al modello")
        _collection(context).objects.link(ob)
        _select_only(context, ob)
        self.report({"INFO"}, f"Sezione {letter}: G per spostarla, R Z per ruotarla, la freccia è il verso di vista")
        return {"FINISHED"}


class MATERSCAN_OT_section_select(_Named, bpy.types.Operator):
    bl_idname = "materscan.section_select"
    bl_label = "Seleziona sezione"
    bl_description = "Seleziona l'empty della sezione"
    bl_options = {"REGISTER", "UNDO"}
    name: StringProperty(options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        r = self.root(context)
        if r is None:
            return {"CANCELLED"}
        _select_only(context, r)
        return {"FINISHED"}


class MATERSCAN_OT_section_flip(_Named, bpy.types.Operator):
    bl_idname = "materscan.section_flip"
    bl_label = "Inverti verso"
    bl_description = "Gira la freccia di 180°: la sezione guarda dall'altra parte, la traccia resta dov'è"
    bl_options = {"REGISTER", "UNDO"}
    name: StringProperty(options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        r = self.root(context)
        if r is None:
            return {"CANCELLED"}
        kids = [(c, c.matrix_world.copy()) for c in jogs(r)]
        r.rotation_euler.z += math.pi
        context.view_layer.update()
        for c, mw in kids:
            c.matrix_world = mw
        return {"FINISHED"}


class MATERSCAN_OT_section_remove(_Named, bpy.types.Operator):
    bl_idname = "materscan.section_remove"
    bl_label = "Elimina sezione"
    bl_description = "Elimina la sezione e i suoi punti"
    bl_options = {"REGISTER", "UNDO"}
    name: StringProperty(options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        r = self.root(context)
        if r is None:
            return {"CANCELLED"}
        for c in jogs(r):
            bpy.data.objects.remove(c, do_unlink=True)
        bpy.data.objects.remove(r, do_unlink=True)
        return {"FINISHED"}


class MATERSCAN_OT_section_add_step(_Named, bpy.types.Operator):
    bl_idname = "materscan.section_add_step"
    bl_label = "Aggiungi scalino"
    bl_description = ("Spezza la traccia con uno scalino: due punti, uno a metà del tratto rimasto e uno "
                      "1 m più avanti nel verso di vista. Poi sposta i punti con G")
    bl_options = {"REGISTER", "UNDO"}
    name: StringProperty(options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        r = self.root(context)
        if r is None:
            return {"CANCELLED"}
        p, e, d, room = _last_direction(r, context)
        z = r.matrix_world.translation.z
        a = p + e * max(0.5, room / 2)
        b = a + d * 1.0
        _add_jog(context, r, Vector((a[0], a[1], z)))
        ob = _add_jog(context, r, Vector((b[0], b[1], z)))
        _select_only(context, ob)
        return {"FINISHED"}


class MATERSCAN_OT_section_add_point(_Named, bpy.types.Operator):
    bl_idname = "materscan.section_add_point"
    bl_label = "Aggiungi punto"
    bl_description = "Aggiunge un vertice in fondo alla traccia, per spezzarla dove vuoi (spostalo con G)"
    bl_options = {"REGISTER", "UNDO"}
    name: StringProperty(options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        r = self.root(context)
        if r is None:
            return {"CANCELLED"}
        p, e, d, room = _last_direction(r, context)
        a = p + e * max(0.5, room / 2)
        ob = _add_jog(context, r, Vector((a[0], a[1], r.matrix_world.translation.z)))
        _select_only(context, ob)
        return {"FINISHED"}


class MATERSCAN_OT_section_pop_point(_Named, bpy.types.Operator):
    bl_idname = "materscan.section_pop_point"
    bl_label = "Togli ultimo punto"
    bl_description = "Toglie l'ultimo vertice della traccia"
    bl_options = {"REGISTER", "UNDO"}
    name: StringProperty(options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        r = self.root(context)
        if r is None or not jogs(r):
            return {"CANCELLED"}
        bpy.data.objects.remove(jogs(r)[-1], do_unlink=True)
        _select_only(context, r)
        return {"FINISHED"}


# ---------------------------------------------------------------- viewport overlay

_handles = []
COLOR = (0.85, 0.2, 0.85, 1.0)
COLOR_ACTIVE = (1.0, 0.55, 0.1, 1.0)


def _segments(root, context):
    """Trace and arrows of one section, 3D line pairs at the height of its origin."""
    sp = spec(root)
    lo, hi = box_or_around(root, context)
    trace, parts, d = S.layout(sp, lo, hi)
    z = root.matrix_world.translation.z
    co = []
    for p, q in zip(trace[:-1], trace[1:]):
        co += [(p[0], p[1], z), (q[0], q[1], z)]
    ends = []
    if parts and len(trace) >= 2:
        for p, prev, part in ((trace[0], trace[1], parts[0]), (trace[-1], trace[-2], parts[-1])):
            n = part.normal[:2]
            al = np.array([-n[1], n[0]])
            tip = p + n * 0.5
            co += [(p[0], p[1], z), (tip[0], tip[1], z)]
            for s in (1, -1):
                b = tip - n * 0.15 + al * 0.08 * s
                co += [(tip[0], tip[1], z), (b[0], b[1], z)]
            out = p - prev
            out = out / max(float(np.hypot(*out)), 1e-9)
            lab = p + out * 0.35
            ends.append((lab[0], lab[1], z))
    return co, ends, sp.letter


def _draw_lines():
    try:
        import gpu
        from gpu_extras.batch import batch_for_shader
        context = bpy.context
        rs = roots(context.scene)
        if not rs:
            return
        act = root_of(context.active_object)
        sh = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
        reg = context.region
        gpu.state.blend_set("ALPHA")
        for r in rs:
            if not r.visible_get():
                continue
            co, _, _ = _segments(r, context)
            if not co:
                continue
            batch = batch_for_shader(sh, "LINES", {"pos": co})
            sh.bind()
            sh.uniform_float("viewportSize", (reg.width, reg.height))
            sh.uniform_float("lineWidth", 3.0 if r == act else 2.0)
            sh.uniform_float("color", COLOR_ACTIVE if r == act else COLOR)
            batch.draw(sh)
        gpu.state.blend_set("NONE")
    except Exception:  # noqa: BLE001  (never break the viewport)
        pass


def _draw_letters():
    try:
        import blf
        from bpy_extras.view3d_utils import location_3d_to_region_2d
        context = bpy.context
        reg, rv3d = context.region, context.region_data
        act = root_of(context.active_object)
        for r in roots(context.scene):
            if not r.visible_get():
                continue
            _, ends, letter = _segments(r, context)
            c = COLOR_ACTIVE if r == act else COLOR
            for p in ends:
                xy = location_3d_to_region_2d(reg, rv3d, p)
                if xy is None:
                    continue
                blf.size(0, 20)
                blf.color(0, *c)
                w, h = blf.dimensions(0, letter)
                blf.position(0, xy.x - w / 2, xy.y - h / 2, 0)
                blf.draw(0, letter)
    except Exception:  # noqa: BLE001
        pass


classes = (MATERSCAN_OT_section_add, MATERSCAN_OT_section_select, MATERSCAN_OT_section_flip,
           MATERSCAN_OT_section_remove, MATERSCAN_OT_section_add_step, MATERSCAN_OT_section_add_point,
           MATERSCAN_OT_section_pop_point)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    _handles.append(bpy.types.SpaceView3D.draw_handler_add(_draw_lines, (), "WINDOW", "POST_VIEW"))
    _handles.append(bpy.types.SpaceView3D.draw_handler_add(_draw_letters, (), "WINDOW", "POST_PIXEL"))


def unregister():
    for h in _handles:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(h, "WINDOW")
        except Exception:  # noqa: BLE001
            pass
    _handles.clear()
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
