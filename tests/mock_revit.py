"""Minimal stand-in for the Revit API, RevitServices and clr, enough to run the MaterScan Dynamo
script outside Revit and check what it would create. Only the calls the script uses."""
import itertools
import math
import sys
import types

_ids = itertools.count(1000)


class ElementId(object):
    def __init__(self, v):
        self.v = v

    def __eq__(self, o):
        return isinstance(o, ElementId) and o.v == self.v

    def __hash__(self):
        return hash(self.v)


ElementId.InvalidElementId = ElementId(-1)


class XYZ(object):
    def __init__(self, x, y, z):
        self.X, self.Y, self.Z = float(x), float(y), float(z)

    def Add(self, o):
        return XYZ(self.X + o.X, self.Y + o.Y, self.Z + o.Z)

    def Subtract(self, o):
        return XYZ(self.X - o.X, self.Y - o.Y, self.Z - o.Z)

    def Multiply(self, k):
        return XYZ(self.X * k, self.Y * k, self.Z * k)

    def Normalize(self):
        n = math.sqrt(self.X ** 2 + self.Y ** 2 + self.Z ** 2)
        return XYZ(self.X / n, self.Y / n, self.Z / n)

    def DistanceTo(self, o):
        return math.sqrt((self.X - o.X) ** 2 + (self.Y - o.Y) ** 2 + (self.Z - o.Z) ** 2)

    def __sub__(self, o):
        raise TypeError("operators are not available on the CPython3 engine")

    __add__ = __sub__


class UV(object):
    def __init__(self, u, v):
        self.U, self.V = u, v


class Line(object):
    def __init__(self, a, b):
        self.a, self.b = a, b

    @staticmethod
    def CreateBound(a, b):
        if a.DistanceTo(b) < 0.0026:
            raise Exception("Curve length is too small")
        return Line(a, b)

    def GetEndPoint(self, i):
        return self.a if i == 0 else self.b

    @property
    def Length(self):
        return self.a.DistanceTo(self.b)


class CurveLoop(object):
    def __init__(self):
        self.curves = []

    def Append(self, c):
        if self.curves and self.curves[-1].b.DistanceTo(c.a) > 1e-6:
            raise Exception("curve loop not contiguous")
        self.curves.append(c)


class CurveArray(CurveLoop):
    pass


class _Enum(object):
    def __init__(self, *names):
        for n in names:
            setattr(self, n, n)


BuiltInParameter = _Enum("SYMBOL_NAME_PARAM", "ALL_MODEL_INSTANCE_COMMENTS", "WALL_KEY_REF_PARAM", "DOOR_WIDTH",
                         "DOOR_HEIGHT", "WINDOW_WIDTH", "WINDOW_HEIGHT", "FAMILY_WIDTH_PARAM", "FAMILY_HEIGHT_PARAM",
                         "GENERIC_WIDTH", "GENERIC_HEIGHT", "INSTANCE_SILL_HEIGHT_PARAM",
                         "FLOOR_HEIGHTABOVELEVEL_PARAM", "ROOM_NAME", "HOST_VOLUME_COMPUTED")
BuiltInCategory = _Enum("OST_Walls", "OST_Doors", "OST_Windows", "OST_Floors", "OST_Rooms", "OST_SWallRectOpening")
StorageType = _Enum("Double", "String", "Integer")
WallKind = _Enum("Basic", "Curtain", "Stacked")
MaterialFunctionAssignment = _Enum("Structure")
ViewFamily = _Enum("FloorPlan", "Section")
StructuralType = _Enum("NonStructural")


class Param(object):
    def __init__(self, st, value=None, ro=False):
        self.StorageType, self.value, self.IsReadOnly = st, value, ro

    def Set(self, v):
        self.value = v
        return True

    def AsString(self):
        return self.value

    def AsDouble(self):
        return self.value


class Element(object):
    category = None
    _params = {}

    def __init__(self, doc, name=""):
        self.Id = ElementId(next(_ids))
        self.Name = name
        self.doc = doc
        self.params = {}
        for k, (st, ro) in self._params.items():
            self.params[k] = Param(st, None, ro)
        if "ALL_MODEL_INSTANCE_COMMENTS" not in self.params and self.category:
            self.params["ALL_MODEL_INSTANCE_COMMENTS"] = Param(StorageType.String)
        doc.elements.append(self)

    def get_Parameter(self, b):
        return self.params.get(b)

    def LookupParameter(self, n):
        return None


class Level(Element):
    def __init__(self, doc, elev, name="Livello"):
        Element.__init__(self, doc, name)
        self.Elevation = elev

    @staticmethod
    def Create(doc, elev):
        return Level(doc, elev, "Livello %d" % len(doc.elements))


class ViewFamilyType(Element):
    def __init__(self, doc, fam):
        Element.__init__(self, doc, "Pianta")
        self.ViewFamily = fam


class ViewPlan(Element):
    @staticmethod
    def Create(doc, vft, lvl):
        v = ViewPlan(doc, "pianta")
        v.level = lvl
        return v


class Layer(object):
    def __init__(self, w, m):
        self.Width, self.MaterialId = w, m


class CompoundStructure(object):
    def __init__(self, layers):
        self.layers = layers

    def GetLayers(self):
        return list(self.layers)

    @staticmethod
    def CreateSingleLayerCompoundStructure(fn, width, mat):
        return CompoundStructure([Layer(width, mat)])


class HostType(Element):
    def __init__(self, doc, name, width=0.5):
        Element.__init__(self, doc, name)
        self.cs = CompoundStructure([Layer(width, ElementId(7))])

    def GetCompoundStructure(self):
        return self.cs

    def SetCompoundStructure(self, cs):
        self.cs = cs

    def Duplicate(self, name):
        t = type(self)(self.doc, name)
        for k in ("Kind", "IsFoundationSlab"):
            if hasattr(self, k):
                setattr(t, k, getattr(self, k))
        return t


class WallType(HostType):
    Kind = WallKind.Basic


class FloorType(HostType):
    IsFoundationSlab = False


class Family(object):
    def __init__(self, name, cuts=True, hosts=True):
        self.Id = ElementId(next(_ids))
        self.Name = name
        self.cuts = cuts          # False: a family that does not cut its host
        self.hosts = hosts        # True, False, or "4args": hosted only by the overload without level


class FamilySymbol(Element):
    _params = {"DOOR_WIDTH": (StorageType.Double, False), "DOOR_HEIGHT": (StorageType.Double, False)}

    def __init__(self, doc, name, family, category):
        Element.__init__(self, doc, name)
        self.Family, self.category, self.IsActive = family, category, False
        if category == BuiltInCategory.OST_Windows:
            self.params = {"WINDOW_WIDTH": Param(StorageType.Double), "WINDOW_HEIGHT": Param(StorageType.Double)}

    def Duplicate(self, name):
        return FamilySymbol(self.doc, name, self.Family, self.category)

    def Activate(self):
        self.IsActive = True


class _Loc(object):
    def __init__(self, c):
        self.Curve = c


class Wall(Element):
    category = BuiltInCategory.OST_Walls
    _params = {"WALL_KEY_REF_PARAM": (StorageType.Integer, False), "HOST_VOLUME_COMPUTED": (StorageType.Double, True)}

    @staticmethod
    def Create(doc, line, type_id, level_id, height, offset, flip, structural):
        w = Wall(doc, "Muro")
        w.Location, w.type_id, w.level_id, w.height, w.offset = _Loc(line), type_id, level_id, height, offset
        t = [e for e in doc.elements if e.Id == type_id][0]
        w.params["HOST_VOLUME_COMPUTED"].value = line.Length * height * t.cs.layers[0].Width
        return w

    def cut(self, w, h):
        self.params["HOST_VOLUME_COMPUTED"].value -= w * h * [e for e in self.doc.elements if e.Id == self.type_id][0].cs.layers[0].Width


class Floor(Element):
    category = BuiltInCategory.OST_Floors
    _params = {"FLOOR_HEIGHTABOVELEVEL_PARAM": (StorageType.Double, False)}

    @staticmethod
    def Create(doc, loops, type_id, level_id):
        f = Floor(doc, "Pavimento")
        f.loops, f.type_id, f.level_id = list(loops), type_id, level_id
        return f


class FamilyInstance(Element):
    _params = {"INSTANCE_SILL_HEIGHT_PARAM": (StorageType.Double, False)}


Instance = FamilyInstance


class Opening(Element):
    category = BuiltInCategory.OST_SWallRectOpening

    @property
    def BoundaryRect(self):
        return [self.p1, self.p2]

    @property
    def Host(self):
        return self.host


class Room(Element):
    category = BuiltInCategory.OST_Rooms
    _params = {"ROOM_NAME": (StorageType.String, False)}


class _Creator(object):
    def __init__(self, doc):
        self.doc = doc

    def NewFamilyInstance(self, p, sym, host, *rest):
        level = rest[0] if len(rest) == 2 else None
        if not sym.IsActive:
            raise Exception("symbol not active")
        i = FamilyInstance(self.doc, sym.Name)
        i.category, i.symbol, i.host, i.point, i.level = sym.category, sym, host, p, level
        i.Location = types.SimpleNamespace(Point=p)
        h = sym.Family.hosts
        i.Host = host if (h is True or (h == "4args" and level is None)) else None
        i.params["ALL_MODEL_INSTANCE_COMMENTS"] = Param(StorageType.String)
        if sym.Family.cuts and i.Host is not None:
            wp = sym.params.get("DOOR_WIDTH") or sym.params.get("WINDOW_WIDTH")
            hp = sym.params.get("DOOR_HEIGHT") or sym.params.get("WINDOW_HEIGHT")
            host.cut(wp.value, hp.value)
        return i

    def NewOpening(self, wall, p1, p2):
        o = Opening(self.doc, "Apertura")
        o.host, o.p1, o.p2 = wall, p1, p2
        wall.cut(math.hypot(p2.X - p1.X, p2.Y - p1.Y), p2.Z - p1.Z)
        return o

    def NewRoom(self, level, uv):
        r = Room(self.doc, "Locale")
        r.level, r.uv = level, uv
        return r


class Document(object):
    def __init__(self):
        self.elements = []
        self.Create = _Creator(self)
        self.regenerations = 0

    def Regenerate(self):
        self.regenerations += 1

    def Delete(self, eid):
        self.elements = [e for e in self.elements if e.Id != eid]


class FilteredElementCollector(object):
    def __init__(self, doc):
        self.items = list(doc.elements)

    def OfClass(self, cls):
        self.items = [e for e in self.items if type(e) is cls]
        return self

    def OfCategory(self, cat):
        self.items = [e for e in self.items if e.category == cat]
        return self

    def WhereElementIsNotElementType(self):
        self.items = [e for e in self.items if not isinstance(e, (HostType, FamilySymbol))]
        return self

    def __iter__(self):
        return iter(self.items)


class _NetList(list):
    def Add(self, x):
        self.append(x)


class _List(object):
    def __getitem__(self, t):
        return _NetList


class _TM(object):
    def __init__(self):
        self.open = 0
        self.closed = 0

    def EnsureInTransaction(self, doc):
        self.open += 1

    def TransactionTaskDone(self):
        self.closed += 1

    def ForceCloseTransaction(self):
        self.closed += 1


def install(doc):
    """Register fake modules; returns the transaction manager."""
    db = types.ModuleType("Autodesk.Revit.DB")
    for n, v in list(globals().items()):
        if not n.startswith("_") and n not in ("install", "itertools", "math", "sys", "types"):
            setattr(db, n, v)
    st = types.ModuleType("Autodesk.Revit.DB.Structure")
    st.StructuralType = StructuralType
    rs_p = types.ModuleType("RevitServices.Persistence")
    rs_p.DocumentManager = types.SimpleNamespace(Instance=types.SimpleNamespace(CurrentDBDocument=doc))
    tm = _TM()
    rs_t = types.ModuleType("RevitServices.Transactions")
    rs_t.TransactionManager = types.SimpleNamespace(Instance=tm)
    gen = types.ModuleType("System.Collections.Generic")
    gen.List = _List()
    clr = types.ModuleType("clr")
    clr.AddReference = lambda *a: None
    for name, mod in (("clr", clr), ("Autodesk", types.ModuleType("Autodesk")),
                      ("Autodesk.Revit", types.ModuleType("Autodesk.Revit")), ("Autodesk.Revit.DB", db),
                      ("Autodesk.Revit.DB.Structure", st), ("RevitServices", types.ModuleType("RevitServices")),
                      ("RevitServices.Persistence", rs_p), ("RevitServices.Transactions", rs_t),
                      ("System", types.ModuleType("System")), ("System.Collections", types.ModuleType("System.Collections")),
                      ("System.Collections.Generic", gen)):
        sys.modules[name] = mod
    return tm


def new_document():
    """A project like the Revit architectural template: one level, a basic wall type, a floor type,
    one door and one window family."""
    doc = Document()
    Level(doc, 0.0, "Livello 1")
    ViewFamilyType(doc, ViewFamily.FloorPlan)
    WallType(doc, "Generico - 200 mm")
    FloorType(doc, "Generico 300 mm")
    FamilySymbol(doc, "0915 x 2134 mm", Family("Porta singola"), BuiltInCategory.OST_Doors)
    FamilySymbol(doc, "0915 x 1220 mm", Family("Finestra fissa"), BuiltInCategory.OST_Windows)
    return doc
