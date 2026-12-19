"""LP helpers for preventive N-1 security constraints on DC branch flows.

Branch flow descriptors used by the helpers:
- ('lv', fp, fm): modelled branch with forward/reverse LP variable arrays of shape (T,); flow = fp - fm.
- ('ls', th, ia, ib, k): substituted branch; th = angle variable array of shape (N, T), ia/ib = node rows,
  k = susceptance (MW/rad); flow = k * (th[ia] - th[ib]).
"""

import numpy as np


def flow_array(x, desc, T=None):
    """Branch flow time series (length T) from a solved LP vector x for one descriptor."""
    full = slice(None) if T is None else slice(0, T)
    if desc[0] == 'lv':
        _, fp, fm = desc
        fp = np.asarray(fp)[full]
        fm = np.asarray(fm)[full]
        return x[fp] - x[fm]
    if desc[0] == 'ls':
        _, th, ia, ib, k = desc
        th = np.asarray(th)
        return float(k) * (x[th[ia, full]] - x[th[ib, full]])
    raise ValueError(f"unknown branch flow descriptor {desc[0]!r}")


def branch_flows(x, flows, T=None):
    """Dict branch name -> flow array over T hours from a solved LP vector x."""
    return {name: flow_array(x, desc, T) for name, desc in flows.items()}


def _add_flow(lp, row, desc, coef, T):
    """Add coef * flow(desc) over T hours to LP rows `row`."""
    if desc[0] == 'lv':
        _, fp, fm = desc
        fp = np.asarray(fp)[:T]
        fm = np.asarray(fm)[:T]
        lp.a(row, fp, coef)
        lp.a(row, fm, -coef)
    elif desc[0] == 'ls':
        _, th, ia, ib, k = desc
        th = np.asarray(th)
        c = coef * float(k)
        lp.a(row, th[ia, :T], c)
        lp.a(row, th[ib, :T], -c)
    else:
        raise ValueError(f"unknown branch flow descriptor {desc[0]!r}")


def _limit(lim, name, i):
    try:
        return float(lim[name])
    except (KeyError, TypeError):
        return float(lim[i])


def add_pair_rows(lp, flows, pairs, lim_f, lim_r, T, emerg=1.0, min_lodf=1e-4):
    """Add preventive N-1 rows over all T hours for (m, k, lodf) pairs.

    For each pair the post-contingency flow is g(t) = f_m(t) + lodf * f_k(t) and the
    rows enforce -emerg * lim_r[m] <= g(t) <= emerg * lim_f[m].  Pairs with
    |lodf| < min_lodf are skipped.  Returns the number of pairs constrained.
    """
    n = 0
    for m, k, lmk in pairs:
        lmk = float(lmk)
        if abs(lmk) < min_lodf:
            continue
        if m not in flows:
            raise KeyError(f"no flow descriptor for branch {m}")
        if k not in flows:
            raise KeyError(f"no flow descriptor for branch {k}")
        hi = lp.rows((T,), -np.inf, emerg * _limit(lim_f, m, 0))
        _add_flow(lp, hi, flows[m], 1.0, T)
        _add_flow(lp, hi, flows[k], lmk, T)
        lo = lp.rows((T,), -emerg * _limit(lim_r, m, 0), np.inf)
        _add_flow(lp, lo, flows[m], 1.0, T)
        _add_flow(lp, lo, flows[k], lmk, T)
        n += 1
    return n


def _add_corrective_side(lp, row, sens, st, T):
    """Add one corrective injection variable and its headroom rows."""
    d = lp.var((T,), 1e-3, 0.0, np.inf)
    lp.a(row, d, sens)
    dl = np.broadcast_to(st['discharge_limit'], (T,))
    r = lp.rows((T,), -np.inf, dl)
    lp.a(r, d)
    lp.a(r, st['discharge'])
    lp.a(r, st['charge'], -1.0)
    ed = st['discharge_efficiency']
    rhs = np.broadcast_to(-ed * st['min_mwh'], (T,))
    r = lp.rows((T,), -np.inf, rhs)
    lp.a(r, d)
    lp.a(r, st['soc'], -ed)


def add_pair_rows_corrective(lp, flows, pairs, lim_f, lim_r, T, emerg, P, bidx, nidx, mfrom, mto, stores, min_lodf=1e-4, min_sens=0.05):
    """Add corrective N-1 rows over all T hours for (m, k, lodf) pairs.

    For each pair the post-contingency flow is
      g(t) = f_m(t) + lodf * f_k(t) + sum_s S_ms * d_s(t)
    with d_s(t) >= 0 a per-pair storage injection at bus s, bounded by the
    storage unit's discharge headroom and stored energy.  Upper and lower
    constraints use separate d variables; a side with no qualifying storage
    unit falls back to the plain preventive row.  stores are model storage
    dicts.
    """
    n = 0
    for m, k, lmk in pairs:
        lmk = float(lmk)
        if abs(lmk) < min_lodf:
            continue
        if m not in flows:
            raise KeyError(f"no flow descriptor for branch {m}")
        if k not in flows:
            raise KeyError(f"no flow descriptor for branch {k}")
        rowm = bidx[m]
        from_col = nidx[mfrom[m]]
        to_col = nidx[mto[m]]
        hi_st = []
        lo_st = []
        for st in stores:
            bus_col = nidx[st['bus']]
            s_hi = float(P[rowm, bus_col] - P[rowm, from_col])
            if s_hi <= -min_sens:
                hi_st.append((s_hi, st))
            s_lo = float(P[rowm, bus_col] - P[rowm, to_col])
            if s_lo >= min_sens:
                lo_st.append((s_lo, st))
        hi = lp.rows((T,), -np.inf, emerg * _limit(lim_f, m, 0))
        _add_flow(lp, hi, flows[m], 1.0, T)
        _add_flow(lp, hi, flows[k], lmk, T)
        for s, st in hi_st:
            _add_corrective_side(lp, hi, s, st, T)
        lo = lp.rows((T,), -emerg * _limit(lim_r, m, 0), np.inf)
        _add_flow(lp, lo, flows[m], 1.0, T)
        _add_flow(lp, lo, flows[k], lmk, T)
        for s, st in lo_st:
            _add_corrective_side(lp, lo, s, st, T)
        n += 1
    return n


def check_violations(x, flows, n1, T, tol=1.0, emerg=None):
    """Post-contingency violations of a solved LP vector x above tol MW.

    n1 holds mon (monitored names), ctg (outage names), L (LODF matrix len(mon) x len(ctg)),
    lim_f, lim_r and optionally emerg.  Returns [(m, k, max_violation_MW, n_hours_violated)].
    """
    if emerg is None:
        emerg = float(n1.get('emerg', 1.0))
    mon = list(n1['mon'])
    ctg = list(n1['ctg'])
    L = np.asarray(n1['L'], dtype=float)
    lim_f = n1['lim_f']
    lim_r = n1['lim_r']
    vals = {}
    for name in set(mon) | set(ctg):
        if name not in flows:
            raise KeyError(f"no flow descriptor for branch {name}")
        vals[name] = flow_array(x, flows[name], T)
    out = []
    for i, m in enumerate(mon):
        fm = vals[m]
        lf = emerg * _limit(lim_f, m, i)
        lr = emerg * _limit(lim_r, m, i)
        for j, k in enumerate(ctg):
            g = fm + L[i, j] * vals[k]
            viol = np.maximum(np.maximum(g - lf, -g - lr), 0.0)
            maxv = float(viol.max()) if viol.size else 0.0
            if maxv > tol:
                nh = int((viol > tol).sum())
                out.append((m, k, maxv, nh))
    return out
