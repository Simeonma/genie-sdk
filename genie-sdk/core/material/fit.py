'genie.core.material.fit — the fitting engine (pure numpy).'
from __future__ import annotations

import math
from fractions import Fraction

import numpy as np
from numpy.polynomial import polynomial as _npoly
from dataclasses import dataclass

#: Speed of light [m/s] — the one copy (``__init__`` imports it from here).
C0_SI = 299792458.0

_EPSINF_FLOOR = 1.0
#: Levenberg–Marquardt iteration guard (termination only, not a quality knob).
_LM_MAX_ITER = 60
#: Weight on the imaginary equations ("imaginary weight", `PoleFit` field 0x1f8).
#: Lumerical's material default is 1.0 for all shipped materials (`.mdf`, 55/55).
_W_IMAG = 1.0
#: Lumerical material defaults (`.mdf`, 55 entries): tolerance 0.1, pole cap 6; our cap is 10 (the 12-point metals need 9-10 pairs).
#: The search itself starts at **0** (constant model) and only grows when the
#: tolerance is not met, so the cap is a ceiling, not a target.
_TOLERANCE = 0.1
_MAX_COEFFS = 10
#: Random starts per order (fixed seed ⇒ reproducible).
_SEED_COUNT = 4


# ═══════════════════════════════════════════════════════════════════════════
# Model evaluation
# ═══════════════════════════════════════════════════════════════════════════

@dataclass
class DispersionResult:
    'Result of evaluating eps(ω): ω [rad/s]; n/k = real/imaginary parts of sqrt(eps).'
    omega: np.ndarray
    n: np.ndarray
    k: np.ndarray

def _eps(eps_inf, poles, omega):
    s = -1j * np.asarray(omega, dtype=float)
    s2 = s * s
    eps = np.full(s.shape, float(eps_inf), dtype=complex)
    for a0, a1, a2, b0, b1 in poles:
        eps += (a0 + a1 * s + a2 * s2) / (s2 + b1 * s + b0)
    return eps

def evaluate_dispersion(eps_inf, poles, omega):
    'eps(ω) = eps_inf + Σ (a0 + a1·s + a2·s²)/(s² + b1·s + b0), s = −jω.'
    sq = np.sqrt(_eps(eps_inf, poles, omega))
    return DispersionResult(omega=omega, n=sq.real, k=sq.imag)

def pole_from_node(node):
    'A wire-shaped PoleSpec dict → the (a0, a1, a2, b0, b1) 5-tuple.'
    kind = node.get("kind")
    if kind == "lorentz":
        b0 = float(node["omega_0"]) ** 2
        return (float(node["delta_eps"]) * b0, 0.0, 0.0, b0,
                float(node["gamma"]))
    if kind == "drude":
        return (float(node["omega_p"]) ** 2, 0.0, 0.0, 0.0,
                float(node["gamma"]))
    if kind == "rational":
        num = list(node["num"])
        den = list(node["den"])
        return (float(num[0]), float(num[1]), float(num[2]),
                float(den[0]), float(den[1]))
    raise ValueError(
        f"unknown pole kind {kind!r} — expected 'lorentz', 'drude' or "
        f"'rational'")

@dataclass
class ComponentFit:
    "One component's fit result (numeric only — no model, no I/O)."
    eps_inf: float
    poles: list                      # [(a0, a1, a2, b0, b1), ...] SI
    rms: float | None = None         # weighted absolute ε-RMS — the one score
    target_met: bool = True          # False = best order was over tolerance
    gain: Gain | None = None         # whole-axis passivity of THIS fit (exact)

# ═══════════════════════════════════════════════════════════════════════════
# Wire form
# ═══════════════════════════════════════════════════════════════════════════

def pole_to_node(a0, a1, a2, b0, b1):
    'An (a0, a1, a2, b0, b1) SI 5-tuple → a wire-shaped PoleSpec dict.'
    if a1 == 0.0 and a2 == 0.0:
        if b0 == 0.0:
            return {"kind": "drude", "omega_p": float(a0) ** 0.5,
                    "gamma": float(b1)}
        return {"kind": "lorentz", "omega_0": float(b0) ** 0.5,
                "gamma": float(b1),
                "delta_eps": float(a0) / float(b0)}
    return {"kind": "rational",
            "num": [float(a0), float(a1), float(a2)],
            "den": [float(b0), float(b1)]}

# ═══════════════════════════════════════════════════════════════════════════
# Model helpers (denominator / residues / metrics)
# ═══════════════════════════════════════════════════════════════════════════

def _pair_den(s, p):
    return s * s - 2.0 * p.real * s + abs(p) ** 2

def _residues(s, f, pairs, w_im=_W_IMAG):
    'Linear least squares for eps_inf and the residues at fixed pole positions — the random starts.'
    P = len(pairs)
    dens = [_pair_den(s, p) for p in pairs]
    N = s.size
    A = np.zeros((2 * N, 2 * P + 1))
    rhs = np.zeros(2 * N)
    for k in range(P):
        B1 = 1.0 / dens[k]
        Bs = s / dens[k]
        A[:N, 2 * k] = B1.real
        A[:N, 2 * k + 1] = Bs.real
        A[N:, 2 * k] = B1.imag
        A[N:, 2 * k + 1] = Bs.imag
    A[:N, 2 * P] = 1.0                # eps_inf is REAL: no imaginary row entry
    rhs[:N] = f.real
    rhs[N:] = f.imag
    if w_im != 1.0:
        A[N:] *= w_im
        rhs[N:] *= w_im
    x, *_ = np.linalg.lstsq(A, rhs, rcond=None)
    coefs = [(float(x[2 * k]), float(x[2 * k + 1])) for k in range(P)]
    return float(x[2 * P]), coefs

def _weighted_rms(s, f, eps_inf, pairs, coefs, w_im=_W_IMAG):
    model = np.full(s.size, float(eps_inf), dtype=complex)
    for p, (a0, a1) in zip(pairs, coefs):
        model += (a0 + a1 * s) / _pair_den(s, p)
    r = model - f
    w_re = 1.0
    denom = max(w_re, w_im)
    res = np.concatenate([r.real * (w_re / denom), r.imag * (w_im / denom)])
    return float(np.sqrt(np.mean(res ** 2)))

def _norm_sections(sections, s0):
    poles, res = [], []
    for a0, a1, _a2, b0, b1 in sections:
        b0n, b1n = b0 / (s0 * s0), b1 / s0
        half = b1n / 2.0
        disc = max(b0n - half * half, 0.0)
        poles.append(complex(-half, math.sqrt(disc)))
        res.append((a0 / (s0 * s0), a1 / s0))
    return poles, res

def _norm_to_sections(poles, residues, s0):
    out = []
    for p, (a0, a1) in zip(poles, residues):
        pp = p * s0
        out.append((float(a0 * s0 * s0), float(a1 * s0), 0.0,
                    float(abs(pp) ** 2), float(-2.0 * pp.real)))
    return out

# ═══════════════════════════════════════════════════════════════════════════
# The passivity constraint (make_passive)
# ═══════════════════════════════════════════════════════════════════════════
#
# For fixed pole positions N(x) — the polynomial whose sign decides passivity,
# see ``passivity_report`` — is linear in the residues.  In the normalised units
# of the search (s = −i·w, x = w², see ``_polish``)
#     N(x) = sum_k (a0·b1 + a1·(x − b0)) · prod_{j≠k} ((x − b0)² + b1²·x)
# so "passive" is a set of linear rows N(x_i) >= 0 on a small linear solve.
# The points x_i are where N is negative now (``_gain_points``): its lowest
# points are stationary points, i.e. roots of N'.  After every LM step the
# residues are re-solved under those rows (``_linear``) — exact, since they are
# linear — and the LM then only has to move the poles.  Floating point locates
# the points; the exact gate (``_certify``) has the last word and feeds what it
# finds back into the rows.  ``_GAIN_MARGIN`` only keeps roundoff from turning a
# solved equality into a verdict of gain.

_GAIN_MARGIN = 1e-9

def _gain_points(b1, b0, a0, a1):
    'Stationary points of N on x >= 0 (numerical roots of N`, plus x = 0) where N < 0.'
    P = len(b1)
    N = np.zeros(1)
    for k in range(P):
        pr = np.ones(1)
        for j in range(P):
            if j != k:
                pr = np.convolve(pr, [b0[j] ** 2, b1[j] ** 2 - 2.0 * b0[j], 1.0])
        N = np.polyadd(N, np.convolve([a0[k] * b1[k] - a1[k] * b0[k], a1[k]], pr))
    N = np.trim_zeros(N, 'b')
    d = np.trim_zeros(np.arange(1, N.size) * N[1:], 'b')
    if not (np.all(np.isfinite(N)) and np.all(np.isfinite(d))):
        return []
    pts = [0.0]
    if d.size > 1:
        with np.errstate(all='ignore'):
            r = np.roots(d[::-1])
        real = np.isfinite(r) & (abs(r.imag) <= 1e-6 * np.maximum(1.0, abs(r.real)))
        pts += list(r[real & (r.real > 0.0)].real)
    tm = _terms(np.asarray(pts), b1, b0, a0, a1)
    bad = tm.sum(axis=-1) < -1e-12 * np.abs(tm).sum(axis=-1)
    return [float(x) for x in np.asarray(pts)[bad]]

def _terms(x, b1, b0, a0, a1):
    'The P terms of N(x), each with its share of prod D removed, scaled by one common factor.'
    x = np.asarray(x, float)[..., None]
    d = (x - b0) ** 2 + b1 * b1 * x
    d = d / d.max(axis=-1, keepdims=True)
    return (a0 * b1 + a1 * (x - b0)) * np.prod(d, axis=-1)[..., None] / d

def _rows(xs, b1, b0):
    'N(x_i) as linear forms of (a0_0, a1_0, …, eps_inf), one positive scale per row.'
    x = np.asarray(xs, float)[:, None]
    d = (x - b0) ** 2 + b1 * b1 * x
    d = d / d.max(axis=1, keepdims=True)
    pa = np.prod(d, axis=1)[:, None] / d
    out = np.zeros((len(xs), 2 * len(b1) + 1))
    out[:, 0:-1:2] = b1 * pa
    out[:, 1:-1:2] = (x - b0) * pa
    return out

def _solve(K, g):
    'Square solve; the minimum-norm least squares when K is singular or ill-conditioned.'
    try:
        out = np.linalg.solve(K, g)
    except np.linalg.LinAlgError:
        return np.linalg.lstsq(K, g, rcond=None)[0]
    return out if np.all(np.isfinite(out)) else np.linalg.lstsq(K, g, rcond=None)[0]

def _linear(As, bs, b1, b0, pts):
    'Active set: the most violated point joins, a point whose multiplier says so leaves.'
    P = len(b1)
    sig = 1.0 / np.maximum(np.linalg.norm(As, axis=0), 1e-300)
    As = As * sig
    u = _solve(As.T @ As, As.T @ bs)
    ei = np.zeros(2 * P + 1); ei[-1] = 1.0
    inf = np.zeros(2 * P + 1); inf[1:-1:2] = 1.0
    fix = [False, False]          # eps_inf >= 1 and N(inf) >= 0: once violated, they stay rows
    work = []
    cache = {}                                  # N(x) as a linear form, by point

    def _cached_row(q):
        if q not in cache:
            cache[q] = _rows([q], b1, b0)[0]
        return cache[q]

    def kkt(rows, rhs):
        C = np.array(rows) * sig
        m = len(C)                                   # the KKT system, filled in place
        K = np.zeros((2 * P + 1 + m, 2 * P + 1 + m))
        K[:2 * P + 1, :2 * P + 1] = As.T @ As
        K[:2 * P + 1, 2 * P + 1:] = C.T
        K[2 * P + 1:, :2 * P + 1] = C
        return _solve(K, np.concatenate([As.T @ bs, rhs]))

    for _ in range(60):
        v = u * sig
        fix[0] = fix[0] or v[-1] < _EPSINF_FLOOR
        fix[1] = fix[1] or float(np.dot(v[1:-1:2], sig[1:-1:2])) < 0.0
        rows, rhs, act = [], [], []
        if fix[0]:
            rows.append(ei); rhs.append(_EPSINF_FLOOR)
        if fix[1]:
            rows.append(inf); rhs.append(0.0)
        if work:
            R = np.array([_cached_row(q) for q in work])
            S = np.zeros(len(work))
            for k in range(P):
                S += np.abs((v[2 * k] + v[2 * k + 1] * (np.asarray(work) - b0[k]) / b1[k]) * R[:, 2 * k])
            nc = np.linalg.norm(R, axis=1)
            ok = np.isfinite(R).all(axis=1) & np.isfinite(S) & (S > 0.0) & np.isfinite(nc) & (nc > 0.0)
            act = [x for x, o in zip(work, ok) if o]
            rows += list(R[ok] / nc[ok][:, None]); rhs += list(_GAIN_MARGIN * S[ok] / nc[ok])
        if rows:
            sol = kkt(rows, rhs)
            u = sol[:2 * P + 1]
            keep = [i for i, lam in enumerate(sol[2 * P + 1 + sum(fix):]) if lam <= 0.0]
            if len(keep) < len(act):            # a positive multiplier: that point leaves
                work = [act[i] for i in keep]
                continue
        v = u * sig
        tm = _terms(np.asarray(pts), b1, b0, v[0:-1:2], v[1:-1:2])
        val = tm.sum(axis=-1)
        bad = val < -_GAIN_MARGIN * np.abs(tm).sum(axis=-1)
        if not bad.any():
            break
        work.append(float(np.asarray(pts)[bad][np.argmin(val[bad])]))
    v = u * sig
    if v[-1] < _EPSINF_FLOOR or not np.all(np.isfinite(v)):   # the two bounds hold, whatever it took
        rows, rhs = [], []
        if v[-1] < _EPSINF_FLOOR or not np.isfinite(v[-1]):
            rows.append(ei); rhs.append(_EPSINF_FLOOR)
        if float(np.dot(v[1:-1:2], sig[1:-1:2])) < 0.0:
            rows.append(inf); rhs.append(0.0)
        v = kkt(rows, rhs)[:2 * P + 1] * sig if rows else v
    return v

def _weighted(sn, f, b1, b0, w_im):
    'The linear system of the residues: As·(a0_0, a1_0, …, eps_inf) = bs, real rows first, imaginary rows weighted.'
    denom = max(1.0, w_im)
    inv = 1.0 / (sn[:, None] ** 2 + b1 * sn[:, None] + b0)
    A = np.empty((sn.size, 2 * len(b1) + 1), complex)
    A[:, 0:-1:2] = inv
    A[:, 1:-1:2] = sn[:, None] * inv
    A[:, -1] = 1.0
    return (np.vstack([A.real / denom, A.imag * (w_im / denom)]),
            np.concatenate([f.real / denom, f.imag * (w_im / denom)]))

# ═══════════════════════════════════════════════════════════════════════════
# Pole positions: LM
# ═══════════════════════════════════════════════════════════════════════════

def _polish(sn, f, poles, residues, eps_inf, w_im, s0, box, constrained):
    'LM over (eps_inf, residues, pole coordinates), ``eps_inf = 1 + e^y`` and ``p = −e^lr + i·e^lw`` so both hard bounds hold by construction.  ``box`` = (log e^lr floor, log e^lr ceiling, log e^lw ceiling): every pole keeps its resonance frequency and its damping at or below 2× the top frequency of the band, and a damping of at least max(w0, band)/1e7 — a pole the data cannot see the damping of is not allowed to lose it.  With ``constrained`` every step ends with the residues re-solved under the passivity rows (``_linear``), so the search walks inside the feasible region: a step that reduces the gain is accepted while there is gain, a step that reduces the cost once there is none.  Returns (eps_inf, poles, residues, rms).'
    P = len(poles)
    denom = max(1.0, w_im)
    if P == 0:
        return eps_inf, poles, residues, _weighted_rms(sn, f, eps_inf, [], [], w_im)
    a0 = np.array([r[0] for r in residues], dtype=float)
    a1 = np.array([r[1] for r in residues], dtype=float)
    lr = np.log(np.maximum(-np.array([p.real for p in poles], dtype=float), 1e-12))
    lw = np.log(np.maximum(np.array([p.imag for p in poles], dtype=float), 1e-12))
    y = math.log(max(float(eps_inf), _EPSINF_FLOOR + 1e-9) - _EPSINF_FLOOR)
    x = np.concatenate([[y], a0, a1, lr, lw])

    _seen = [None, None]                    # the last z and what it unpacks to

    def unpack(z):
        if _seen[0] is not z:
            _seen[0], _seen[1] = z, _unpack(z)
        return _seen[1]

    def _unpack(z):
        b1 = 2.0 * np.exp(np.clip(z[1 + 2 * P:1 + 3 * P], box[0], box[1]))
        er2, ew2 = (np.exp(2.0 * np.clip(z[1 + 2 * P:1 + 3 * P], box[0], box[1])),
                    np.exp(2.0 * np.clip(z[1 + 3 * P:1 + 4 * P], -30.0, box[2])))
        b0 = er2 + ew2
        den = sn[:, None] ** 2 + b1 * sn[:, None] + b0          # one column per pole
        e_y = math.exp(float(np.clip(z[0], -60.0, 60.0)))
        model = np.full(sn.shape, _EPSINF_FLOOR + e_y, dtype=complex)
        for k in range(P):                                      # summed pole by pole, as always
            model += (z[1 + k] + z[1 + P + k] * sn) / den[:, k]
        return _EPSINF_FLOOR + e_y, e_y, er2, b0, den, model, b1

    def resid(z):
        r = unpack(z)[5] - f
        return np.concatenate([r.real / denom, r.imag * (w_im / denom)])

    def jac(z):
        # columns must match x = [y, residue0_0.., residue1_0.., lr_0.., lw_0..]
        _ei, e_y, er2, b0, den, _model, b1 = unpack(z)
        a0, a1 = z[1:1 + P], z[1 + P:1 + 2 * P]
        dt = den.T                                             # poles by points
        sec = (a0[:, None] + a1[:, None] * sn) / dt
        e_lr = (b1 / 2.0)[:, None]
        g_lr = -(sec / dt) * (2.0 * e_lr * sn + 2.0 * e_lr * e_lr)
        g_lw = -(sec / dt) * (2.0 * (b0[:, None] - e_lr * e_lr))

        def col(g):                                            # real rows, then weighted imaginary rows
            return np.concatenate([g.real / denom, g.imag * (w_im / denom)], axis=1)

        d_y = np.concatenate([np.full(sn.size, e_y / denom), np.zeros(sn.size)])[:, None]
        return np.vstack([d_y.T, col(1.0 / dt), col(sn / dt),
                          col(g_lr), col(g_lw)])       # one row per parameter

    def parts(z):
        _ei, _ey, _er2, b0, _dens, _m, b1 = unpack(z)
        return (b1, b0, z[1:1 + P], z[1 + P:1 + 2 * P],
                [complex(-b1[k] / 2.0, math.sqrt(max(b0[k] - b1[k] ** 2 / 4.0, 0.0)))
                 for k in range(P)])

    def gain(z, pts):
        'The gain at ``pts`` (relative to the size of the terms) and at infinity (sum of a1): 0 = none.'
        b1, b0, a0k, a1k, _p = parts(z)
        out = [float(np.sum(a1k))]
        if pts:
            tm = _terms(np.asarray(pts), b1, b0, a0k, a1k)
            out += list(tm.sum(axis=-1) / np.maximum(np.abs(tm).sum(axis=-1), 1e-300))
        return max(0.0, -min(out))

    def resolve(z, pts):
        'The poles as in z; eps_inf and the residues solved exactly under the rows at ``pts``.'
        b1, b0, _a0, _a1, _p = parts(z)         # read first: the copy is written below
        v = _linear(*_weighted(sn, f, b1, b0, w_im), b1, b0, pts)
        z = z.copy()
        z[0] = math.log(max(float(v[-1]) - _EPSINF_FLOOR, 1e-12))
        z[1:1 + P] = v[0:-1:2]                # the solve interleaves (a0, a1) per pole
        z[1 + P:1 + 2 * P] = v[1:-1:2]
        return z

    if constrained:
        x = resolve(x, [])
    r = resid(x)
    cost = float(r @ r)
    lam = 1e-3
    for _ in range(_LM_MAX_ITER):
        J = jac(x).T
        pts = _gain_points(*parts(x)[:4]) if constrained else []
        viol = gain(x, pts) if constrained else 0.0
        try:
            delta = np.linalg.solve(J.T @ J + lam * np.diag(np.diag(J.T @ J) + 1e-30), -J.T @ r)
        except np.linalg.LinAlgError:
            break
        if not np.all(np.isfinite(delta)):
            lam = min(lam * 10.0, 1e12)
            if lam >= 1e12:
                break
            continue
        if constrained:
            delta = np.clip(delta, -1.0, 1.0)     # at most e in any log coordinate
        try:
            trial = x + delta
            trial[1 + 3 * P:1 + 4 * P] = np.minimum(     # gamma >= w0/1e7, pole by pole
                trial[1 + 3 * P:1 + 4 * P], trial[1 + 2 * P:1 + 3 * P] + 0.5 * math.log(4e14 - 1.0))
            x_new = resolve(trial, pts) if constrained else trial
            r_new = resid(x_new)
            cost_new = float(r_new @ r_new)
        except np.linalg.LinAlgError:
            cost_new = math.inf
        better = (gain(x_new, pts) < viol) if viol > 0.0 else (cost_new < cost)
        if np.isfinite(cost_new) and better:
            x, r, cost = x_new, r_new, cost_new
            lam = max(lam / 3.0, 1e-12)
            if float(delta @ delta) < 1e-24:
                break
        else:
            lam = min(lam * 4.0, 1e12)
            if lam >= 1e12:
                break
    _ei, _ey, _er2, _b0, _dens, _m, b1 = unpack(x)
    poles = [complex(-b1[k] / 2.0, math.sqrt(max(_b0[k] - b1[k] ** 2 / 4.0, 0.0))) for k in range(P)]
    return (float(_ei), poles, list(zip(x[1:1 + P].tolist(), x[1 + P:1 + 2 * P].tolist())),
            math.sqrt(cost / (2.0 * sn.size)))

def _certify(sn, f, poles, res, eps, w_im, s0, found):
    'Poles fixed; the exact gaps feed their samples into the residue solve until the fit is exactly passive.  Returns (eps_inf, residues, gaps).'
    b1 = -2.0 * np.array([p.real for p in poles], dtype=float)
    b0 = np.array([abs(p) ** 2 for p in poles], dtype=float)
    pts = []
    with np.errstate(all='ignore'):
        while found is not None and len(pts) < 24:
            pts += [float(sample) / s0 ** 2 for _lo, _hi, sample in found[4]]
            v = _linear(*_weighted(sn, f, b1, b0, w_im), b1, b0, pts)
            secs = (_norm_to_sections(poles, list(zip(v[0:-1:2], v[1:-1:2])), s0)
                    if np.all(np.isfinite(v)) else None)
            if secs is None or not all(np.isfinite(c).all() for c in secs):
                break                            # ran away: the last good state stands, still not certified
            eps, res = float(v[-1]), list(zip(v[0:-1:2], v[1:-1:2]))
            found = _negative_gaps_of(secs)
    return eps, res, found

def fit_adaptive(wavelengths, n, k, *, tolerance=_TOLERANCE,
                 max_poles=_MAX_COEFFS, w_im=_W_IMAG,
                 make_passive=False):
    "Lumerical's ``PoleFit::fit_auto`` — same knobs, same yardstick.\n\n    One search from 0 poles up: at every order the pole positions are optimised from several starts and the order stops growing as soon as the tolerance is met.  ``make_passive`` adds one thing to the same search — the passivity rows on the residue solve — and the delivered component is then exactly passive on the whole real axis or the report says so (``passivity_report``)."
    if not (tolerance > 0):
        raise ValueError(f"tolerance must be > 0, got {tolerance!r}")
    if int(max_poles) < 1:
        raise ValueError(f"max_poles must be >= 1, got {max_poles!r}")
    wl = np.asarray(wavelengths, dtype=float)
    n = np.asarray(n, dtype=float)
    k = np.asarray(k, dtype=float)
    s = -2j * math.pi * C0_SI / wl
    f = (n + 1j * k) ** 2
    # 2N real equations must cover 2P+1 unknowns → P ≤ N−1
    max_order = int(min(int(max_poles), max(0, wl.size - 1)))
    s0 = float(np.exp(np.mean(np.log(np.abs(s)))))     # the scale of the search
    sn = s / s0
    lo_n, hi_n = float(abs(sn).min()), float(abs(sn).max())
    # w0 = sqrt(e^2lr + e^2lw): each coordinate gets the ceiling over sqrt 2, so w0 itself stays <= 5x
    # lr = log(gamma/2), lw = log(imaginary part): gamma <= 2 x band max, and w0 = sqrt(e^2lr + e^2lw) <= 2 x band max
    box = (math.log(lo_n / 2e7), math.log(hi_n), math.log(hi_n * math.sqrt(3.0)))
    w_mid = math.sqrt(lo_n * hi_n)
    rng = np.random.default_rng(20261113)               # fixed seed ⇒ reproducible

    def _seeds(prev):
        'Starts (eps_inf, poles, residues): random pole positions in [band/3, band·3] with the residues from a linear solve, plus the previous order + one new pole carrying its residues.'
        out = []
        for _ in range(_SEED_COUNT):
            ws = np.exp(rng.uniform(np.log(lo_n / 3.0), np.log(hi_n * 3.0), order))
            pp = [complex(-rng.uniform(0.05, 0.6) * wk, wk) for wk in ws]
            ei, rr = _residues(sn, f, pp, w_im)
            out.append((max(ei, _EPSINF_FLOOR + 1e-9), pp, rr))
        if prev is not None:
            poles_n, res_n = _norm_sections(prev[1], s0)
            for alpha in (0.05, 0.3):
                out.append((max(prev[0], _EPSINF_FLOOR + 1e-9),
                            poles_n + [complex(-alpha * w_mid, w_mid)], res_n + [(0.0, 0.0)]))
        return out

    # order 0: a constant model — exact for a non-dispersive medium, passive (N = 0)
    best = None
    prev = None
    eps0 = float(np.mean(f.real))
    if np.isfinite(eps0):
        rms0 = _weighted_rms(s, f, eps0, [], [], w_im)
        best = ComponentFit(eps_inf=eps0, poles=[], rms=rms0,
                            target_met=rms0 < tolerance, gain=Gain(0.0))
        prev = (eps0, [])       # the constant never ends the search on its own

    for order in range(1, max_order + 1):
        fit = None
        for ei0, start, rr0 in _seeds(prev):
            got = _polish(sn, f, start, rr0, ei0, w_im, s0, box, make_passive)
            eps, poles, res, rms = got[:4]
            if not (np.isfinite(rms) and np.isfinite(eps)
                    and all(np.isfinite([p.real, p.imag]).all() for p in poles)
                    and all(np.isfinite(r) for q in res for r in q)):
                continue                            # a start that ran away is not a candidate
            secs = _norm_to_sections(poles, res, s0)
            if not all(np.isfinite(c).all() for c in secs):
                continue                            # overflowed on the way to SI units
            found = _negative_gaps_of(secs)
            if make_passive and found is not None:     # the exact gate feeds the residue solve
                eps, res, found = _certify(sn, f, poles, res, eps, w_im, s0, found)
                rms = _weighted_rms(sn, f, eps, poles, res, w_im)
            passive = found is None                    # the verdict is exact; the depth is reported once, at the end
            better = (fit is None or (rms < fit.rms if not make_passive else   # off: accuracy only
                                      (passive and not fit.gain.passive)
                                      or (passive == fit.gain.passive and rms < fit.rms)))
            if better:
                fit = ComponentFit(eps_inf=eps, poles=_norm_to_sections(poles, res, s0),
                                   rms=rms, target_met=rms < tolerance,
                                   gain=Gain(0.0) if passive else Gain(-1.0))
        prev = (fit.eps_inf, fit.poles)
        if best is None:
            best = fit
        elif make_passive and fit.gain.passive != best.gain.passive:
            if fit.gain.passive:         # a certified fit is never displaced by an uncertified one
                best = fit
        elif fit.rms < best.rms:
            best = fit
        if fit.rms < tolerance and (fit.gain.passive or not make_passive):
            # Lumerical's order loop stops as soon as the tolerance is met
            # (e180:182, err < 0x220 = 0.1): growing further only refines a
            # fit that already passed.
            break
    if best.gain.depth < 0.0:          # not passive: say where and how deep — once, for the fit delivered
        best.gain = passivity_report(best.eps_inf, best.poles)
    return best

def fit_range_bounds(fit_range):
    "Unpack + validate a fit window (lo < hi) — a reversed window would later surface as the misleading 'Only 0 data points'; block it at the cause and report the …"
    lo, hi = fit_range
    if not lo < hi:
        raise ValueError(
            f"fit_range must satisfy lo < hi [m]; got ({lo!r}, {hi!r}) — "
            "a reversed range selects zero data points (the fit would "
            "otherwise fail later as 'Only 0 data points', far from the "
            "cause)")
    return lo, hi

# ═══════════════════════════════════════════════════════════════════════════
# Passivity — the whole real axis, decided exactly
# ═══════════════════════════════════════════════════════════════════════════
#
# With s = -i w and x = w^2 one scalar component has
#     Im eps(w) = w * N(x) / prod_k D_k(x)
#     M_k(x) = a0 b1 + a1 (x - b0) - a2 b1 x        D_k(x) = (x - b0)^2 + b1^2 x
#     N(x)   = sum_k M_k(x) * prod_{j != k} D_j(x)          (real, degree <= 2P-1)
# Every fitted pole has b1 > 0, so D_k > 0 for x > 0 and Im eps < 0 somewhere
# iff N(x) < 0 for some x >= 0: passive <=> N >= 0 on [0, inf).  That is a
# finite algebraic question and is answered here in exact integer arithmetic —
# no frequency grid, no range knob.  N's coefficients are cleared into a
# primitive integer polynomial; a generalised Sturm sequence counts its
# distinct real roots, float roots only SEED brackets that exact Sturm counts
# then verify (bisection repairs whatever the seeds missed), and N's sign is
# evaluated exactly between consecutive roots.  Floating point only locates
# the deepest point of a gain (a report; the verdict never depends on it).

@dataclass(frozen=True)
class Gain:
    'Where and how deep a fitted component amplifies: min Im eps (<= 0) at omega.'
    depth: float          # 0.0 when passive
    omega: float = 0.0    # rad/s of the minimum; 0.0 when passive

    @property
    def passive(self) -> bool:
        return self.depth >= 0.0

def _ptrim(a):
    a = list(a)
    while len(a) > 1 and a[-1] == 0:
        a.pop()
    return a

def _padd(a, b):
    return _ptrim([(a[i] if i < len(a) else 0) + (b[i] if i < len(b) else 0)
                   for i in range(max(len(a), len(b)))])

def _pmul(a, b):
    out = [Fraction(0)] * (len(a) + len(b) - 1)
    for i, c in enumerate(a):
        for j, d in enumerate(b):
            out[i + j] += c * d
    return _ptrim(out)

def _iprem(a, b):
    'Pseudo-remainder of a modulo b over the integers (ascending coefficients).'
    a = _ptrim(a)
    db = len(b) - 1
    while len(a) - 1 >= db and a != [0]:
        d = len(a) - 1 - db
        lead = a[-1]
        a = [b[-1] * v for v in a]
        for i, coef in enumerate(b):
            a[d + i] -= lead * coef
        a = _ptrim(a)
    return a

def _isturm(p):
    'Generalised Sturm sequence over the integers: V(a) - V(b) counts the DISTINCT real roots in (a, b) for endpoints that are not roots of p.'
    seq = [p, _ptrim([i * c for i, c in enumerate(p)][1:] or [0])]
    while seq[-1] != [0]:
        r = [-v for v in _iprem(seq[-2], seq[-1])]
        if r == [0]:
            break
        g = 0
        for v in r:                     # the primitive part: every sign is kept
            g = math.gcd(g, v)
        seq.append([v // g for v in r] if g > 1 else r)
    return seq

def _isign(p, x):
    'Exact sign of the integer polynomial p at the rational x; None = +infinity.'
    if x is None:
        return 1 if p[-1] > 0 else -1 if p[-1] < 0 else 0
    num, den = x.numerator, x.denominator
    n = len(p) - 1
    acc = 0
    for i, c in enumerate(p):
        if c:
            acc += c * num ** i * den ** (n - i)
    return 1 if acc > 0 else -1 if acc < 0 else 0

def _ivar(seq, x):
    'Sign variations of the Sturm sequence at the rational x; None = +infinity.'
    if x is None:
        signs = [s for s in (1 if p[-1] > 0 else -1 if p[-1] < 0 else 0
                             for p in seq) if s]
    else:
        num, den = x.numerator, x.denominator
        if den & (den - 1):
            raise ValueError('Sturm evaluation points must be dyadic')
        s = (num & -num).bit_length() - 1 if num else 0   # x = mant · 2^s / 2^k
        mant = num >> s
        k = den.bit_length() - 1
        pm = [1]
        for _ in range(len(seq[0]) - 1):
            pm.append(pm[-1] * mant)
        signs = []
        for p in seq:
            n = len(p) - 1
            acc = 0
            for i, c in enumerate(p):
                if c:                            # c · x^i · den^n = c·mant^i·2^(s·i + k(n−i))
                    acc += (c * pm[i]) << (s * i + k * (n - i))
            if acc:
                signs.append(1 if acc > 0 else -1)
    return sum(1 for i in range(1, len(signs)) if signs[i] != signs[i - 1])

def _gain_numerator(poles):
    "N(x) as a primitive INTEGER polynomial (ascending powers): the exact coefficients of Im eps / (w · prod D) with their power-of-two denominators cleared — integer arithmetic is what keeps the Sturm sequence fast."
    Ms, Ds = [], []
    for a0, a1, a2, b0, b1 in poles:
        a0, a1, a2, b0, b1 = (Fraction(v) for v in (a0, a1, a2, b0, b1))
        Ms.append([a0 * b1 - a1 * b0, a1 - a2 * b1])
        Ds.append([b0 * b0, b1 * b1 - 2 * b0, Fraction(1)])
    out = [Fraction(0)]
    for k, M in enumerate(Ms):
        prod = [Fraction(1)]
        for j, D in enumerate(Ds):
            if j != k:
                prod = _pmul(prod, D)
        out = _padd(out, _pmul(M, prod))
    den = 1
    for c in out:
        den = den * c.denominator // math.gcd(den, c.denominator)
    ints = [int(c * den) for c in out]
    g = 0
    for v in ints:
        g = math.gcd(g, v)
    return _ptrim(ints if g <= 1 else [v // g for v in ints])

def _float_roots(Ms, Ds, s0):
    'Positive real roots of N as float seeds (in x = w^2, SI), read off the scaled float copy.'
    N = np.ones(1)
    for k, (c0, c1) in enumerate(Ms):
        prod = np.ones(1)
        for j, (B0, B1) in enumerate(Ds):
            if j != k:
                prod = _npoly.polymul(prod, np.array([B0 * B0, B1 * B1 - 2.0 * B0, 1.0]))
        with np.errstate(all='ignore'):   # a wild iterate may overflow: that is not news
            N = _npoly.polyadd(N, _npoly.polymul(np.array([c0 - c1 * Ds[k][0], c1]), prod))
    N = np.trim_zeros(N, 'b')
    if len(N) < 2 or not np.all(np.isfinite(N)):
        return []                        # a wild iterate: no seed, nothing to guard
    try:
        r = np.roots(N[::-1])
    except np.linalg.LinAlgError:
        return []
    r = r[np.abs(r.imag) <= 1e-6 * np.maximum(1.0, np.abs(r.real))].real
    r = np.sort(r[(r > 0.0) & (r < 1e30)])
    return [float(v) * s0 ** 2 for v in r]

def _bracket_roots(num, seq, seeds):
    'Disjoint rational brackets (lo, hi), one around every distinct root of N on (0, inf).'
    dyad = Fraction(1, 2 ** 20)         # every evaluation point stays dyadic (fast shifts)

    def nonroot(pt):
        while _isign(num, pt) == 0:    # an endpoint that is a root would blur the count
            pt *= 1 + dyad
        return pt

    def midpoint(a, b):
        if b > a * 1024:               # decades apart: split geometrically, not in halves
            e = (a.numerator.bit_length() - a.denominator.bit_length()
                 + b.numerator.bit_length() - b.denominator.bit_length()) // 2
            m = Fraction(2) ** e if e >= 0 else Fraction(1, 2 ** (-e))
            if a < m < b:
                return m
        return (a + b) / 2

    v_inf = _ivar(seq, None)
    out, stack = [], []
    prev, vprev = Fraction(0), _ivar(seq, Fraction(0))
    for r in seeds:                     # the float roots only seed: Sturm verifies each
        lo = nonroot(Fraction(r * (1.0 - 2.0 ** -20)))
        hi = nonroot(Fraction(r * (1.0 + 2.0 ** -20)))
        if hi <= prev:
            continue                    # a near-coincident seed: its neighbour covers it
        v_lo, v_hi = _ivar(seq, lo), _ivar(seq, hi)
        if vprev > v_lo:
            stack.append((prev, lo, vprev, v_lo))    # roots in the gap before
        if v_lo - v_hi == 1:
            out.append((lo, hi))
        elif v_lo > v_hi:
            stack.append((lo, hi, v_lo, v_hi))
        prev, vprev = hi, v_hi
    if vprev > v_inf:                   # roots beyond the last seed
        cauchy = Fraction(2 + max(abs(c) for c in num[:-1]), abs(num[-1]))
        top = Fraction(2) ** (cauchy.numerator.bit_length() - cauchy.denominator.bit_length())
        while top < cauchy:
            top *= 2
        stack.append((prev, top, vprev, _ivar(seq, top)))
    while stack:                        # exact bisection wherever roots are unbracketed
        a, b, va, vb = stack.pop()
        if va - vb <= 0:
            continue
        if va - vb == 1 and (b - a) * 2000 <= a + b:
            out.append((a, b))
            continue
        m = nonroot(midpoint(a, b))
        vm = _ivar(seq, m)
        stack.append((a, m, va, vm))
        stack.append((m, b, vm, vb))
    return sorted(out)

def _negative_gaps(num, brackets):
    'Open gaps of (0, inf) on which N < 0, as (lo, hi, exact sample); hi=None is infinity.'
    gaps, left = [], Fraction(0)
    for lo, hi in brackets:             # the gap before this root
        if lo > left and _isign(num, (left + lo) / 2) < 0:
            gaps.append((left, lo, (left + lo) / 2))
        left = max(left, hi)
    if _isign(num, None) < 0:           # beyond the last root
        gaps.append((left, None, left * 2 if left > 0 else Fraction(1)))
    return gaps

def _scaled_md(poles):
    'Float M_k / D_k in units of the pole scale s0 (x = (w / s0)^2), plus s0.'
    w0 = [math.sqrt(b0) for (_a0, _a1, _a2, b0, _b1) in poles if b0 > 0.0]
    if not w0:
        w0 = [b1 for (_a0, _a1, _a2, _b0, b1) in poles if b1 > 0.0]
    s0 = math.exp(float(np.mean(np.log(w0))))
    Ms, Ds = [], []
    for a0, a1, a2, b0, b1 in poles:
        A0, A1, B0, B1 = a0 / s0 ** 2, a1 / s0, b0 / s0 ** 2, b1 / s0
        # M(x) = B1 (A0 - a2 B0) + (A1 - a2 B1) (x - B0)   [= a0 b1 + a1(x-b0) - a2 b1 x]
        Ms.append((B1 * (A0 - a2 * B0), A1 - a2 * B1))
        Ds.append((B0, B1))                 # D(x) = (x - B0)^2 + B1^2 x
    return Ms, Ds, s0

def _im_eps_scaled(Ms, Ds, x):
    'Im eps(w) / s0 at the scaled x = (w / s0)^2 — the float view of N / prod D.'
    x = np.asarray(x, dtype=float)
    out = np.zeros_like(x)
    for (c0, c1), (B0, B1) in zip(Ms, Ds):  # D in its difference-of-squares form:
        dx = x - B0                         # a 1e-13 damping must not cancel away
        out += (c0 + c1 * dx) / (dx * dx + (B1 * B1) * x)
    return np.sqrt(x) * out

def _exact_im_eps(num, rat, x):
    'Exact |Im eps| at the rational x = w^2: sqrt(x)·|N(x)| / prod D_k(x), as a float (its sign is N`s).'
    nx = Fraction(0)
    for c in reversed(num):
        nx = nx * x + c
    den = Fraction(1)
    for b0, b1 in rat:
        den *= (x - b0) ** 2 + b1 * b1 * x
    R = x * nx * nx / (den * den)             # |Im eps|^2 = n / d
    n, d = R.numerator, R.denominator
    k = max(0, 64 - (n * d).bit_length() // 2)
    return math.isqrt((n * d) << (2 * k)) / (d << k)

def _deepest_gain(Ms, Ds, s0, num, rat, gaps):
    'The deepest point inside the exact negative gaps of N: an exact sample pins each gap below zero, floats only refine it.'
    gr = (math.sqrt(5.0) - 1.0) / 2.0
    best = Gain(0.0)
    for lo, hi, sample in gaps:
        def sc(v):
            try:
                return float(v) / s0 ** 2
            except OverflowError:
                return math.inf
        a = sc(lo)
        b = math.inf if hi is None else sc(hi)
        xs = [sc(sample)]
        if math.isfinite(b):
            xs.extend(np.geomspace(b * 1e-15, b, 2001) if a == 0.0 or b / a > 1e4
                      else np.linspace(a, b, 2001))
        else:
            xs.extend(np.geomspace(a, a * 1e15, 2001) if a > 0.0
                      else np.geomspace(1e-20, 1e20, 2001))
        xs = np.asarray(xs, dtype=float)
        with np.errstate(all='ignore'):
            im = _im_eps_scaled(Ms, Ds, xs)
        im = np.where(np.isfinite(im), im, 0.0)
        j = int(np.argmin(im))
        t0 = math.log(xs[max(j - 1, 0)])
        t1 = math.log(xs[min(j + 1, len(xs) - 1)])
        if t1 > t0:                               # golden-section in log x
            c, d = t1 - gr * (t1 - t0), t0 + gr * (t1 - t0)
            for _ in range(60):
                with np.errstate(all='ignore'):
                    lower = _im_eps_scaled(Ms, Ds, math.exp(c)) < _im_eps_scaled(Ms, Ds, math.exp(d))
                if lower:
                    t1, d = d, c
                    c = d - gr * (d - t0)
                else:
                    t0, c = c, d
                    d = t0 + gr * (t1 - t0)
            xm = math.exp(0.5 * (t0 + t1))
            with np.errstate(all='ignore'):
                vm = _im_eps_scaled(Ms, Ds, xm)
            if np.isfinite(vm) and vm < im[j]:
                im[j], xs[j] = vm, xm
        depth = -max(_exact_im_eps(num, rat, sample), -float(im[j]), 5e-324)
        if depth < best.depth:
            best = Gain(depth, s0 * math.sqrt(xs[j]))
    return best

def _negative_gaps_of(poles):
    'Exact: (Ms, Ds, s0, num, gaps) of one scalar component, ``gaps`` = (lo, hi, sample) of every region where N < 0; None when it is passive.'
    poles = [tuple(float(v) for v in p) for p in poles]
    if not poles:
        return None
    if all(b1 > 0.0
           and Fraction(a0) * Fraction(b1) - Fraction(a1) * Fraction(b0) >= 0
           and Fraction(a1) - Fraction(a2) * Fraction(b1) >= 0
           for a0, a1, a2, b0, b1 in poles):
        # passive by construction: every M_k(x) = (a0·b1 − a1·b0) + (a1 − a2·b1)·x
        # is >= 0 on x >= 0 and every D_k > 0, so N >= 0
        return None
    num = _ptrim(_gain_numerator(poles))
    while len(num) > 1 and num[0] == 0:           # x = 0 (w = 0) carries Im eps = 0
        num.pop(0)
    if all(c >= 0 for c in num):
        return None
    Ms, Ds, s0 = _scaled_md(poles)
    gaps = _negative_gaps(num, _bracket_roots(num, _isturm(num), _float_roots(Ms, Ds, s0)))
    return None if not gaps else (Ms, Ds, s0, num, gaps)

def passivity_report(eps_inf, poles) -> Gain:
    'Whole-axis passivity of one scalar component: N(x) >= 0 for every x >= 0 (exact).'
    found = _negative_gaps_of(poles)
    if found is None:
        return Gain(0.0)
    Ms, Ds, s0, num, gaps = found
    rat = [(Fraction(b0), Fraction(b1))
           for (_a0, _a1, _a2, b0, b1) in (tuple(float(v) for v in p) for p in poles)]
    return _deepest_gain(Ms, Ds, s0, num, rat, gaps)

def coverage_fraction(lo, hi, wl):
    'Fraction of the supplied data rows that the fit window used.'
    wl = np.asarray(wl, dtype=float)
    if wl.size == 0:
        return 0.0
    inside = int(((wl >= lo) & (wl <= hi)).sum())
    return float(inside) / float(wl.size)

# ═══════════════════════════════════════════════════════════════════════════
# Result assembly (pure): numeric → the user dict
# ═══════════════════════════════════════════════════════════════════════════

def scalar_result(fit, w, n_data, k_data, *, coverage):
    'Single-component result assembly (**numeric only** — no node/name).'
    n_data = np.asarray(n_data, dtype=float)
    k_data = np.asarray(k_data, dtype=float)
    gain = fit.gain if fit.gain is not None else Gain(0.0)

    warnings_out: list[str] = []
    if fit.target_met is False:
        warnings_out.append(
            f"tolerance not met: best weighted ε-RMS = {fit.rms:.3g} with "
            f"{len(fit.poles)} pole(s) (of the orders tried) — raise "
            f"max_poles, narrow the band, or accept this fit knowing the "
            f"residual")
    if not gain.passive:
        warnings_out.append(
            f"the fitted model is NOT passive: imag(eps) reaches "
            f"{gain.depth:.3g} at {gain.omega / (2.0 * math.pi) / 1e12:.3g} THz "
            f"— the check covers the whole frequency axis, not only the "
            f"fitted band; a time-domain run would amplify. Turn on "
            f"make_passive or narrow the band")
    if coverage < 1.0:
        warnings_out.append(
            f"the band covers {coverage:.0%} of the supplied data; the fit is "
            f"only meaningful inside it — simulated bands outside are "
            f"unvalidated")

    poles = [pole_to_node(*p) for p in fit.poles]
    quality = {
        "n_points": int(np.size(w)),
        "rms": float(fit.rms),
        "tolerance_met": bool(fit.target_met),
        "passive": bool(gain.passive),
        "coverage": float(coverage),
    }
    return {
        "eps_inf": float(fit.eps_inf),
        "n_poles": len(poles),
        "poles": poles,
        "quality": quality,
        "warnings": warnings_out,
    }
