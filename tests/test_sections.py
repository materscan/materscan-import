"""Unit tests for user sections (straight / jogged). numpy only:
    cd MaterScan/Blender && python3 -m unittest discover -s tests -v
"""
import importlib.util
import math
import os
import sys
import types
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.join(HERE, "..", "materscan_import", "core")
# load core/ as a package without importing the Blender add-on (__init__ needs bpy)
pkg = types.ModuleType("mscore")
pkg.__path__ = [CORE]
sys.modules["mscore"] = pkg
for name in ("sections", "drawings"):
    spec = importlib.util.spec_from_file_location(f"mscore.{name}", os.path.join(CORE, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[f"mscore.{name}"] = mod
    spec.loader.exec_module(mod)
S = sys.modules["mscore.sections"]
D = sys.modules["mscore.drawings"]

LO, HI = np.array([0.0, 0.0, 0.0]), np.array([8.0, 4.0, 2.7])


def box(x0, y0, z0, x1, y1, z1, layer="MS_SEZIONE"):
    v = np.array([[x, y, z] for z in (z0, z1) for y in (y0, y1) for x in (x0, x1)], dtype=float)
    q = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]  # outward
    f = []
    for a, b, c, d in q:
        f += [(a, b, c), (a, c, d)]
    return D.Mesh(layer, v, np.array(f, dtype=np.int64))


class Layout(unittest.TestCase):
    def test_straight_crosses_whole_model(self):
        tr, parts, d = S.layout(S.SectionSpec("C", [(4, 2)], (0, 1)), LO, HI)
        self.assertEqual(len(parts), 1)
        np.testing.assert_allclose(tr, [[-0.8, 2], [8.8, 2]], atol=1e-9)
        p = parts[0]
        np.testing.assert_allclose(p.normal, [0, 1, 0])
        np.testing.assert_allclose(p.u, [1, 0, 0])            # same axes as automatic section A
        self.assertAlmostEqual(p.a, -0.8)
        self.assertAlmostEqual(p.offset, p.a)                  # absolute coordinates

    def test_rotated_straight(self):
        tr, parts, d = S.layout(S.SectionSpec("C", [(4, 2)], (1, 1)), LO, HI)
        self.assertEqual(len(parts), 1)
        n = parts[0].normal[:2]
        np.testing.assert_allclose(n, [math.sqrt(.5)] * 2, atol=1e-9)
        e = (tr[1] - tr[0]) / np.linalg.norm(tr[1] - tr[0])
        self.assertAlmostEqual(float(e @ n), 0.0)               # trace square to the view

    def test_stepped(self):
        pts = [(2, 1), (4, 1), (4, 3), (6, 3)]
        tr, parts, d = S.layout(S.SectionSpec("C", pts, (0, 1)), LO, HI)
        self.assertEqual(len(parts), 2)                         # the jog does not cut
        np.testing.assert_allclose(tr, [[-0.8, 1], [4, 1], [4, 3], [8.8, 3]], atol=1e-9)
        p1, p2 = parts
        self.assertAlmostEqual(p1.origin[1], 1.0)
        self.assertAlmostEqual(p2.origin[1], 3.0)
        self.assertAlmostEqual(p1.b, 4.0)
        self.assertAlmostEqual(p2.a, 4.0)
        self.assertAlmostEqual(p2.offset, 4.0)                 # square segments: absolute x kept

    def test_order_of_points_does_not_matter(self):
        a = S.layout(S.SectionSpec("C", [(2, 1), (4, 1), (4, 3), (6, 3)], (0, 1)), LO, HI)
        b = S.layout(S.SectionSpec("C", [(6, 3), (4, 3), (4, 1), (2, 1)], (0, 1)), LO, HI)
        np.testing.assert_allclose(a[0], b[0])
        self.assertEqual([(p.a, p.b, p.offset) for p in a[1]], [(p.a, p.b, p.offset) for p in b[1]])

    def test_flipped_view_is_not_mirrored(self):
        tr, parts, d = S.layout(S.SectionSpec("C", [(4, 2)], (0, -1)), LO, HI)
        np.testing.assert_allclose(parts[0].u, [-1, 0, 0])      # looking south, east is on the left

    def test_oblique_segment_is_developed(self):
        pts = [(1, 1), (3, 1), (5, 3)]
        tr, parts, d = S.layout(S.SectionSpec("C", pts, (0, 1)), LO, HI)
        self.assertEqual(len(parts), 2)
        L1 = parts[0].b - parts[0].a
        self.assertAlmostEqual(parts[1].offset, parts[0].offset + L1)
        L2 = np.linalg.norm(tr[2] - tr[1])
        self.assertAlmostEqual(parts[1].b - parts[1].a, L2)    # true length, not foreshortened

    def test_end_on_jog_carries_on(self):
        """Scalino button: origin, corner, jog end -> the trace goes on to the model edge."""
        tr, parts, d = S.layout(S.SectionSpec("C", [(4, 2), (6, 2), (6, 3)], (0, 1)), LO, HI)
        np.testing.assert_allclose(tr, [[-0.8, 2], [6, 2], [6, 3], [8.8, 3]], atol=1e-9)
        self.assertEqual(len(parts), 2)
        self.assertAlmostEqual(parts[1].b, 8.8)

    def test_only_a_jog(self):
        tr, parts, d = S.layout(S.SectionSpec("C", [(4, 1), (4, 3)], (0, 1)), LO, HI)
        np.testing.assert_allclose(tr, [[-0.8, 1], [4, 1], [4, 3], [8.8, 3]], atol=1e-9)
        self.assertEqual(len(parts), 2)

    def test_clip_shift(self):
        out = S.clip_shift([(0, 0, 10, 10), (-5, 1, -1, 1), (3, 0, 3, 2)], 2, 4, 100)
        np.testing.assert_allclose(out, [(100, 2, 102, 4), (101, 0, 101, 2)])


class StepCut(unittest.TestCase):
    """Stepped section through a 8x4 m room: each stretch shows only its own cut."""

    def setUp(self):
        t = 0.3
        self.meshes = [
            box(0, -t, 0, 8, 0, 2.7), box(0, 4, 0, 8, 4 + t, 2.7),      # long walls
            box(-t, -t, 0, 0, 4 + t, 2.7), box(8, -t, 0, 8 + t, 4 + t, 2.7),
            box(2, 0, 0, 2.1, 4, 2.7),        # partition x=2: crosses y=1 and y=3
            box(6, 2, 0, 6.1, 4, 2.7),        # partition x=6, y 2..4: crosses y=3 only
            box(6.5, 0, 0, 6.6, 2, 2.7),      # partition x=6.5, y 0..2: crosses y=1 only (outside stretch 1)
        ]

    def run_section(self, pts, d=(0, 1)):
        tr, parts, _ = S.layout(S.SectionSpec("C", pts, d), LO, HI)
        p0 = parts[0]
        v = D.View("Sezione_C", "SEZIONE C-C", p0.origin, p0.normal, p0.u, np.array([0, 0, 1.0]), depth=20)
        v.parts = parts
        D.run_view(v, self.meshes, None, with_cloud=False)
        return v

    def cut_xs(self, v):
        xs = set()
        for x1, y1, x2, y2 in v.lines.get("MS_SEZIONE", []):
            if abs(x1 - x2) < 1e-6 and abs(y2 - y1) > 2:      # vertical edges of cut walls
                xs.add(round(x1, 2))
        return xs

    def test_partitions(self):
        v = self.run_section([(2, 1), (4, 1), (4, 3), (6, 3)])
        xs = self.cut_xs(v)
        self.assertTrue({2.0, 2.1}.issubset(xs), xs)       # stretch 1 cuts the x=2 partition
        self.assertTrue({6.0, 6.1}.issubset(xs), xs)       # stretch 2 cuts the x=6 partition
        self.assertFalse({6.5, 6.6} & xs, xs)              # not the one at x=6.5 (only on y=1, beyond x=4)
        self.assertTrue({-0.3, 0.0, 8.0, 8.3}.issubset(xs), xs)  # outer walls at both ends
        x0, _, x1, _ = v.bbox()
        self.assertGreaterEqual(x0, -0.8 - 1e-6)
        self.assertLessEqual(x1, 8.8 + 1e-6)

    def test_straight_matches_plain_view(self):
        """A straight user section gives the same lines as the plain view of the same plane."""
        v = self.run_section([(4, 1)])
        w = D.View("A", "A", np.array([4, 1, 0.0]), np.array([0, 1, 0.0]), np.array([1, 0, 0.0]),
                   np.array([0, 0, 1.0]), depth=20)
        D.run_view(w, self.meshes, None, with_cloud=False)
        for layer in ("MS_SEZIONE",):
            a = sorted(tuple(round(c, 3) for c in s) for s in v.lines[layer])
            b = sorted(tuple(round(c, 3) for c in s) for s in S.clip_shift(w.lines[layer], -0.8, 8.8, -0.8))
            self.assertEqual(a, b)


if __name__ == "__main__":
    unittest.main()
