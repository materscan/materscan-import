"""Runs the MaterScan Dynamo script against the mock Revit API (tests/mock_revit.py):
4 x 3 m room with a door, a window, a floor and a room; then the real survey JSON if given.
    python3 -m unittest tests/test_dynamo_script.py
"""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import mock_revit as R  # noqa: E402

SCRIPT = os.environ.get("MS_DYN_SCRIPT") or os.path.join(HERE, "..", "materscan_import", "dynamo", "materscan_revit.py")
FT = 0.3048

ROOM = {
    "format": "materscan-revit", "formatVersion": 1, "units": "m",
    "levels": [{"name": "Piano terra", "elevation": 0.0}],
    "walls": [
        {"id": "W1", "level": 0, "start": [-0.15, -0.15], "end": [4.15, -0.15], "thickness": 0.3, "base": 0.0, "height": 2.7},
        {"id": "W2", "level": 0, "start": [4.15, -0.15], "end": [4.15, 3.15], "thickness": 0.3, "base": 0.0, "height": 2.7},
        {"id": "W3", "level": 0, "start": [-0.15, 3.15], "end": [4.15, 3.15], "thickness": 0.3, "base": 0.0, "height": 2.7},
        {"id": "W4", "level": 0, "start": [-0.15, -0.15], "end": [-0.15, 3.15], "thickness": 0.3, "base": 0.0, "height": 2.7}],
    "openings": [
        {"id": "D1", "type": "door", "wall": "W1", "level": 0, "center": [1.0, -0.15], "width": 0.8, "height": 2.1, "sill": 0.0},
        {"id": "F1", "type": "window", "wall": "W3", "level": 0, "center": [2.0, 3.15], "width": 1.2, "height": 1.4, "sill": 0.9},
        {"id": "O1", "type": "opening", "wall": "W2", "level": 0, "center": [4.15, 1.5], "width": 0.9, "height": 2.2, "sill": 0.0}],
    "floors": [{"id": "S1", "name": "Pavimento", "level": 0, "loops": [[[0, 0], [4, 0], [4, 3], [0, 3]]], "top": 0.0, "thickness": 0.2}],
    "rooms": [{"id": "R1", "name": "Cucina", "level": 0, "point": [2.0, 1.5]}],
    "notes": [],
}


def run_script(doc, path):
    tm = R.install(doc)
    with open(SCRIPT) as fh:
        src = fh.read()
    ns = {"IN": [path], "__name__": "__dynamo__"}
    exec(compile(src, SCRIPT, "exec"), ns)
    return ns["OUT"], tm


def of(doc, cls):
    return [e for e in doc.elements if type(e) is cls]


class KnownRoom(unittest.TestCase):
    def setUp(self):
        self.doc = R.new_document()
        fd, self.path = tempfile.mkstemp(suffix="_modello_revit.json")
        with os.fdopen(fd, "w") as fh:
            json.dump(ROOM, fh)
        self.out, self.tm = run_script(self.doc, self.path)

    def tearDown(self):
        os.remove(self.path)

    def test_report(self):
        self.assertIn("Muri creati: 4", self.out)
        self.assertIn("Porte: 1, finestre: 1, aperture vuote: 1", self.out)
        self.assertIn("Solai creati: 1", self.out)
        self.assertIn("Locali creati: 1", self.out)
        self.assertFalse([l for l in self.out if "non creat" in l or "Errore" in l], self.out)
        self.assertEqual((self.tm.open, self.tm.closed), (1, 1))

    def test_walls_in_feet_with_their_type(self):
        walls = of(self.doc, R.Wall)
        self.assertAlmostEqual(walls[0].Location.Curve.Length * FT, 4.3, places=6)
        self.assertAlmostEqual(walls[1].Location.Curve.Length * FT, 3.3, places=6)
        self.assertAlmostEqual(walls[0].height * FT, 2.7)
        t = [e for e in self.doc.elements if e.Id == walls[0].type_id][0]
        self.assertEqual(t.Name, "MaterScan 30 cm")
        self.assertAlmostEqual(t.GetCompoundStructure().GetLayers()[0].Width * FT, 0.3)
        self.assertEqual(len([e for e in of(self.doc, R.WallType) if e.Name == "MaterScan 30 cm"]), 1)  # one type for 4 walls
        self.assertEqual(walls[0].params["WALL_KEY_REF_PARAM"].value, 0)
        self.assertEqual(walls[0].params["ALL_MODEL_INSTANCE_COMMENTS"].value, "MaterScan:W1")

    def test_door_window_sizes(self):
        inst = of(self.doc, R.Instance)
        door = [i for i in inst if i.category == R.BuiltInCategory.OST_Doors][0]
        win = [i for i in inst if i.category == R.BuiltInCategory.OST_Windows][0]
        self.assertEqual(door.symbol.Name, "MaterScan 80x210")
        self.assertAlmostEqual(door.symbol.params["DOOR_WIDTH"].value * FT, 0.8)
        self.assertAlmostEqual(win.symbol.params["WINDOW_HEIGHT"].value * FT, 1.4)
        self.assertAlmostEqual(win.params["INSTANCE_SILL_HEIGHT_PARAM"].value * FT, 0.9)
        self.assertAlmostEqual(door.point.X * FT, 1.0)
        self.assertEqual(door.host.params["ALL_MODEL_INSTANCE_COMMENTS"].value, "MaterScan:W1")

    def test_empty_opening_box(self):
        o = of(self.doc, R.Opening)[0]
        self.assertAlmostEqual(o.p1.Y * FT, 1.05)
        self.assertAlmostEqual(o.p2.Y * FT, 1.95)
        self.assertAlmostEqual(o.p2.Z * FT, 2.2)

    def test_floor_and_room(self):
        fl = of(self.doc, R.Floor)[0]
        self.assertEqual(len(fl.loops), 1)
        self.assertEqual(len(fl.loops[0].curves), 4)
        room = of(self.doc, R.Room)[0]
        self.assertEqual(room.params["ROOM_NAME"].value, "Cucina")
        self.assertAlmostEqual(room.uv.U * FT, 2.0)

    def test_second_run_creates_nothing(self):
        n = len(self.doc.elements)
        out, _ = run_script(self.doc, self.path)
        self.assertIn("Muri creati: 0", out)
        self.assertEqual(len(self.doc.elements), n + 0, out)


class Hosting(unittest.TestCase):
    def run_with(self, hosts, doc=None):
        doc = doc or R.new_document()
        for e in doc.elements:
            if isinstance(e, R.FamilySymbol):
                e.Family.hosts = hosts
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w") as fh:
            json.dump(ROOM, fh)
        out, _ = run_script(doc, path)
        os.remove(path)
        return doc, out

    def holes(self, doc):
        return [o for o in of(doc, R.Opening) if (o.params["ALL_MODEL_INSTANCE_COMMENTS"].value or "").endswith("#foro")]

    def test_hosted_door_gets_no_extra_hole(self):
        """The family cuts the wall and the cut moves with it: no fixed opening on top."""
        doc, out = self.run_with(True)
        self.assertEqual(self.holes(doc), [], out)
        self.assertEqual(len(of(doc, R.Opening)), 1, out)      # only the surveyed empty opening
        self.assertFalse([l for l in out if "Fori fissi" in l or "non agganciata" in l], out)

    def test_second_overload_hosts_it(self):
        doc, out = self.run_with("4args")
        inst = of(doc, R.FamilyInstance)
        self.assertEqual(len(inst), 2)
        self.assertTrue(all(i.Host is not None for i in inst))
        self.assertEqual(self.holes(doc), [], out)

    def test_not_hosted_gets_a_fixed_hole(self):
        doc, out = self.run_with(False)
        holes = self.holes(doc)
        self.assertEqual(len(holes), 2, out)                   # door + window
        self.assertIn("Fori fissi aggiunti per porte/finestre non agganciate al muro: 2 "
                      "(se le sposti, sposta anche il foro)", out)
        door_hole = [h for h in holes if h.host.params["ALL_MODEL_INSTANCE_COMMENTS"].value == "MaterScan:W1"][0]
        self.assertAlmostEqual(door_hole.p1.X * FT, 0.6)
        self.assertAlmostEqual(door_hole.p2.Z * FT, 2.1)

    def test_rerun_removes_double_holes_of_0_6_4(self):
        """Project made by 0.6.4: hosted door/window plus a fixed opening on top. A new run removes the
        doubles and keeps the surveyed empty opening."""
        doc, out = self.run_with(True)
        walls = {w.params["ALL_MODEL_INSTANCE_COMMENTS"].value: w for w in of(doc, R.Wall)}
        for fi in of(doc, R.FamilyInstance):                   # what 0.6.4 added
            o = doc.Create.NewOpening(fi.host, R.XYZ(fi.point.X - 1, fi.point.Y, 0), R.XYZ(fi.point.X + 1, fi.point.Y, 7))
            o.params["ALL_MODEL_INSTANCE_COMMENTS"].value = fi.params["ALL_MODEL_INSTANCE_COMMENTS"].value + "#foro"
        self.assertEqual(len(of(doc, R.Opening)), 3)
        doc, out = self.run_with(True, doc)
        self.assertEqual(len(of(doc, R.Opening)), 1, out)
        self.assertIn("Fori doppi tolti (la porta/finestra buca gia' il muro e il foro la segue): 2", out)
        self.assertEqual(len(of(doc, R.FamilyInstance)), 2)    # doors/windows untouched, not duplicated


class NoFamilies(unittest.TestCase):
    def test_door_without_family_becomes_opening(self):
        doc = R.new_document()
        doc.elements = [e for e in doc.elements if not isinstance(e, R.FamilySymbol)]
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w") as fh:
            json.dump(ROOM, fh)
        out, _ = run_script(doc, path)
        os.remove(path)
        self.assertEqual(len(of(doc, R.Opening)), 3, out)


@unittest.skipUnless(os.environ.get("MS_SURVEY_JSON"), "set MS_SURVEY_JSON to a real _modello_revit.json")
class RealSurvey(unittest.TestCase):
    def test_runs_clean(self):
        doc = R.new_document()
        data = json.load(open(os.environ["MS_SURVEY_JSON"]))
        out, _ = run_script(doc, os.environ["MS_SURVEY_JSON"])
        print("\n".join(out))
        self.assertIn("Muri creati: %d" % len(data["walls"]), out)
        self.assertFalse([l for l in out if "non creat" in l or "Errore" in l], out)


if __name__ == "__main__":
    unittest.main()
