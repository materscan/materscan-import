"""Unit tests for the Revit model extraction (numpy only)."""
import importlib.util
import os
import sys
import types
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.join(HERE, "..", "materscan_import", "core")
if "mscore" not in sys.modules:
    pkg = types.ModuleType("mscore")
    pkg.__path__ = [CORE]
    sys.modules["mscore"] = pkg
spec = importlib.util.spec_from_file_location("mscore.revit_dynamo", os.path.join(CORE, "revit_dynamo.py"))
RD = importlib.util.module_from_spec(spec)
spec.loader.exec_module(RD)


def prism(poly, z0, z1):
    """Closed prism over a CCW polygon: (verts, faces) with outward normals."""
    n = len(poly)
    v = np.array([[x, y, z0] for x, y in poly] + [[x, y, z1] for x, y in poly], float)
    f = []
    for i in range(1, n - 1):
        f.append((0, i + 1, i))            # bottom, facing down
        f.append((n, n + i, n + i + 1))    # top, facing up
    for i in range(n):
        j = (i + 1) % n
        f += [(i, j, n + j), (i, n + j, n + i)]
    return v, np.array(f, dtype=np.int64)


def box(x0, y0, x1, y1, z0=0.0, z1=2.7):
    return prism([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], z0, z1)


class Walls(unittest.TestCase):
    def test_box_centerline(self):
        v, _ = box(0, -0.3, 4, 0)
        p0, p1, t, z0, z1 = RD.wall_centerline(v)
        np.testing.assert_allclose([p0, p1], [[0, -0.15], [4, -0.15]], atol=1e-9)
        self.assertAlmostEqual(t, 0.3)
        self.assertEqual((z0, z1), (0.0, 2.7))

    def test_mitre_gives_centreline_crossing(self):
        # wall along X, mitred at x=0: outer face (y=-0.3) starts at x=-0.3, inner (y=0) at x=0
        v, _ = prism([(-0.3, -0.3), (4, -0.3), (4, 0), (0, 0)], 0, 2.7)
        p0, p1, t, _, _ = RD.wall_centerline(v)
        np.testing.assert_allclose(p0, [-0.15, -0.15], atol=1e-9)   # where the centre lines cross

    def test_vertical_wall_points_up(self):
        v, _ = box(-0.3, 0, 0, 3)
        p0, p1, t, _, _ = RD.wall_centerline(v)
        np.testing.assert_allclose([p0, p1], [[-0.15, 0], [-0.15, 3]], atol=1e-9)

    def test_room_4x3_corners_snap(self):
        """4 x 3 m room, 30 cm walls outside the interior faces, butt joints as Bonsai can leave them."""
        boxes = [box(0, -0.3, 4, 0), box(4, -0.3, 4.3, 3.3), box(0, 3, 4, 3.3), box(-0.3, -0.3, 0, 3.3)]
        walls = []
        for v, _ in boxes:
            p0, p1, t, z0, z1 = RD.wall_centerline(v)
            walls.append({"start": list(p0), "end": list(p1), "thickness": t})
        RD.snap_joints(walls)
        corners = {(-0.15, -0.15), (4.15, -0.15), (4.15, 3.15), (-0.15, 3.15)}
        for w in walls:
            for k in ("start", "end"):
                self.assertIn(tuple(round(c, 3) for c in w[k]), corners, w)
        # each corner shared by exactly two wall ends
        ends = [tuple(round(c, 3) for c in w[k]) for w in walls for k in ("start", "end")]
        self.assertTrue(all(ends.count(c) == 2 for c in corners))

    def test_t_joint(self):
        walls = [{"start": [0, 0], "end": [6, 0], "thickness": 0.3},
                 {"start": [3, 0.15], "end": [3, 3], "thickness": 0.1}]   # partition stopping at the face
        RD.snap_joints(walls)
        np.testing.assert_allclose(walls[1]["start"], [3, 0], atol=1e-9)   # onto the host centre line
        np.testing.assert_allclose(walls[0]["start"], [0, 0])               # host untouched


class FloorsRooms(unittest.TestCase):
    def test_slab_outline(self):
        v, f = box(0, 0, 4, 3, -0.2, 0)
        loops = RD.top_outline(v, f)
        self.assertEqual(len(loops), 1)
        self.assertEqual(sorted(map(tuple, loops[0])), [(0, 0), (0, 3), (4, 0), (4, 3)])
        self.assertGreater(RD._area(loops[0]), 0)     # counter-clockwise

    def test_l_slab_outline(self):
        poly = [(0, 0), (4, 0), (4, 1), (1, 1), (1, 3), (0, 3)]
        v, f = prism(poly, -0.2, 0)
        loops = RD.top_outline(v, f)
        self.assertEqual(len(loops[0]), 6)
        self.assertAlmostEqual(abs(RD._area(loops[0])), 6.0)

    def test_room_point_inside_l(self):
        poly = [(0, 0), (4, 0), (4, 1), (1, 1), (1, 4), (0, 4)]
        v, f = prism(poly, 0, 2.7)
        p = RD.inside_point(v, f)
        x, y = p
        self.assertTrue((0 <= x <= 4 and 0 <= y <= 1) or (0 <= x <= 1 and 0 <= y <= 4), p)


if __name__ == "__main__":
    unittest.main()


class Merge(unittest.TestCase):
    def test_overlapping_pieces(self):
        walls = [{"start": [0.87, -0.434], "end": [1.235, -0.437], "thickness": 0.3, "height": 2.7, "level": 0, "_ifc": 1},
                 {"start": [1.024, -0.441], "end": [3.436, -0.341], "thickness": 0.3, "height": 2.7, "level": 0, "_ifc": 2},
                 {"start": [0, 0], "end": [0, 3], "thickness": 0.3, "height": 2.7, "level": 0, "_ifc": 3}]
        self.assertEqual(RD.merge_collinear(walls), 1)
        self.assertEqual(len(walls), 2)
        w = [x for x in walls if x["_ifc"] == 2][0]
        self.assertEqual(w["_ifcs"], [1])
        self.assertLess(w["start"][0], 0.9)               # stretched over the short piece

    def test_parallel_faces_not_merged(self):
        walls = [{"start": [0, 0], "end": [4, 0], "thickness": 0.19, "height": 2.7, "level": 0},
                 {"start": [0, 0.18], "end": [4, 0.18], "thickness": 0.19, "height": 2.7, "level": 0}]
        self.assertEqual(RD.merge_collinear(walls), 0)
