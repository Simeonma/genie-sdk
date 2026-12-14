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
    qs = [np.array([b0[j] ** 2, b1[j] ** 2 - 2.0 * b0[j], 1.0]) for j in range(P)]
    pref = [np.ones(1)] * P
    for j in range(1, P):
        pref[j] = np.convolve(pref[j - 1], qs[j - 1])
    suff = [np.ones(1)] * P
    for j in range(P - 2, -1, -1):
        suff[j] = np.convolve(suff[j + 1], qs[j + 1])
    N = np.zeros(2 * P)
    for k in range(P):
        pr = suff[0] if k == 0 else pref[P - 1] if k == P - 1 else np.convolve(pref[k], suff[k])
        term = np.convolve(np.array([a0[k] * b1[k] - a1[k] * b0[k], a1[k]]), pr)
        N[:term.size] += term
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

def _linear(As, bs, b1, b0, pts, *, inf_scale=0.0):
    'Active set: the most violated point joins, a point whose multiplier says so leaves.'
    P = len(b1)
    sig = 1.0 / np.maximum(np.linalg.norm(As, axis=0), 1e-300)
    As = As * sig
    G = As.T @ As
    g0 = As.T @ bs
    u = _solve(G, g0)
    ei = np.zeros(2 * P + 1); ei[-1] = 1.0
    inf = np.zeros(2 * P + 1); inf[1:-1:2] = 1.0
    fix = [False, inf_scale > 0.0]     # eps_inf >= 1 and N(inf) >= 0: once violated, they stay rows
    inf_rhs = 0.0
    work = []                          # indices into R_all
    work_set = set()
    seen_states = set()
    if len(pts):
        R_all = _rows(pts, b1, b0)
        nc_all = np.linalg.norm(R_all, axis=1)
        ok_all = np.isfinite(R_all).all(axis=1) & np.isfinite(nc_all) & (nc_all > 0.0)
        R_unit = np.where(ok_all[:, None], R_all / np.where(ok_all, nc_all, 1.0)[:, None], 0.0)
    else:
        R_all = nc_all = ok_all = R_unit = None

    def kkt(rows, rhs):
        C = np.array(rows, dtype=float) * sig
        nr = np.maximum(np.linalg.norm(C, axis=1), 1e-300)
        C = C / nr[:, None]
        r = np.asarray(rhs, dtype=float) / nr
        m = len(C)                                   # the KKT system, filled in place
        K = np.zeros((2 * P + 1 + m, 2 * P + 1 + m))
        K[:2 * P + 1, :2 * P + 1] = G
        K[:2 * P + 1, 2 * P + 1:] = C.T
        K[2 * P + 1:, :2 * P + 1] = C
        return _solve(K, np.concatenate([g0, r]))

    for _ in range(60):
        v = u * sig
        if not np.all(np.isfinite(v)):
            break
        if v[-1] < _EPSINF_FLOOR:
            fix[0] = True
        a1 = v[1:-1:2]
        a1_sum = float(np.sum(a1))
        if (not fix[1] and a1_sum < 0.0) or (fix[1] and inf_rhs == 0.0):
            fix[1] = True
            a1_abs = float(np.sum(np.abs(a1)))
            inf_rhs = max(inf_scale, _GAIN_MARGIN) * max(a1_abs, 1e-12 if inf_scale > 0.0 else 0.0)
        rows, rhs, act = [], [], []
        if fix[0]:
            rows.append(ei); rhs.append(_EPSINF_FLOOR)
        if fix[1]:
            rows.append(inf); rhs.append(inf_rhs)
        if work:
            idx = np.asarray(work, dtype=int)
            Rw = R_all[idx]
            tm_w = v[0:-1:2] * Rw[:, 0:-1:2] + v[1:-1:2] * Rw[:, 1:-1:2]
            S = np.abs(tm_w).sum(axis=1)
            ok = ok_all[idx] & np.isfinite(S) & (S > 0.0)
            act = [i for i, o in zip(work, ok) if o]
            if act:
                aidx = np.asarray(act, dtype=int)
                rows += list(R_unit[aidx])
                rhs += list(_GAIN_MARGIN * S[ok] / nc_all[aidx])
        state = (fix[0], fix[1], frozenset(act))
        seen_states.add(state)
        if rows:
            sol = kkt(rows, rhs)
            u = sol[:2 * P + 1]
            keep = [i for i, lam in enumerate(sol[2 * P + 1 + sum(fix):]) if lam <= 0.0]
            if len(keep) < len(act):            # a positive multiplier: that point leaves
                nxt_work = [act[i] for i in keep]
                if (fix[0], fix[1], frozenset(nxt_work)) not in seen_states:
                    work = nxt_work
                    work_set = set(work)
                    continue
        v = u * sig
        if not np.all(np.isfinite(v)):
            break
        a1_new = v[1:-1:2]
        if (not fix[0] and v[-1] < _EPSINF_FLOOR) or (not fix[1] and float(np.sum(a1_new)) < 0.0):
            continue
        if R_all is None:
            break
        tm = v[0:-1:2] * R_all[:, 0:-1:2] + a1_new * R_all[:, 1:-1:2]
        val = tm.sum(axis=1)
        bad = val < -_GAIN_MARGIN * np.abs(tm).sum(axis=1)
        if not bad.any():
            break
        bad_idx = np.flatnonzero(bad)
        nxt = int(bad_idx[np.argmin(val[bad_idx])])
        if nxt in work_set or (fix[0], fix[1], frozenset(work) | {nxt}) in seen_states:
            break
        work.append(nxt)
        work_set.add(nxt)
    v = u * sig
    if (v[-1] < _EPSINF_FLOOR or float(np.sum(v[1:-1:2])) < 0.0
            or not np.all(np.isfinite(v))):   # the two bounds hold, whatever it took
        rows, rhs = [], []
        if fix[0] or v[-1] < _EPSINF_FLOOR or not np.isfinite(v[-1]):
            rows.append(ei); rhs.append(_EPSINF_FLOOR)
        if fix[1] or float(np.sum(v[1:-1:2])) < 0.0 or not np.all(np.isfinite(v[1:-1:2])):
            rows.append(inf); rhs.append(inf_rhs if np.isfinite(inf_rhs) else 0.0)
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
    dirty = True
    for _ in range(_LM_MAX_ITER):
        if dirty:
            J = jac(x).T
            JTJ = J.T @ J
            diag_JTJ = np.diag(JTJ) + 1e-30
            JTr = J.T @ r
            pts = _gain_points(*parts(x)[:4]) if constrained else []
            viol = gain(x, pts) if constrained else 0.0
            dirty = False
        try:
            delta = np.linalg.solve(JTJ + lam * np.diag(diag_JTJ), -JTr)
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
            dirty = True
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

def _float_passify(As, bs, b1, b0, eps, res, pts, *, inf_scale=0.0, force=False, max_iter=15):
    'Fixed poles: fast float cutting-plane pass before exact Sturm certification.  Returns (eps_inf, residues, float_clean).'
    a0 = np.array([r[0] for r in res], dtype=float)
    a1 = np.array([r[1] for r in res], dtype=float)
    v = np.empty(2 * len(b1) + 1, dtype=float)
    v[0:-1:2], v[1:-1:2], v[-1] = a0, a1, float(eps)
    seen = set(pts)
    with np.errstate(all='ignore'):
        gpts = _gain_points(b1, b0, a0, a1)
        if not force and not gpts and eps >= _EPSINF_FLOOR and float(np.sum(a1)) >= 0.0 and inf_scale == 0.0:
            return eps, res, True
        for q in gpts:
            if q not in seen and len(pts) < 48:
                seen.add(q); pts.append(q)
        for _ in range(max_iter):
            v_new = _linear(As, bs, b1, b0, pts, inf_scale=inf_scale)
            if not np.all(np.isfinite(v_new)):
                return eps, res, False
            a0n, a1n = v_new[0:-1:2], v_new[1:-1:2]
            eps_n = float(v_new[-1])
            res_n = list(zip(a0n.tolist(), a1n.tolist()))
            gpts = _gain_points(b1, b0, a0n, a1n)
            clean = (not gpts and eps_n >= _EPSINF_FLOOR - 1e-12
                     and float(np.sum(a1n)) >= 0.0)
            if clean:
                return eps_n, res_n, True
            added = False
            for q in gpts:
                if q not in seen and len(pts) < 48:
                    seen.add(q); pts.append(q); added = True
            same = np.allclose(v_new, v, rtol=1e-13, atol=1e-13)
            v, eps, res = v_new, eps_n, res_n
            if not added or same:
                break
    return eps, res, False

def _certify(sn, f, poles, res, eps, w_im, s0, pts):
    'Poles fixed; exact Sturm verifies passivity and feeds missed gaps back into the float cutting-plane solve.  Returns (eps_inf, residues, gaps).'
    b1 = -2.0 * np.array([p.real for p in poles], dtype=float)
    b0 = np.array([abs(p) ** 2 for p in poles], dtype=float)
    As, bs = _weighted(sn, f, b1, b0, w_im)
    pts = list(pts)
    seen = set(pts)
    inf_scale = 0.0
    secs = _norm_to_sections(poles, res, s0)
    if not all(np.isfinite(c).all() for c in secs):
        return eps, res, (None, None, None, None, [])
    found = _negative_gaps_of(secs)
    with np.errstate(all='ignore'):
        for _ in range(8):
            if found is None:
                break
            prev_eps, prev_res = eps, res
            prev_inf = inf_scale
            added = False
            for _lo, hi, sample in found[4]:
                if hi is None:
                    inf_scale = min(max(inf_scale * 10.0, _GAIN_MARGIN * 10.0), 1e-2)
                try:
                    q = float(sample) / (s0 * s0)
                except OverflowError:
                    continue
                if hi is None and q >= 1e8:
                    continue
                if math.isfinite(q) and q not in seen and len(pts) < 48:
                    seen.add(q); pts.append(q); added = True
            if not added and inf_scale == prev_inf:
                break
            eps_n, res_n, _clean = _float_passify(
                As, bs, b1, b0, eps, res, pts, inf_scale=inf_scale, force=True)
            secs = _norm_to_sections(poles, res_n, s0)
            if not (np.isfinite(eps_n) and all(np.isfinite(c).all() for c in secs)):
                break
            same = (abs(eps_n - prev_eps) <= 1e-13 * max(1.0, abs(prev_eps))
                    and all(abs(a[0] - b[0]) <= 1e-13 * max(1.0, abs(b[0]))
                            and abs(a[1] - b[1]) <= 1e-13 * max(1.0, abs(b[1]))
                            for a, b in zip(res_n, prev_res)))
            eps, res = eps_n, res_n
            if same:
                break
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
        if not make_passive:
            for ei0, start, rr0 in _seeds(prev):
                got = _polish(sn, f, start, rr0, ei0, w_im, s0, box, False)
                eps, poles, res, rms = got[:4]
                if not (np.isfinite(rms) and np.isfinite(eps)
                        and all(np.isfinite([p.real, p.imag]).all() for p in poles)
                        and all(np.isfinite(r) for q in res for r in q)):
                    continue
                secs = _norm_to_sections(poles, res, s0)
                if not all(np.isfinite(c).all() for c in secs):
                    continue
                if fit is None or rms < fit.rms:
                    fit = ComponentFit(eps_inf=eps, poles=secs, rms=rms,
                                       target_met=rms < tolerance, gain=None)
        else:
            cands = []
            for ei0, start, rr0 in _seeds(prev):
                got = _polish(sn, f, start, rr0, ei0, w_im, s0, box, True)
                eps, poles, res, rms = got[:4]
                if not (np.isfinite(rms) and np.isfinite(eps)
                        and all(np.isfinite([p.real, p.imag]).all() for p in poles)
                        and all(np.isfinite(r) for q in res for r in q)):
                    continue
                b1 = -2.0 * np.array([p.real for p in poles], dtype=float)
                b0 = np.array([abs(p) ** 2 for p in poles], dtype=float)
                As, bs = _weighted(sn, f, b1, b0, w_im)
                pts = []
                eps_p, res_p, float_clean = _float_passify(As, bs, b1, b0, eps, res, pts)
                secs_p = _norm_to_sections(poles, res_p, s0)
                if np.isfinite(eps_p) and all(np.isfinite(c).all() for c in secs_p):
                    eps, res, secs = eps_p, res_p, secs_p
                    rms = _weighted_rms(sn, f, eps, poles, res, w_im)
                else:
                    secs = _norm_to_sections(poles, res, s0)
                    if not all(np.isfinite(c).all() for c in secs):
                        continue
                    float_clean = False
                if not np.isfinite(rms):
                    continue
                cands.append((rms, float_clean, eps, poles, res, pts))
            cands.sort(key=lambda c: (not c[1], c[0]))
            for rms_f, fc, eps, poles, res, pts in cands:
                if fit is not None and fit.gain.passive and rms_f >= fit.rms:
                    break
                if not fc:
                    b1 = -2.0 * np.array([p.real for p in poles], dtype=float)
                    b0 = np.array([abs(p) ** 2 for p in poles], dtype=float)
                    a0 = np.array([r[0] for r in res], dtype=float)
                    a1 = np.array([r[1] for r in res], dtype=float)
                    gpts = _gain_points(b1, b0, a0, a1)
                    rel_neg = 0.0
                    if gpts:
                        tm = _terms(np.asarray(gpts), b1, b0, a0, a1)
                        rel_neg = float(np.min(tm.sum(axis=-1) / np.maximum(np.abs(tm).sum(axis=-1), 1e-300)))
                    a1_abs = float(np.sum(np.abs(a1)))
                    inf_bad = a1_abs > 0.0 and float(np.sum(a1)) < -1e-6 * a1_abs
                    if rel_neg < -1e-6 or inf_bad or eps < _EPSINF_FLOOR - 1e-9:
                        secs = _norm_to_sections(poles, res, s0)
                        if fit is None and all(np.isfinite(c).all() for c in secs):
                            fit = ComponentFit(eps_inf=eps, poles=secs, rms=rms_f,
                                               target_met=rms_f < tolerance, gain=Gain(-1.0))
                        continue
                eps_c, res_c, found = _certify(sn, f, poles, res, eps, w_im, s0, pts)
                secs = _norm_to_sections(poles, res_c, s0)
                if not (np.isfinite(eps_c) and all(np.isfinite(c).all() for c in secs)):
                    continue
                rms_c = _weighted_rms(sn, f, eps_c, poles, res_c, w_im)
                if not np.isfinite(rms_c):
                    continue
                passive = found is None
                better = (fit is None
                          or (passive and not fit.gain.passive)
                          or (passive == fit.gain.passive and rms_c < fit.rms))
                if better:
                    fit = ComponentFit(eps_inf=eps_c, poles=secs, rms=rms_c,
                                       target_met=rms_c < tolerance,
                                       gain=Gain(0.0) if passive else Gain(-1.0))
        if fit is None:
            continue
        prev = (fit.eps_inf, fit.poles)
        if best is None:
            best = fit
        elif make_passive and fit.gain.passive != best.gain.passive:
            if fit.gain.passive:         # a certified fit is never displaced by an uncertified one
                best = fit
        elif fit.rms < best.rms:
            best = fit
        if fit.rms < tolerance and (not make_passive or fit.gain.passive):
            # Lumerical's order loop stops as soon as the tolerance is met
            # (e180:182, err < 0x220 = 0.1): growing further only refines a
            # fit that already passed.
            break
    if best.gain is None or best.gain.depth < 0.0:   # exact whole-axis report — once, for the fit delivered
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
    'Sign-preserving pseudo-remainder of a modulo b over the integers (ascending coefficients).'
    a = _ptrim(a)
    db = len(b) - 1
    lb = b[-1]
    alb = abs(lb)
    neg = lb < 0
    while len(a) - 1 >= db and a != [0]:
        d = len(a) - 1 - db
        lead = -a[-1] if neg else a[-1]
        a = [alb * v for v in a]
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
        g = math.gcd(*r)                # the primitive part: every sign is kept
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
    if vprev == v_inf:
        return []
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
