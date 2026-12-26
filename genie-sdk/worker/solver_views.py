"""Translate Studio selections to SDK result operations before plotting."""

from __future__ import annotations

import cmath
import math

import numpy as np

from ..core import results


def _state(value):
    if not isinstance(value, dict):
        return value, "sp"
    a, b, phase = (float(value[key]) for key in ("a", "b", "phase"))
    if not all(map(math.isfinite, (a, b, phase))) or min(a, b) < 0:
        raise ValueError("Enter two non-negative amplitudes and a finite phase.")
    # A quadrature input should produce exactly the same Jones vector as [1, 1j].
    phase %= 360
    if phase % 90 == 0:
        unit = (1, 1j, -1, -1j)[int(phase / 90)]
    else:
        unit = cmath.rect(1, math.radians(phase))
    return [a, b * unit], value["basis"]


def rcwa_view(result, selection, *, field, axes, slices, component):
    """Keep field and angle choices stable when changing polarization or order."""
    field = field or "T"
    order = selection.get("order", "total")
    incident, basis = _state(selection.get("incident", "unpolarized"))
    analyzer, out_basis = _state(selection.get("analyzer"))
    if field == "A" and (order != "total" or analyzer is not None):
        raise ValueError("Absorptance requires all orders and no analyzer.")
    if field not in ("R", "T", "A") and order == "total":
        raise ValueError("Choose a diffraction order.")
    amplitude = field in ("transmission.amplitude", "reflection.amplitude")
    if amplitude and (incident == "unpolarized" or analyzer is None):
        raise ValueError("Choose a coherent input and an analyzer for the amplitude.")

    data = result
    if order not in ("total", "each"):
        data = data.order(*order)
    if amplitude or field in ("R", "T", "A"):
        data = data.polarization(incident, basis=basis, analyzer=analyzer,
                                 analyzer_basis=out_basis if analyzer is not None else None)
    if order == "each" and field in ("R", "T"):
        field += "_orders"
    # Use the SDK phase, including its undefined value at zero amplitude.
    phase = amplitude and component == "angle"
    key = field.replace(".amplitude", ".phase") if phase else field
    ds = results.to_dataset(data)
    dims = ds.dims[key]
    axes = [a for a in (axes or []) if a in dims]
    if not axes:
        axes = [next((a for a in dims[:3] if ds.coords(key)[a].size > 1), dims[0])]
    chosen = {a: (slices or {}).get(a, 0) for a in dims if a not in axes}
    view = results.dataset_view(ds, field=key, axes=axes, slices=chosen, component=component)
    if phase:
        view.update(field=field, complex=True)
    view["orders"] = result.orders.tolist()
    return view


def mode_view(sweep, selection, *, field, axes, slices, component):
    """Plot one measured wavelength and mode. Other groups may have fewer modes."""
    iw, index = selection.get("wavelength", 0), selection.get("index", 0)
    which = selection.get("plane", "cross-section")
    if type(iw) is not int or not 0 <= iw < len(sweep):
        raise ValueError("Choose a wavelength in this MODE result.")
    result = sweep[iw]
    if type(index) is not int or not 0 <= index < result.n_modes:
        raise ValueError("Choose a mode available at this wavelength.")
    if which not in ("cross-section", "delivery"):
        raise ValueError("Choose the cross-section or delivery plane.")
    plane = result.cross_section if which == "cross-section" else result.delivery
    h, v = result.coords
    if h not in "xyz" or v not in "xyz" or h == v:
        raise ValueError("The MODE result is missing its physical axis names.")

    # MODE stores (mode, v, h) with one padding slot on each transverse
    # axis. Edge slots start at 0, centre slots at 1 (mode._grid.valid_span).
    # Each component has its own coordinates, including in a tilted frame.
    edges = {h: plane.edges["h"], v: plane.edges["v"]}
    if any(e.ndim != 1 or len(e) < 2 or not np.all(np.isfinite(e)) or
           not np.all(np.diff(e) > 0) for e in edges.values()):
        raise ValueError("The MODE plane must have finite, increasing grid edges.")
    shape = (result.n_modes, len(edges[v]), len(edges[h]))
    fields, coords = {}, {}
    for key, values in plane.fields.items():
        if key not in ("Ex", "Ey", "Ez", "Hx", "Hy", "Hz") or values.shape != shape:
            raise ValueError(f"Invalid MODE field {key!r}: expected shape {shape}, got {values.shape}.")
        coord, span = {}, {}
        for a, e in edges.items():
            on_edge = (key[1] == a) == (key[0] == "E")
            coord[a] = e[:-1] if on_edge else (e[:-1] + e[1:]) * 0.5
            span[a] = slice(None, -1) if on_edge else slice(1, None)
        fields[key] = values[index, span[v], span[h]]
        coords[key] = coord

    ds = results.Dataset(fields, {key: [v, h] for key in fields}, coords,
                         units={h: "m", v: "m"})
    view = results.dataset_view(ds, field=field, axes=axes or [h, v],
                                slices=slices, component=component)
    if len(view["axes"]) == 2:
        # The displayed cell is bounded by the actual cell edges for centre
        # samples. For edge samples, or a decimated map, use the nearest
        # retained sample within the extent of the computational window.
        view["cells"] = {}
        for a, e in edges.items():
            x = np.asarray(view["coords"][a])
            if a in view["stride"] or np.array_equal(x, e[:-1]):
                e = np.r_[e[0], (x[1:] + x[:-1]) * 0.5, e[-1]]
            view["cells"][a] = e.tolist()
    view["modes"] = {
        "wavelengths": sweep.wavelengths, "wavelength": iw, "index": index,
        "plane": which, "rotated": not np.array_equal(plane.frame_R, np.eye(3)),
        "neff": [[float(n.real), float(n.imag)] for n in result.neff],
    }
    return view


def eigen_view(sweep, selection, *, field, axes, slices, component):
    """Send only the selected values and their path boundaries, without the port fields."""
    columns = {"frequency": sweep.frequency.real, "decay": -sweep.frequency.imag,
               "q_factor": sweep.q_factor}
    field = field or "frequency"
    if field not in columns:
        raise ValueError(f"Unknown EIGEN quantity {field!r}")
    k = len(sweep.kx)
    return {"fields": [{"name": key} for key in columns], "field": field,
            "complex": False, "axes": ["k"], "dims": ["k"], "coords": {"k": list(range(k))},
            "sizes": {"k": k}, "units": {"k": ""}, "slices": {}, "stride": {},
            "values": [float(x) if math.isfinite(x) else None for x in columns[field]],
            "eigen": {"kx": sweep.kx.tolist(), "ky": sweep.ky.tolist(),
                      "contour_points": sweep.contour_points.tolist(),
                      "verification_points": (None if sweep.verification_points is None
                                              else sweep.verification_points.tolist()),
                      "frequency_drift": (None if sweep.frequency_drift is None else
                                          [[float(x) if math.isfinite(x) else None for x in row]
                                           for row in sweep.frequency_drift]),
                      "mode_offsets": sweep.mode_offsets.tolist(),
                      "band_ids": sweep.track_bands().tolist(),
                      "linewidth_status": sweep.linewidth_status.tolist()}}
