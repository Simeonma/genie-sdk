"""RCWA z partitions from resolved, enabled geometry in SI units."""
from __future__ import annotations

import math

from genie_protocol._wire import GeometrySpec
from pydantic import TypeAdapter


_GEOMETRY = TypeAdapter(list[GeometrySpec])


def _z_row(rotation):
    # The z row of Rz Ry Rx. Exact quarter turns keep vertical walls vertical.
    a, b = (math.radians(v) for v in rotation[:2])
    components = -math.sin(b), math.cos(b)*math.sin(a), math.cos(b)*math.cos(a)
    return tuple(0. if abs(x) < 1e-15 else x for x in components)


def _distinct(heights, scale=0.):
    # Trigonometric symmetry and adjoining solids can produce two floating
    # representations of one face. Never use the slicing tolerance to merge.
    levels = []
    for z in sorted(heights):
        if not levels or z - levels[-1] > 4*math.ulp(max(scale, abs(z), abs(levels[-1]))):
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


def _sphere(cuts, center, radius, tol):
    # A midpoint disk swept to each endpoint has a known radial error.
    # On a hemisphere the endpoints bound the error throughout the interval.
    pending = [(0., radius)]
    cuts.add(center)
    while pending:
        lo, hi = pending.pop()
        mid = (lo + hi)/2
        err = max(abs(math.sqrt(radius**2 + (z-mid)*(z+mid)) - radius)
                  for z in (lo, hi))
        if err > tol:
            if not lo < mid < hi:
                raise ValueError("z_slice_tolerance is below floating-point resolution")
            pending.extend(((lo, mid), (mid, hi)))
        else:
            cuts.update((center - hi, center + hi))


def z_cuts(geometry, tolerance):
    """Bound the staircase error without subdividing constant sections."""
    if not math.isfinite(tolerance) or tolerance <= 0:
        raise ValueError("z_slice_tolerance must be a finite positive length")
    if not geometry:
        raise ValueError("RCWA requires enabled geometry to define the z range")
    cuts = set()
    for g in _GEOMETRY.validate_python(geometry):
        if g.type == "sphere":
            _sphere(cuts, g.center[2], g.radius, tolerance)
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
            count = math.ceil((hi-lo)/(2*tolerance))
            cuts.update(lo + (hi-lo)*i/count for i in range(1, count))
    return _distinct(cuts)
