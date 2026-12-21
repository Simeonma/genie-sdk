"""RCWA spectra and diffraction orders in the kernel's electric-field convention."""
from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property

import h5py
import numpy as np


@dataclass(frozen=True)
class RcwaDomain:
    """Cell vectors and center, in metres."""
    l1: np.ndarray
    l2: np.ndarray
    center: np.ndarray


@dataclass(frozen=True)
class RcwaIncidence:
    """One input row. Both angles are in degrees."""
    theta: float
    phi: float
    pol: str


@dataclass(frozen=True)
class RcwaSide:
    """One outgoing side. Matrices end in (output s,p, input s,p).

    jones maps unit incident electric fields to outgoing electric fields.
    efficiency is the corresponding fraction of incident power. The s axis
    is z cross the in-plane propagation direction. The tangential p axis
    follows that direction on both sides. At normal incidence use input phi.

    amplitude, phase (radians) and power have one trailing output (s,p)
    axis for the requested input. A zero field has no phase. Unpolarized
    input carries power but no single complex amplitude or phase.
    """
    jones: np.ndarray
    efficiency: np.ndarray
    amplitude: np.ndarray
    phase: np.ndarray
    power: np.ndarray

    def _at(self, index):
        return RcwaSide(self.jones[:, :, index], self.efficiency[:, :, index],
                        self.amplitude[:, :, index], self.phase[:, :, index],
                        self.power[:, :, index])


class _Spectra:
    """Dataset protocol for the full result and one order, sharing field arrays."""

    @cached_property
    def labels(self):
        # A row can vary in angle, polarization or both. Keep the original
        # sequence even if two rows have identical angles or labels.
        def degrees(x):
            # Keep all significant digits when comparing rows across sweep points.
            return str(x).removesuffix(".0") + "°"

        labels = {
            "incidence": [f"θ={degrees(row.theta)}, φ={degrees(row.phi)}, {row.pol}"
                          for row in self.incidences],
            "pol_out": ["s", "p"], "pol_in": ["s", "p"],
        }
        if isinstance(self, RcwaResult):
            labels["order"] = [f"({m}, {n})" for m, n in self.orders]
        return labels

    @cached_property
    def _axes(self):
        return {"wavelength": self.wavelengths,
                **{k: np.arange(len(v)) for k, v in self.labels.items()}}

    @cached_property
    def units(self):
        return {"wavelength": "m"}

    @cached_property
    def _columns(self):
        # A selected order already has the order axis removed. Never squeeze
        # a singleton incidence or wavelength, or infer axes from their sizes.
        base = ["wavelength", "incidence"]
        out = {"R": (self.R, base), "T": (self.T, base)}
        if isinstance(self, RcwaResult):
            per_order = base + ["order"]
            out["A"] = (self.A, base)
            out["R_orders"] = (self.R_orders, per_order)
            out["T_orders"] = (self.T_orders, per_order)
            out["m"] = (self.orders[:, 0], ["order"])
            out["n"] = (self.orders[:, 1], ["order"])
        else:
            per_order = base
            out["m"] = (np.asarray(self.m), [])
            out["n"] = (np.asarray(self.n), [])
        for key in ("kx", "ky", "kz", "theta", "phi", "propagating"):
            out[key] = (getattr(self, key), per_order)
        for name in ("reflection", "transmission"):
            side = getattr(self, name)
            for key in ("jones", "efficiency"):
                out[f"{name}.{key}"] = (getattr(side, key), per_order + ["pol_out", "pol_in"])
            for key in ("amplitude", "phase", "power"):
                out[f"{name}.{key}"] = (getattr(side, key), per_order + ["pol_out"])
        return out

    @cached_property
    def fields(self):
        return {key: value for key, (value, _) in self._columns.items()}

    @cached_property
    def dims(self):
        return {key: list(dims) for key, (_, dims) in self._columns.items()}

    def coords(self, field):
        return {axis: self._axes[axis] for axis in self.dims[field]}


@dataclass(frozen=True)
class RcwaOrder(_Spectra):
    """A single (m,n) order, preserving the wavelength and incidence axes."""
    m: int
    n: int
    wavelengths: np.ndarray
    incidences: tuple[RcwaIncidence, ...]
    R: np.ndarray
    T: np.ndarray
    kx: np.ndarray
    ky: np.ndarray
    kz: np.ndarray
    theta: np.ndarray
    phi: np.ndarray
    propagating: np.ndarray
    reflection: RcwaSide
    transmission: RcwaSide


@dataclass(frozen=True)
class RcwaResult(_Spectra):
    """Wavelength × incidence totals and order-resolved outgoing data.

    Orders occupy the third axis. The wavevectors use rad/m and the
    diffraction angles use degrees relative to each side's outward normal.
    R and T are powers relative to incident power. A is the stored balance.
    Use propagating to select travelling orders. Evanescent orders have
    complex amplitudes, zero normal power and NaN angles. The outward kz
    corresponds to +z for reflection and -z for transmission.

    Phases use exp(-iwt) and the cell center in x,y. The incident and
    reflected fields are referenced to z_cuts[-1], transmission to z_cuts[0].

    >>> from genie.core.results import open_result
    >>> with open_result("results.h5") as data:
    ...     result = data.get_rcwa()
    >>> specular = result.order(0, 0)
    >>> first_input_T = specular.T[:, 0]
    >>> s_to_p = specular.transmission.jones[..., 1, 0]
    """
    domain: RcwaDomain
    wavelengths: np.ndarray
    incidences: tuple[RcwaIncidence, ...]
    z_cuts: np.ndarray
    layer_thickness: np.ndarray
    orders: np.ndarray
    R: np.ndarray
    T: np.ndarray
    A: np.ndarray
    R_orders: np.ndarray
    T_orders: np.ndarray
    kx: np.ndarray
    ky: np.ndarray
    kz: np.ndarray
    theta: np.ndarray
    phi: np.ndarray
    propagating: np.ndarray
    reflection: RcwaSide
    transmission: RcwaSide

    def order(self, m: int, n: int) -> RcwaOrder:
        """Select by reciprocal-lattice indices, including evanescent orders."""
        if any(isinstance(v, bool) or not isinstance(v, (int, np.integer)) for v in (m, n)):
            raise TypeError("diffraction order indices m and n must be integers")
        hit = np.flatnonzero((self.orders[:, 0] == m) & (self.orders[:, 1] == n))
        if not hit.size:
            raise KeyError(f"diffraction order ({m}, {n}) is outside this result's truncation")
        i = int(hit[0])
        return RcwaOrder(
            int(m), int(n), self.wavelengths, self.incidences,
            self.R_orders[:, :, i], self.T_orders[:, :, i],
            self.kx[:, :, i], self.ky[:, :, i], self.kz[:, :, i],
            self.theta[:, :, i], self.phi[:, :, i], self.propagating[:, :, i],
            self.reflection._at(i), self.transmission._at(i))


def _expect(group, **expected):
    for name, value in expected.items():
        actual = group.attrs.get(name)
        if isinstance(actual, bytes):
            actual = actual.decode("utf-8")
        if not isinstance(actual, str) or actual != value:
            raise ValueError(f"RCWA result {group.name} attribute {name} must be {value!r}")


def read_rcwa(h5) -> RcwaResult:
    """Read a complete RCWA result into arrays independent of the open file."""
    _expect(h5, solver="rcwa", format="genie-results-h5/4")
    diffraction = h5.get("diffraction")
    if not isinstance(diffraction, h5py.Group):
        raise ValueError("RCWA result missing diffraction data. Rerun the job.")
    _expect(diffraction, basis="sp", normalization="unit_electric_field",
            time_convention="exp(-iwt)", reference="domain.center_xy,z_cuts[-1],z_cuts[0]")

    def array(path, shape, kind="f"):
        dataset = h5.get(path)
        if not isinstance(dataset, h5py.Dataset):
            raise ValueError(f"RCWA result missing dataset {path}")
        if (dataset.ndim != len(shape) or not dataset.size or
                any(n is not None and actual != n for actual, n in zip(dataset.shape, shape))):
            raise ValueError(f"RCWA result {path} has shape {dataset.shape}, expected {shape}")
        if kind == "str":
            if h5py.check_string_dtype(dataset.dtype) is None:
                raise ValueError(f"RCWA result {path} must contain text")
            return dataset.asstr()[()]
        if dataset.dtype.kind not in kind:
            raise ValueError(f"RCWA result {path} has unexpected dtype {dataset.dtype}")
        return dataset[()]

    def axis(path):
        values = array(path, (None,))
        if not np.isfinite(values).all() or not (np.diff(values) > 0).all():
            raise ValueError(f"RCWA result {path} must be finite and strictly increasing")
        return values

    wavelengths = axis("wavelength")
    if wavelengths[0] <= 0:
        raise ValueError("RCWA result wavelength must be positive")
    cuts = axis("z_cuts")
    if cuts.size < 2:
        raise ValueError("RCWA result z_cuts needs at least two boundaries")
    theta = array("incidence/theta", (None,))
    phi = array("incidence/phi", theta.shape)
    pol = array("incidence/pol", theta.shape, "str")
    incidences = tuple(RcwaIncidence(float(t), float(p), label)
                       for t, p, label in zip(theta, phi, pol))
    orders = array("orders", (None, 2), "iu")
    if len(np.unique(orders, axis=0)) != len(orders):
        raise ValueError("RCWA result has duplicate diffraction orders")
    total = (wavelengths.size, len(incidences))
    d = (*total, len(orders))

    def side(name):
        prefix = f"diffraction/{name}/"
        matrix = (*d, 2, 2)
        vector = (*d, 2)
        return RcwaSide(
            jones=array(prefix + "jones", matrix, "c"),
            efficiency=array(prefix + "efficiency", matrix),
            amplitude=array(prefix + "amplitude", vector, "c"),
            phase=array(prefix + "phase", vector),
            power=array(prefix + "power", vector))

    return RcwaResult(
        domain=RcwaDomain(array("domain/l1", (2,)), array("domain/l2", (2,)),
                          array("domain/center", (3,))),
        wavelengths=wavelengths, incidences=incidences, z_cuts=cuts,
        layer_thickness=array("layers/thickness", (cuts.size - 1,)),
        orders=orders, R=array("R", total), T=array("T", total), A=array("A", total),
        R_orders=array("R_orders", d), T_orders=array("T_orders", d),
        kx=array("diffraction/kx", d), ky=array("diffraction/ky", d),
        kz=array("diffraction/kz", d, "c"), theta=array("diffraction/theta", d),
        phi=array("diffraction/phi", d), propagating=array("diffraction/propagating", d, "b"),
        reflection=side("reflection"), transmission=side("transmission"))
