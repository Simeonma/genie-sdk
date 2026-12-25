"""RCWA angular grids, complex Jones matrices and polarization channels."""
from __future__ import annotations

from dataclasses import dataclass, replace
from functools import cached_property

import h5py
import numpy as np

from .dataset import _DerivedFields


@dataclass(frozen=True)
class RcwaDomain:
    """Cell vectors and center, in metres."""
    l1: np.ndarray
    l2: np.ndarray
    center: np.ndarray


def _frame(phi):
    """Orthonormal transverse coordinates. Rows are s and p in the rotated x,y basis."""
    rad = np.radians(phi)
    c, s = np.cos(rad), np.sin(rad)
    return np.stack((-s, c, c, s), axis=-1).reshape(rad.shape + (2, 2))


def _exit_phi(incidence_phi, theta, phi, propagating):
    # At normal exit the plane of incidence is the specified input azimuth.
    # Evanescent orders have a complex longitudinal component and no real frame.
    out = np.where(theta == 0., incidence_phi, phi)
    out[propagating != 1] = np.nan
    return out


def _jones_xy(jones_sp, incidence_phi, theta, phi, propagating):
    out = _exit_phi(incidence_phi, theta, phi, propagating)
    return _frame(out) @ jones_sp @ _frame(incidence_phi)


def _state_sp(value, basis, phi, *, analyzer=False):
    name = "analyzer" if analyzer else "polarization"
    if basis not in ("sp", "xy"):
        key = "analyzer_basis" if analyzer else "polarization basis"
        raise ValueError(f"{key} must be 'sp' or 'xy'")
    if isinstance(value, str):
        if value == "unpolarized" and not analyzer:
            return None
        if value not in ("s", "p", "x", "y"):
            extra = "" if analyzer else ", unpolarized"
            raise ValueError(f"{name} must be s, p, x, y{extra} or a Jones vector")
        basis = "xy" if value in ("x", "y") else "sp"
        value = [1, 0] if value in ("s", "x") else [0, 1]
    a = np.asarray(value)
    if a.shape != (2,) or a.dtype.kind not in "iufc" or not np.isfinite(a).all():
        raise ValueError(f"{name} requires a finite two-component Jones vector")
    a = a.astype(complex)
    # Scale first so a perfectly valid large or tiny vector retains its phase.
    scale = max(np.abs(a.real).max(), np.abs(a.imag).max())
    if scale == 0.:
        raise ValueError(f"{name} cannot be the zero vector")
    # Complex division can overflow when 1/scale exceeds the largest float.
    a.real /= scale
    a.imag /= scale
    a /= np.linalg.norm(a)
    return _frame(phi) @ a if basis == "xy" else a


def _intensity(a):
    # Match the kernel's electric-field norm without a square root.
    return (a.conj() * a).real


@dataclass(frozen=True)
class _ExitDirection:
    """Per-order direction on one side, preserved when selecting a polarization."""
    kz: np.ndarray
    theta: np.ndarray
    phi: np.ndarray
    propagating: np.ndarray

    def _slice_order(self, i, **values):
        return replace(self, kz=self.kz[..., i], theta=self.theta[..., i],
                       phi=self.phi[..., i], propagating=self.propagating[..., i], **values)


@dataclass(frozen=True)
class RcwaPolarizedSide(_ExitDirection):
    """Outgoing s,p components or one projected value per diffraction order.

    Phase is in radians, power is relative to the incident power.
    A zero field has no phase. Unpolarized light has neither a single complex
    amplitude nor a phase. Both are represented by NaN in that case.
    """
    amplitude: np.ndarray
    phase: np.ndarray
    power: np.ndarray
    _analyzed: bool = False

    @property
    def _order_power(self):
        return self.power if self._analyzed else self.power.sum(axis=-1)

    def _at(self, i):
        # The order axis stays fourth even when the analyzer removes pol_out.
        return self._slice_order(i, amplitude=self.amplitude[:, :, :, i],
                                 phase=self.phase[:, :, :, i], power=self.power[:, :, :, i])


@dataclass(frozen=True)
class RcwaSide(_ExitDirection):
    """Electric field Jones matrices. The last two axes are output and input.

    The s axis is z cross the in-plane direction. Tangential p points along
    that direction on both sides. At normal incidence use incidence_phi.
    """
    jones_sp: np.ndarray
    _incidence_phi: np.ndarray

    @property
    def jones_xy(self):
        """Rotate both transverse frames to x,y. Undefined for evanescent orders."""
        return _jones_xy(self.jones_sp, self._incidence_phi, self.theta,
                         self.phi, self.propagating)

    def _at(self, i):
        return self._slice_order(i, jones_sp=self.jones_sp[..., i, :, :],
                                 _incidence_phi=self._incidence_phi[:, 0])

    def _project(self, vector, incoming, analyzer, analyzer_basis, *, mu_ratio=1.):
        # Preserve the column axis until after the analyzer. For unpolarized
        # light each incident column has coherent s,p output components.
        field = self.jones_sp
        if vector is not None:
            field = field @ vector[..., None]
        if analyzer is not None:
            out = _exit_phi(self._incidence_phi, self.theta, self.phi, self.propagating)
            bra = _state_sp(analyzer, analyzer_basis, out, analyzer=True).conj()[..., None, :]
            field = (bra @ field)[..., 0, :]
        if vector is None:
            intensity = (_intensity(field[..., 0]) + _intensity(field[..., 1])) * .5
            amplitude = np.broadcast_to(complex(np.nan, np.nan), intensity.shape)
            phase = np.broadcast_to(np.nan, intensity.shape)
        else:
            amplitude = field[..., 0]
            intensity = _intensity(amplitude)
            phase = np.where(amplitude == 0., np.nan, np.angle(amplitude))
        # For unit electric field, normal flux scales as Re(kz)/mu.
        # The incident and reflected waves share the same permeability.
        ratio = np.where(self.propagating, self.kz.real / incoming * mu_ratio, 0.)
        if analyzer is None:
            power = intensity * ratio[..., None]
        else:
            # XY is undefined for evanescent orders, but their flux is zero.
            power = np.where(self.propagating, intensity * ratio, 0.)
        return RcwaPolarizedSide(self.kz, self.theta, self.phi, self.propagating,
                                 amplitude, phase, power, analyzer is not None)


@dataclass(frozen=True)
class _Spectra:
    wavelengths: np.ndarray
    incidence_theta: np.ndarray
    incidence_phi: np.ndarray
    R: np.ndarray
    T: np.ndarray
    kx: np.ndarray
    ky: np.ndarray
    _incident_kz: np.ndarray
    _mu_ratio: np.ndarray
    reflection: RcwaSide | RcwaPolarizedSide
    transmission: RcwaSide | RcwaPolarizedSide

    def polarization(self, value, basis="sp", *, analyzer=None, analyzer_basis=None):
        """Select s, p, x, y, unpolarized or a two-component complex Jones vector.

        The optional analyzer selects one outgoing state per ray on both sides.
        A complex vector uses basis ("sp" or "xy") unless analyzer_basis
        overrides it for the output. Named states select their own frame.
        With the analyzer, the normalized amplitude is b† J a. R and T are
        fractions of incident power and do not determine absorption. Only the
        input may be unpolarized. In that case average the two detected powers.
        """
        if isinstance(self.reflection, RcwaPolarizedSide):
            raise ValueError("polarization has already been selected")
        full = isinstance(self, RcwaResult)
        vector = _state_sp(value, basis, self.reflection._incidence_phi)
        if analyzer is None and analyzer_basis is not None:
            raise ValueError("analyzer_basis requires an analyzer")
        frame = basis if analyzer_basis is None else analyzer_basis
        # Both sides use incident flux. Retain the specular reflection kz
        # even when the selected diffraction order has a different direction.
        incoming = self._incident_kz[..., None] if full else self._incident_kz
        mu_ratio = self._mu_ratio[:, None, None]
        reflection = self.reflection._project(vector, incoming, analyzer, frame)
        transmission = self.transmission._project(
            vector, incoming, analyzer, frame, mu_ratio=mu_ratio[..., None] if full else mu_ratio)
        ro, to = reflection._order_power, transmission._order_power
        if not full:
            return replace(self, reflection=reflection, transmission=transmission, R=ro, T=to)
        r, t = ro.sum(axis=-1), to.sum(axis=-1)
        return replace(self, reflection=reflection, transmission=transmission,
                       R_orders=ro, T_orders=to, R=r, T=t,
                       _A=1. - r - t if analyzer is None else None)

    @cached_property
    def labels(self):
        labels = {"pol_out": ["s", "p"]}
        if isinstance(self.reflection, RcwaSide):
            labels.update(pol_in=["s", "p"], xy_out=["x", "y"], xy_in=["x", "y"])
        elif self.reflection._analyzed:
            labels = {}
        if isinstance(self, RcwaResult):
            labels["order"] = [f"({m}, {n})" for m, n in self.orders]
        return labels

    @cached_property
    def _axes(self):
        return {"wavelength": self.wavelengths,
                "incidence_theta": self.incidence_theta, "incidence_phi": self.incidence_phi,
                **{k: np.arange(len(v)) for k, v in self.labels.items()}}

    @cached_property
    def units(self):
        return {"wavelength": "m", "incidence_theta": "°", "incidence_phi": "°"}

    @cached_property
    def _columns(self):
        base = ["wavelength", "incidence_theta", "incidence_phi"]
        input_axis = ["pol_in"] if isinstance(self.reflection, RcwaSide) else []
        out = {"R": (self.R, base + input_axis), "T": (self.T, base + input_axis)}
        if isinstance(self, RcwaResult):
            per_order = base + ["order"]
            if self._A is not None:
                out["A"] = (self.A, base + input_axis)
            out["R_orders"] = (self.R_orders, per_order + input_axis)
            out["T_orders"] = (self.T_orders, per_order + input_axis)
            out["m"] = (self.orders[:, 0], ["order"])
            out["n"] = (self.orders[:, 1], ["order"])
        else:
            per_order = base
            out["m"] = (np.asarray(self.m), [])
            out["n"] = (np.asarray(self.n), [])
        for key in ("kx", "ky"):
            out[key] = (getattr(self, key), per_order)
        for name in ("reflection", "transmission"):
            side = getattr(self, name)
            for key in ("kz", "theta", "phi", "propagating"):
                out[f"{name}.{key}"] = (getattr(side, key), per_order)
            if isinstance(side, RcwaSide):
                out[f"{name}.jones_sp"] = (side.jones_sp, per_order + ["pol_out", "pol_in"])
            else:
                axes = per_order if side._analyzed else per_order + ["pol_out"]
                for key in ("amplitude", "phase", "power"):
                    out[f"{name}.{key}"] = (getattr(side, key), axes)
        return out

    @cached_property
    def fields(self):
        arrays = {key: value for key, (value, _) in self._columns.items()}
        if isinstance(self.reflection, RcwaPolarizedSide):
            return arrays
        # The same formula applies to a stacked sweep. Only the small azimuth
        # axis is captured, so the sweep can release its individual point arrays.
        phi = self.reflection._incidence_phi
        def xy(name):
            def rotate(jones, data):
                return _jones_xy(jones, phi, data[f"{name}.theta"], data[f"{name}.phi"],
                                 data[f"{name}.propagating"])
            return rotate

        return _DerivedFields(arrays, {f"{name}.jones_xy": (f"{name}.jones_sp", xy(name))
                                       for name in ("reflection", "transmission")})

    @cached_property
    def dims(self):
        out = {key: list(dims) for key, (_, dims) in self._columns.items()}
        if isinstance(self.reflection, RcwaSide):
            for name in ("reflection", "transmission"):
                out[f"{name}.jones_xy"] = out[f"{name}.theta"] + ["xy_out", "xy_in"]
        return out

    def coords(self, field):
        return {axis: self._axes[axis] for axis in self.dims[field]}


@dataclass(frozen=True)
class RcwaOrder(_Spectra):
    """A single (m,n) order retaining wavelength, polar and azimuthal angle axes."""
    m: int
    n: int


@dataclass(frozen=True)
class RcwaResult(_Spectra):
    """RCWA angular grid. Axes start with wavelength, incidence_theta, incidence_phi.

    Both incidence angles and diffraction angles are in degrees. Orders occupy
    the fourth axis of per-order data. R and T are fractions of incident power,
    A is the balance before any output analyzer. Without polarization
    selection these end in input s,p.
    kx and ky are shared by both sides. Each side has its own kz, theta, phi
    and propagating mask. Evanescent orders have complex s,p fields, zero
    normal power and NaN angles. Wavevectors use rad/m. Outward kz corresponds
    to +z for reflection and -z for transmission.

    Phases use exp(-iwt) and the cell center in x,y. The incident and
    reflected fields are referenced to z_cuts[-1], transmission to z_cuts[0].

    >>> specular = result.order(0, 0)
    >>> s_to_p = specular.transmission.jones_sp[..., 1, 0]
    >>> total_T = result.polarization("unpolarized").T
    >>> specular_T = specular.polarization([1, 1j], basis="xy").T
    >>> cross_T = specular.polarization("x", analyzer="y").T
    """
    domain: RcwaDomain
    z_cuts: np.ndarray
    layer_thickness: np.ndarray
    orders: np.ndarray
    _A: np.ndarray | None
    R_orders: np.ndarray
    T_orders: np.ndarray

    @property
    def A(self):
        """Absorption requires the power in both outgoing polarizations."""
        if self._A is None:
            raise AttributeError("A is unavailable after an analyzer. Select the input alone for absorption.")
        return self._A

    def order(self, m: int, n: int) -> RcwaOrder:
        """Select by reciprocal-lattice indices, including evanescent orders."""
        if any(isinstance(v, bool) or not isinstance(v, (int, np.integer)) for v in (m, n)):
            raise TypeError("diffraction order indices m and n must be integers")
        hit = np.flatnonzero((self.orders[:, 0] == m) & (self.orders[:, 1] == n))
        if not hit.size:
            raise KeyError(f"diffraction order ({m}, {n}) is outside this result's truncation")
        i = int(hit[0])
        return RcwaOrder(
            self.wavelengths, self.incidence_theta, self.incidence_phi,
            self.R_orders[:, :, :, i], self.T_orders[:, :, :, i],
            self.kx[..., i], self.ky[..., i], self._incident_kz, self._mu_ratio,
            self.reflection._at(i), self.transmission._at(i), int(m), int(n))


def _attribute(group, name):
    value = group.attrs.get(name)
    return value.decode("utf-8") if isinstance(value, bytes) else value


def _expect(group, **expected):
    for name, value in expected.items():
        actual = _attribute(group, name)
        if not isinstance(actual, str) or actual != value:
            raise ValueError(f"RCWA result {group.name} attribute {name} must be {value!r}")


def read_rcwa(h5) -> RcwaResult:
    """Read a complete RCWA angular grid independent of the open file."""
    _expect(h5, solver="rcwa", format="genie-results-h5/4")
    layout = _attribute(h5, "rcwa_layout")
    if not isinstance(layout, str) or layout not in ("angular-grid/2", "angular-grid/2+mu"):
        raise ValueError("Unsupported RCWA result rcwa_layout. Rerun the job or update the SDK.")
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
        if dataset.dtype.kind not in kind:
            raise ValueError(f"RCWA result {path} has unexpected dtype {dataset.dtype}")
        return dataset[()]

    def axis(path, *, increasing=True):
        values = array(path, (None,))
        if not np.isfinite(values).all():
            raise ValueError(f"RCWA result {path} must be finite")
        if increasing and not (np.diff(values) > 0).all():
            raise ValueError(f"RCWA result {path} must be strictly increasing")
        return values

    wavelengths = axis("wavelength")
    if wavelengths[0] <= 0:
        raise ValueError("RCWA result wavelength must be positive")
    if layout == "angular-grid/2+mu":
        mu_ratio = array("diffraction/mu_ratio", wavelengths.shape)
        if not np.all(np.isfinite(mu_ratio) & (mu_ratio > 0.)):
            raise ValueError("RCWA result diffraction/mu_ratio must be finite and positive")
    else:
        if "mu_ratio" in diffraction:
            raise ValueError("RCWA result diffraction/mu_ratio requires rcwa_layout 'angular-grid/2+mu'")
        mu_ratio = np.ones(wavelengths.shape)
    cuts = axis("z_cuts")
    if cuts.size < 2:
        raise ValueError("RCWA result z_cuts needs at least two boundaries")
    polar = axis("incidence_theta", increasing=False)
    if np.any((polar < 0.) | (polar >= 90.)):
        raise ValueError("RCWA result incidence_theta must be in [0, 90) degrees")
    azimuth = axis("incidence_phi", increasing=False)
    orders = array("orders", (None, 2), "iu")
    if len(np.unique(orders, axis=0)) != len(orders):
        raise ValueError("RCWA result has duplicate diffraction orders")
    specular = np.flatnonzero((orders == 0).all(axis=1))
    if not specular.size:
        raise ValueError("RCWA result orders must include the specular order (0, 0)")
    total = (wavelengths.size, polar.size, azimuth.size)
    d = (*total, len(orders))

    def side(name):
        path = f"diffraction/{name}"
        return RcwaSide(kz=array(f"{path}/kz", d, "c"), theta=array(f"{path}/theta", d),
                        phi=array(f"{path}/phi", d), propagating=array(f"{path}/propagating", d, "b"),
                        jones_sp=array(f"{path}/jones_sp", (*d, 2, 2), "c"),
                        _incidence_phi=azimuth[:, None])

    reflection = side("reflection")
    incoming = reflection.kz[..., specular[0]].real
    if not np.all(np.isfinite(incoming) & (incoming > 0.)):
        raise ValueError("RCWA result diffraction/reflection/kz requires a positive incident wavevector")

    return RcwaResult(
        domain=RcwaDomain(array("domain/l1", (2,)), array("domain/l2", (2,)),
                          array("domain/center", (3,))),
        wavelengths=wavelengths, incidence_theta=polar, incidence_phi=azimuth, z_cuts=cuts,
        layer_thickness=array("layers/thickness", (cuts.size - 1,)),
        orders=orders, R=array("R", (*total, 2)), T=array("T", (*total, 2)),
        _A=array("A", (*total, 2)), R_orders=array("R_orders", (*d, 2)),
        T_orders=array("T_orders", (*d, 2)),
        kx=array("diffraction/kx", d), ky=array("diffraction/ky", d),
        _incident_kz=incoming, _mu_ratio=mu_ratio,
        reflection=reflection, transmission=side("transmission"))
