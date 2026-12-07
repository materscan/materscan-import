"""Vertical sections placed by the user: straight or jogged (stepped) traces in plan.

A section is a polyline in plan P0..Pn (metres, CAD Z-up) plus a horizontal viewing direction d.
- A segment within JOG_DEG of d is a jog: it does not cut and takes no room in the drawing.
- Every other segment cuts with its own vertical plane, looking along the segment normal on the d side.
- The two end segments are stretched to the model box (+ `over`) when they cut; an end on a jog
  carries on square to the view until it leaves the box. So the trace always crosses the whole
  building, like the automatic A/B sections.
- The drawing is developed along the trace: X = offset + position along the segment. The first
  offset is u·P with u = d × Z, so a straight section keeps the same absolute coordinates as the
  automatic ones, and a stepped section whose segments are square to d keeps absolute coordinates too.

numpy only: no Blender, no ifcopenshell.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

import numpy as np

JOG_DEG = 15.0   # segments closer than this to the viewing direction are jogs


@dataclass
class SectionSpec:
    letter: str
    points: list            # [(x, y), ...] in plan, first = section origin
    direction: tuple        # (dx, dy) viewing direction, need not be unit
    depth: float = 0.0      # how far beyond the plane to look; 0 = whole model


@dataclass
class Part:
    origin: np.ndarray      # (3,) point on the cutting plane, z = 0
    normal: np.ndarray      # (3,) viewing direction of this segment
    u: np.ndarray           # (3,) drawing X axis = normal × Z
    a: float                # segment start, u·p
    b: float                # segment end, u·p
    offset: float           # drawing x of the segment start


def _unit(v) -> Optional[np.ndarray]:
    n = math.hypot(float(v[0]), float(v[1]))
    return None if n < 1e-9 else np.array([v[0] / n, v[1] / n], dtype=float)


def line_box(p, e, lo, hi):
    """Parameters (t0, t1) where the line p + t·e crosses the 2D box [lo, hi]; None if it misses."""
    t0, t1 = -math.inf, math.inf
    for k in (0, 1):
        if abs(e[k]) < 1e-12:
            if p[k] < lo[k] or p[k] > hi[k]:
                return None
            continue
        a, b = (lo[k] - p[k]) / e[k], (hi[k] - p[k]) / e[k]
        t0, t1 = max(t0, min(a, b)), min(t1, max(a, b))
    return (t0, t1) if t0 <= t1 else None


def is_jog(p, q, d) -> bool:
    e = _unit(np.asarray(q) - np.asarray(p))
    return e is None or abs(float(e @ d)) > math.cos(math.radians(JOG_DEG))


def layout(spec: SectionSpec, lo, hi, over: float = 0.8):
    """-> (trace (k, 2) after stretching the ends, parts, d (2,) unit).
    lo/hi: model box (at least x, y). Raises ValueError for a horizontal-less direction."""
    d = _unit(spec.direction)
    if d is None:
        raise ValueError("direzione di vista nulla")
    u = np.array([d[1], -d[0]])
    lo2 = np.asarray(lo, float)[:2] - over
    hi2 = np.asarray(hi, float)[:2] + over
    P = []
    for p in spec.points:
        p = np.asarray(p, float)[:2]
        if not P or math.hypot(*(p - P[-1])) > 1e-3:
            P.append(p)
    if not P:
        return np.zeros((0, 2)), [], d

    if len(P) == 1:
        p = P[0]
        tt = line_box(p, u, lo2, hi2) or (-2.0, 2.0)
        P = [p + u * tt[0], p + u * tt[1]]
    else:
        if float((P[-1] - P[0]) @ u) < 0:     # walk the trace left to right as seen by the viewer
            P = P[::-1]
        for end, prev, side in ((0, 1, -1.0), (-1, -2, 1.0)):
            if is_jog(P[prev], P[end], d):
                # the trace ends on a jog: carry on square to the view, out of the model
                e = u * side
                tt = line_box(P[end], e, lo2, hi2)
                if tt is not None and tt[1] > 1e-6:
                    q = P[end] + e * tt[1]
                    if end == 0:
                        P.insert(0, q)
                    else:
                        P.append(q)
                continue
            e = _unit(P[end] - P[prev])
            tt = line_box(P[end], e, lo2, hi2)
            if tt is not None and tt[1] > 0:
                P[end] = P[end] + e * tt[1]

    parts: list[Part] = []
    offset = None
    for a, b in zip(P[:-1], P[1:]):
        if is_jog(a, b, d):
            continue
        e = _unit(b - a)
        n = np.array([-e[1], e[0]])
        if float(n @ d) < 0:
            n = -n
        pu = np.array([n[1], -n[0]])          # n × Z: right-hand side of the viewer, never mirrored
        ta, tb = sorted((float(a @ pu), float(b @ pu)))
        if offset is None:
            offset = ta
        parts.append(Part(np.array([a[0], a[1], 0.0]), np.array([n[0], n[1], 0.0]),
                          np.array([pu[0], pu[1], 0.0]), ta, tb, offset))
        offset += tb - ta
    return np.array(P), parts, d


def clip_shift(segs: list, a: float, b: float, offset: float, tol: float = 1e-6) -> list:
    """Keep the parts of 2D segments with a <= x <= b, then move x to the developed position."""
    out = []
    dx = offset - a
    for s in segs:
        x1, y1, x2, y2 = s[:4]
        if x1 > x2:
            x1, y1, x2, y2 = x2, y2, x1, y1
        if x2 < a - tol or x1 > b + tol:
            continue
        if x2 - x1 > 1e-12:
            ya = y1 + (y2 - y1) * (a - x1) / (x2 - x1)
            yb = y1 + (y2 - y1) * (b - x1) / (x2 - x1)
            if x1 < a:
                x1, y1 = a, ya
            if x2 > b:
                x2, y2 = b, yb
        if math.hypot(x2 - x1, y2 - y1) < 1e-6:
            continue
        out.append((x1 + dx, y1, x2 + dx, y2))
    return out
