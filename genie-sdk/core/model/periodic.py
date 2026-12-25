"""Periodic solver z partitions from resolved, enabled geometry in SI units."""
from __future__ import annotations

import math

from genie_protocol._wire import GeometrySpec, _check_range
from pydantic import TypeAdapter


_GEOMETRY = TypeAdapter(list[GeometrySpec])


def _z_row(rotation):
    # The z row of Rz Ry Rx. Exact quarter turns keep vertical walls vertical.
    a, b = (math.radians(v) for v in rotation[:2])
    components = -math.sin(b), math.cos(b)*math.sin(a), math.cos(b)*math.cos(a)
    return tuple(0. if abs(x) < 1e-15 else x for x in components)


def _apart(lo, hi, scale=0.):
    # Trigonometric symmetry and adjoining solids can produce two floating
    # representations of one face. Never use the slicing tolerance to merge.
    return hi - lo > 4*math.ulp(max(scale, abs(lo), abs(hi)))


def _distinct(heights, scale=0.):
    levels = []
    for z in sorted(heights):
        if not levels or _apart(levels[-1], z, scale):
            levels.append(z)
    return levels


def _projected_faces(g, u, v, w):
    """Cap extrema and vertices in z. Polygon rotations pivot about the bounds."""
    if g.type == "polygon_z":
        z0, z1 = g.z_range
        xy = [(x, y) for x, y in g.vertices if not math.isnan(x)]
        xs, ys = zip(*xy)
        cx, cy = (min(xs) + max(xs))/2, (min(ys) + max(ys))/2
        offsets = [u*(x-cx) + v*(y-cy) for x, y in xy]
        center, height = (z0+z1)/2, z1-z0
    else:
        center = g.center[2]
        if g.type == "box":
            x, y, height = g.size
            offsets = [(i*u*x + j*v*y)/2 for i in (-1, 1) for j in (-1, 1)]
        else:
            height = g.height
            if g.type == "ngon_z":
                angles = (math.tau*i/g.n_sides for i in range(g.n_sides))
                offsets = [g.circumradius*(u*math.cos(a) + v*math.sin(a))
                           for a in angles]
            else:
                if g.type == "ellipse_z":
                    spans = [math.hypot(u*g.rx, v*g.ry)]
                elif g.type == "ring_z":
                    spans = [math.hypot(u, v)*r for r in (g.inner_radius, g.outer_radius) if r]
                else:
                    spans = [math.hypot(u, v)*g.radius]
                offsets = [sign*x for x in spans for sign in (-1, 1)]
    projected = {center + offset + sign*w*height/2
                 for sign in (-1, 1) for offset in offsets}
    return _distinct(projected, max(map(abs, projected)))


def _sphere(cuts, center, radius, tol, bottom, top):
    # A midpoint disk swept to each endpoint has a known radial error.
    # On a hemisphere the endpoints bound the error throughout the interval.
    lo, hi = max(-radius, bottom-center), min(radius, top-center)
    if lo >= hi:
        return
    # Emit only geometric boundaries and subdivision midpoints. Mapping
    # a clipped endpoint back via center + (top-center) loses precision.
    cuts.update((center-radius, center, center+radius))
    pending = [(lo, 0.), (0., hi)] if lo < 0 < hi else [(lo, hi)]
    while pending:
        lo, hi = pending.pop()
        mid = (lo + hi)/2
        err = max(abs(math.sqrt(radius**2 + (z-mid)*(z+mid)) - radius)
                  for z in (lo, hi))
        if err > tol:
            if not lo < mid < hi:
                raise ValueError("z_slice_tolerance is below floating-point resolution")
            cuts.add(center+mid)
            pending.extend(((lo, mid), (mid, hi)))


def z_cuts(geometry, tolerance, z_range=None):
    """Clip the partition only. The solver needs full solids at both planes."""
    if not math.isfinite(tolerance) or tolerance <= 0:
        raise ValueError("z_slice_tolerance must be a finite positive length")
    if z_range is None:
        if not geometry:
            raise ValueError("A periodic cell requires enabled geometry or an explicit z_range")
        bottom, top = -math.inf, math.inf
    else:
        try:
            bottom, top = _check_range(z_range)
        except ValueError as exc:
            raise ValueError(f"z_range: {exc}") from exc
    cuts = set()
    for g in _GEOMETRY.validate_python(geometry or []):
        if g.type == "sphere":
            _sphere(cuts, g.center[2], g.radius, tolerance, bottom, top)
            continue
        u, v, w = _z_row(g.rotation)
        if u == v == 0 and g.type == "polygon_z":
            cuts.update(g.z_range)
            continue
        faces = _projected_faces(g, u, v, w)
        cuts.update(faces)
        if u == v == 0 or (g.type == "box" and (u, v, w).count(0.) == 2):
            continue
        # Where occupancy changes, a vertical line crosses the true interface
        # between the sample and the query, at most half a slab away.
        for lo, hi in zip(faces, faces[1:]):
            lo, hi = max(lo, bottom), min(hi, top)
            if lo >= hi:
                continue
            count = math.ceil((hi-lo)/(2*tolerance))
            cuts.update(lo + (hi-lo)*i/count for i in range(1, count))
    if z_range is None:
        return _distinct(cuts)
    # A nearby geometry face must not move a reference plane.
    inner = _distinct(z for z in cuts if _apart(bottom, z) and _apart(z, top))
    return [bottom, *inner, top]
