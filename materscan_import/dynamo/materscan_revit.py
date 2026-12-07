# MaterScan -> native Revit elements (walls, doors, windows, openings, floors, rooms, levels).
# Dynamo Python node. Written to run unchanged on IronPython 2.7, CPython3 and PythonNet3
# (Revit 2022-2027): ASCII only, no f-strings, Revit API calls stable since Revit 2014,
# units converted by hand (Revit works in feet internally in every version).
# IN[0]: path of the <survey>_modello_revit.json (empty: a file dialog opens).
# OUT: report, one line per message.
import clr
import io
import json
import math

clr.AddReference("RevitAPI")
clr.AddReference("RevitServices")
from Autodesk.Revit.DB import (BuiltInCategory, BuiltInParameter, CompoundStructure, CurveArray, CurveLoop,
                               Element, ElementId, FamilySymbol, FilteredElementCollector, Floor, FloorType,
                               Level, Line, MaterialFunctionAssignment, StorageType, UV, ViewFamily,
                               ViewFamilyType, ViewPlan, Wall, WallKind, WallType, XYZ)
from Autodesk.Revit.DB.Structure import StructuralType
from RevitServices.Persistence import DocumentManager
from RevitServices.Transactions import TransactionManager
from System.Collections.Generic import List

FT = 0.3048
TAG = "MaterScan:"
doc = DocumentManager.Instance.CurrentDBDocument
report = []


def say(msg):
    report.append(msg)


def ft(m):
    return float(m) / FT


def pt(p, z=0.0):
    return XYZ(ft(p[0]), ft(p[1]), ft(z))


def impl(x):
    # PythonNet3 returns interface wrappers for some calls
    return getattr(x, "__implementation__", x)


def collect(cls, category=None):
    c = FilteredElementCollector(doc).OfClass(cls)
    if category is not None:
        c = c.OfCategory(category)
    return [impl(e) for e in c]


def name_of(e):
    try:
        return e.Name
    except Exception:
        try:
            return Element.Name.GetValue(e)
        except Exception:
            p = e.get_Parameter(BuiltInParameter.SYMBOL_NAME_PARAM)
            return p.AsString() if p is not None else ""


def bip(name):
    return getattr(BuiltInParameter, name, None)


def set_double(el, bips, names, value):
    for b in bips:
        b = bip(b)
        if b is None:
            continue
        try:
            p = el.get_Parameter(b)
        except Exception:
            p = None
        if p is not None and not p.IsReadOnly and p.StorageType == StorageType.Double:
            p.Set(value)
            return True
    for n in names:
        p = el.LookupParameter(n)
        if p is not None and not p.IsReadOnly and p.StorageType == StorageType.Double:
            p.Set(value)
            return True
    return False


def tag(el, gid):
    try:
        p = el.get_Parameter(BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
        if p is not None and not p.IsReadOnly:
            p.Set(TAG + gid)
    except Exception:
        pass


def already_done():
    done = set()
    for cat in ("OST_Walls", "OST_Doors", "OST_Windows", "OST_Floors", "OST_Rooms", "OST_SWallRectOpening"):
        c = getattr(BuiltInCategory, cat, None)
        if c is None:
            continue
        for e in FilteredElementCollector(doc).OfCategory(c).WhereElementIsNotElementType():
            e = impl(e)
            try:
                p = e.get_Parameter(BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
                v = p.AsString() if p is not None else None
            except Exception:
                v = None
            if v and v.startswith(TAG):
                done.add(v[len(TAG):])
    return done


def pick_file():
    clr.AddReference("System.Windows.Forms")
    from System.Windows.Forms import DialogResult, OpenFileDialog
    dlg = OpenFileDialog()
    dlg.Title = "MaterScan: scegli il file _modello_revit.json"
    dlg.Filter = "Modello MaterScan per Revit (*.json)|*.json"
    if dlg.ShowDialog() == DialogResult.OK:
        return dlg.FileName
    return None


# ---------------------------------------------------------------- types

def wall_type(th, cache={}):
    key = int(round(th * 100))
    if key in cache:
        return cache[key]
    name = "MaterScan %d cm" % key
    types = collect(WallType)
    for t in types:
        if name_of(t) == name:
            cache[key] = t
            return t
    base = None
    for t in types:
        if t.Kind == WallKind.Basic:
            base = t
            break
    if base is None:
        raise Exception("nessun tipo di muro di base nel progetto")
    new = impl(base.Duplicate(name))
    mat = ElementId.InvalidElementId
    try:
        for layer in base.GetCompoundStructure().GetLayers():
            mat = layer.MaterialId
            break
    except Exception:
        pass
    cs = CompoundStructure.CreateSingleLayerCompoundStructure(MaterialFunctionAssignment.Structure, ft(th), mat)
    new.SetCompoundStructure(cs)
    cache[key] = new
    return new


def floor_type(th, cache={}):
    key = int(round(th * 100))
    if key in cache:
        return cache[key]
    name = "MaterScan solaio %d cm" % key
    types = collect(FloorType)
    for t in types:
        if name_of(t) == name:
            cache[key] = t
            return t
    base = None
    for t in types:
        try:
            if t.IsFoundationSlab:
                continue
        except Exception:
            pass
        if t.GetCompoundStructure() is not None:
            base = t
            break
    if base is None:
        raise Exception("nessun tipo di pavimento nel progetto")
    new = impl(base.Duplicate(name))
    cs = CompoundStructure.CreateSingleLayerCompoundStructure(MaterialFunctionAssignment.Structure, ft(th),
                                                              ElementId.InvalidElementId)
    new.SetCompoundStructure(cs)
    cache[key] = new
    return new


def opening_symbol(kind, width, height, cache={}):
    cat = BuiltInCategory.OST_Doors if kind == "door" else BuiltInCategory.OST_Windows
    syms = collect(FamilySymbol, cat)
    if not syms:
        return None
    base = syms[0]
    fam = base.Family
    name = "MaterScan %dx%d" % (int(round(width * 100)), int(round(height * 100)))
    key = (kind, name)
    if key in cache:
        return cache[key]
    for s in syms:
        if s.Family.Id == fam.Id and name_of(s) == name:
            cache[key] = s
            return s
    new = impl(base.Duplicate(name))
    ok_w = set_double(new, ["DOOR_WIDTH", "WINDOW_WIDTH", "FAMILY_WIDTH_PARAM", "GENERIC_WIDTH"],
                      ["Larghezza", "Width", "Larghezza grezza", "Rough Width"], ft(width))
    ok_h = set_double(new, ["DOOR_HEIGHT", "WINDOW_HEIGHT", "FAMILY_HEIGHT_PARAM", "GENERIC_HEIGHT"],
                      ["Altezza", "Height", "Altezza grezza", "Rough Height"], ft(height))
    if not (ok_w and ok_h):
        say("ATTENZIONE: la famiglia %s non ha larghezza/altezza modificabili: %s con le misure della famiglia"
            % (fam.Name, name))
    if not new.IsActive:
        new.Activate()
        doc.Regenerate()
    cache[key] = new
    return new


# ---------------------------------------------------------------- openings

FT3 = FT ** 3


def wall_volume(wall):
    try:
        p = wall.get_Parameter(BuiltInParameter.HOST_VOLUME_COMPUTED)
        return p.AsDouble() if p is not None else None
    except Exception:
        return None


def rect_hole(wall, o, z0):
    """Rectangular wall opening with the surveyed size (Revit API since 2010)."""
    a = wall.Location.Curve.GetEndPoint(0)
    b = wall.Location.Curve.GetEndPoint(1)
    u = b.Subtract(a).Normalize()                 # methods, not operators: CPython3 engine
    c = pt(o["center"], z0 + o["sill"])
    half = u.Multiply(ft(o["width"]) / 2.0)
    p1 = c.Subtract(half)
    p2 = c.Add(half).Add(XYZ(0, 0, ft(o["height"])))
    return doc.Create.NewOpening(wall, p1, p2)


def place_insert(o, sym, wall, L, z0):
    """Door/window in its wall. Returns (instance, hole_added). If the wall volume does not drop
    (instance not hosted, or a family that does not cut), a rectangular opening is added."""
    v0 = wall_volume(wall)
    inst = doc.Create.NewFamilyInstance(pt(o["center"], z0), sym, wall, L, StructuralType.NonStructural)
    if o["type"] == "window" or o["sill"] > 0.05:
        set_double(inst, ["INSTANCE_SILL_HEIGHT_PARAM"], ["Altezza davanzale", "Sill Height"], ft(o["sill"]))
    tag(inst, o["id"])
    doc.Regenerate()
    v1 = wall_volume(wall)
    host = getattr(inst, "Host", None)
    hosted = host is not None and host.Id == wall.Id
    cut = v0 is not None and v1 is not None and v1 < v0 - 0.001 / FT3
    if cut:
        return inst, False
    hole = rect_hole(wall, o, z0)
    tag(hole, o["id"] + "#foro")
    if not hosted:
        say("%s %s: non agganciata al muro, aggiunto il foro" % (o["type"], o["id"]))
    return inst, True


# ---------------------------------------------------------------- run

def find_level(elev):
    for lv in collect(Level):
        if abs(lv.Elevation - ft(elev)) < ft(0.01):
            return lv
    return None


def plan_view_for(level):
    for vft in collect(ViewFamilyType):
        if vft.ViewFamily == ViewFamily.FloorPlan:
            try:
                ViewPlan.Create(doc, vft.Id, level.Id)
            except Exception:
                pass
            return


def run(path):
    with io.open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if data.get("format") != "materscan-revit":
        return ["Il file non e' un modello MaterScan per Revit"]
    done = already_done()
    TransactionManager.Instance.EnsureInTransaction(doc)
    levels = []
    for lv in data.get("levels", []):
        L = find_level(lv["elevation"])
        if L is None:
            L = Level.Create(doc, ft(lv["elevation"]))
            try:
                L.Name = lv["name"]
            except Exception:
                pass
            plan_view_for(L)
            say("Livello creato: %s (%.2f m)" % (lv["name"], lv["elevation"]))
        levels.append(L)

    walls = {}
    n = 0
    for w in data.get("walls", []):
        if w["id"] in done:
            continue
        try:
            L = levels[w["level"]]
            ln = Line.CreateBound(pt(w["start"], lv_m(data, w["level"])), pt(w["end"], lv_m(data, w["level"])))
            wall = Wall.Create(doc, ln, wall_type(w["thickness"]).Id, L.Id, ft(w["height"]), ft(w["base"]),
                               False, False)
            try:
                wall.get_Parameter(BuiltInParameter.WALL_KEY_REF_PARAM).Set(0)    # centre line
            except Exception:
                pass
            tag(wall, w["id"])
            walls[w["id"]] = wall
            n += 1
        except Exception as e:
            say("Muro %s non creato: %s" % (w["id"], e))
    say("Muri creati: %d" % n)
    doc.Regenerate()

    counts = {"door": 0, "window": 0, "opening": 0, "holes": 0}
    for o in data.get("openings", []):
        if o["id"] in done:
            continue
        wall = walls.get(o["wall"])
        if wall is None:
            say("%s %s: muro ospite non creato in questo giro, saltata" % (o["type"], o["id"]))
            continue
        try:
            L = levels[o["level"]]
            z0 = lv_m(data, o["level"])
            if o["type"] in ("door", "window"):
                sym = opening_symbol(o["type"], o["width"], o["height"])
                if sym is None:
                    say("Nessuna famiglia di %s caricata: messa un'apertura vuota"
                        % ("porte" if o["type"] == "door" else "finestre"))
                else:
                    inst, hole = place_insert(o, sym, wall, L, z0)
                    counts[o["type"]] += 1
                    counts["holes"] += 1 if hole else 0
                    continue
            op = rect_hole(wall, o, z0)
            tag(op, o["id"])
            counts["opening"] += 1
        except Exception as e:
            say("%s %s non creata: %s" % (o["type"], o["id"], e))
    say("Porte: %d, finestre: %d, aperture vuote: %d" % (counts["door"], counts["window"], counts["opening"]))
    if counts["holes"]:
        say("Fori aggiunti nei muri perche' porta/finestra non li bucava: %d (se sposti la porta, sposta anche il foro)"
            % counts["holes"])

    n = 0
    for fl in data.get("floors", []):
        if fl["id"] in done:
            continue
        try:
            L = levels[fl["level"]]
            z = lv_m(data, fl["level"])
            ftype = floor_type(fl["thickness"])
            if hasattr(Floor, "Create"):                       # Revit 2022+
                loops = List[CurveLoop]()
                for lp in fl["loops"]:
                    cl = CurveLoop()
                    for k in range(len(lp)):
                        cl.Append(Line.CreateBound(pt(lp[k], z), pt(lp[(k + 1) % len(lp)], z)))
                    loops.Add(cl)
                floor = Floor.Create(doc, loops, ftype.Id, L.Id)
            else:                                              # Revit 2021 and older
                ca = CurveArray()
                lp = fl["loops"][0]
                for k in range(len(lp)):
                    ca.Append(Line.CreateBound(pt(lp[k], z), pt(lp[(k + 1) % len(lp)], z)))
                floor = doc.Create.NewFloor(ca, ftype, L, False)
            set_double(floor, ["FLOOR_HEIGHTABOVELEVEL_PARAM"], [], ft(fl["top"]))
            tag(floor, fl["id"])
            n += 1
        except Exception as e:
            say("Solaio %s non creato: %s" % (fl.get("name", fl["id"]), e))
    say("Solai creati: %d" % n)

    doc.Regenerate()
    n = 0
    for r in data.get("rooms", []):
        if r["id"] in done:
            continue
        try:
            room = doc.Create.NewRoom(levels[r["level"]], UV(ft(r["point"][0]), ft(r["point"][1])))
            p = room.get_Parameter(BuiltInParameter.ROOM_NAME)
            if p is not None:
                p.Set(r["name"])
            tag(room, r["id"])
            n += 1
        except Exception as e:
            say("Locale %s non creato: %s" % (r["name"], e))
    say("Locali creati: %d" % n)
    TransactionManager.Instance.TransactionTaskDone()
    if done:
        say("Elementi gia' presenti da un giro precedente, non ricreati: %d" % len(done))
    for note in data.get("notes", []):
        say("Nota dal rilievo: %s" % note)
    return report


def lv_m(data, i):
    return float(data["levels"][i]["elevation"])


path = IN[0] if len(IN) > 0 and IN[0] else None
if not path:
    path = pick_file()
if not path:
    OUT = ["Nessun file scelto"]
else:
    try:
        OUT = run(path)
    except Exception as e:
        try:
            TransactionManager.Instance.ForceCloseTransaction()
        except Exception:
            pass
        OUT = report + ["Errore: %s" % e]
