"""Optional N-1 security constraints: preventive, corrective and validation."""
import json, shutil
from pathlib import Path
import numpy as np, pandas as pd, pytest
import open_pcm as P

SRC = Path(__file__).resolve().parents[1] / 'open_pcm' / 'examples' / 'synthetic_4node'
H = range(24)
quiet = lambda _s: None


def make(tmp_path, cfg=None, validate=True, storage=None):
    """The example at 0.75 x peak load, so there is spare capacity."""
    d = tmp_path / 'case'
    d.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(SRC, d)
    n = pd.read_csv(d / 'nodes.csv')
    n['peak_MW'] *= 0.75
    n.to_csv(d / 'nodes.csv', index=False)
    if cfg:
        c = json.loads((d / 'case.json').read_text(encoding='utf-8'))
        c.update(cfg)
        (d / 'case.json').write_text(json.dumps(c), encoding='utf-8')
    case = P.Case(d, validate=validate)
    if storage is not None:
        case.storage = pd.DataFrame(storage)
    return case


def objective(m):
    return float(np.concatenate(m['lp'].c) @ m['x'])


def n1_dict(case, result):
    cfg = case.cfg.get('n1') or {}
    if cfg.get('mode', 'off') == 'off':
        return None
    mon = cfg.get('monitored', 'all')
    mon = list(case.branches.name) if mon == 'all' else list(mon)
    # Every branch can be a contingency; the final model adds rows only for pairs.
    ctg = list(case.branches.name)
    pairs = sorted(tuple(p) for p in result['n1_binding'].to_numpy())
    return dict(mode=cfg['mode'], mon=mon, ctg=ctg, pairs=pairs,
                emerg=float(cfg.get('emergency_rating', 1.0)))


def final_model(case, result):
    return P.solve(P.build(case, list(H), year=2026, n1=n1_dict(case, result)))


def injections(m):
    """Nodal net injection (generation plus unserved minus load) for every hour."""
    nodes = [int(v) for v in m['nid']]
    x = m['x']
    inj = np.zeros((len(nodes), len(m['hours'])))
    for u, g in m['units']:
        inj[nodes.index(u['bus'])] += x[g]
    inj += x[m['use']]
    if m.get('shed') is not None:
        inj += x[m['shed']]
    return inj - m['L']


def dc_flows(case, inj, drop):
    """Lossless DC branch flows with branch `drop` out."""
    nodes = [int(v) for v in sorted(case.nodes.node)]
    idx = {n: i for i, n in enumerate(nodes)}
    N = len(nodes)
    B = np.zeros((N, N))
    rows = [r for r in case.branches.to_dict('records') if r['name'] != drop]
    for r in rows:
        i, j = idx[int(r['from'])], idx[int(r['to'])]
        y = 1.0 / float(r['x_pu'])
        B[i, i] += y; B[j, j] += y; B[i, j] -= y; B[j, i] -= y
    ref = idx[int(case.cfg['ref_node'])]
    mask = [i for i in range(N) if i != ref]
    theta = np.zeros((N, inj.shape[1]))
    theta[mask] = np.linalg.solve(B[np.ix_(mask, mask)], inj[mask])
    return {r['name']: (theta[idx[int(r['from'])]] - theta[idx[int(r['to'])]]) / float(r['x_pu'])
            for r in rows}


def non_radial(case, drop):
    nodes = [int(v) for v in case.nodes.node]
    left = [r for r in case.branches.to_dict('records') if r['name'] != drop]
    seen, stack = {nodes[0]}, [nodes[0]]
    while stack:
        n = stack.pop()
        for r in left:
            a, b = int(r['from']), int(r['to'])
            if a == n and b not in seen:
                seen.add(b); stack.append(b)
            elif b == n and a not in seen:
                seen.add(a); stack.append(a)
    return len(seen) == len(nodes)


def test_n1_off_matches_baseline(tmp_path):
    plain = make(tmp_path / 'plain')
    off = make(tmp_path / 'off', cfg=dict(n1=dict(mode='off')))
    r1 = P.dispatch(plain, 2026, H, log=quiet)
    r2 = P.dispatch(off, 2026, H, log=quiet)
    assert objective(P.solve(P.build(plain, list(H), year=2026))) == \
           objective(P.solve(P.build(off, list(H), year=2026)))
    assert 'n1' not in r1 and 'n1' not in r2


def test_preventive_n1_removes_overloads(tmp_path):
    # The example at 0.75 x peak load already has an N-1 overload: losing L23
    # pushes L14 to about 162 MVA (limit 100) and L34 to about 165 MVA (limit 150),
    # so no branch MVA needs lowering in this test.
    base = make(tmp_path / 'base')
    case = make(tmp_path / 'n1', cfg=dict(n1=dict(mode='preventive')))
    rb = P.dispatch(base, 2026, H, log=quiet)
    r = P.dispatch(case, 2026, H, log=quiet)
    assert r['n1'].iloc[-1]['violations'] == 0
    m = final_model(case, r)
    assert objective(m) >= objective(P.solve(P.build(base, list(H), year=2026)))
    inj = injections(m)
    lim = case.branches.set_index('name')['MVA']
    mon = list(case.branches.name)
    for k in case.branches.name:
        if not non_radial(case, k):
            continue
        fl = dc_flows(case, inj, k)
        for name, f in fl.items():
            if name == k or name not in mon:
                continue
            assert np.all(np.abs(f) <= float(lim[name]) + 1e-3), (name, k)


def test_corrective_n1_not_more_expensive_than_preventive(tmp_path):
    # With L23 out, L14 carries power from bus 4 to bus 1, so the receiving end
    # of the overloaded branch is bus 1.
    storage = [dict(name='Bat', node=1, mw=100, mwh=400, efficiency=0.9,
                    initial_mwh=200, vom=0.1)]
    prev = make(tmp_path / 'prev', cfg=dict(n1=dict(mode='preventive')), storage=storage)
    corr = make(tmp_path / 'corr', cfg=dict(n1=dict(mode='corrective')), storage=storage)
    rp = P.dispatch(prev, 2026, H, log=quiet)
    rc = P.dispatch(corr, 2026, H, log=quiet)
    assert objective(final_model(corr, rc)) <= objective(final_model(prev, rp)) + 1e-6


def test_n1_validation_rejects_bad_mode(tmp_path):
    c = make(tmp_path, cfg=dict(n1=dict(mode='foo')), validate=False)
    from open_pcm.validate import check_case
    problems = check_case(c)
    assert any('n1' in p for p in problems)


def test_n1_requires_nodal_mode(tmp_path):
    c = make(tmp_path, cfg=dict(n1=dict(mode='preventive')))
    with pytest.raises(ValueError):
        P.dispatch(c, 2026, H, mode='zonal', log=quiet)


def test_full_n1_secures_every_outage(tmp_path):
    lean = make(tmp_path / 'lean', cfg=dict(n1=dict(mode='preventive', contingencies='auto')))
    case = make(tmp_path / 'full', cfg=dict(n1=dict(mode='preventive', contingencies='full')))
    rl = P.dispatch(lean, 2026, H, log=quiet)
    r = P.dispatch(case, 2026, H, log=quiet)
    assert r['n1'].iloc[-1]['violations'] == 0
    m = final_model(case, r)
    assert objective(m) >= objective(final_model(lean, rl)) - 1e-6
    inj = injections(m)
    lim = case.branches.set_index('name')['MVA']
    mon = list(case.branches.name)
    for k in case.branches.name:
        if not non_radial(case, k):
            continue
        fl = dc_flows(case, inj, k)
        for name, f in fl.items():
            if name == k or name not in mon:
                continue
            assert np.all(np.abs(f) <= float(lim[name]) + 1e-3), (name, k)


def test_vectorised_check_matches_loop():
    from open_pcm.run import _n1_violations
    rng = np.random.default_rng(7)
    keep = 12
    names = [f'L{i}' for i in range(9)]
    fl = {n: rng.normal(0, 80, keep) for n in names}
    L = rng.normal(0, 0.6, (len(names), len(names)))
    bidx = {n: i for i, n in enumerate(names)}
    cidx = {n: i for i, n in enumerate(names)}
    lims = {n: float(rng.uniform(50, 150)) for n in names}
    mon = names[:5]
    ctg = names[3:]
    emerg, tol = 1.1, 1.0
    viol = []
    maxv = 0.0
    for m_ in mon:
        fm = fl[m_]; lim = emerg * lims[m_]
        for k_ in ctg:
            if m_ == k_: continue
            g = fm + L[bidx[m_], cidx[k_]] * fl[k_]
            v = np.maximum(np.maximum(g - lim, -g - lim), 0.0)
            mv = float(v.max()) if v.size else 0.0
            if mv > tol:
                viol.append((m_, k_))
                if mv > maxv: maxv = mv
    got_viol, got_maxv = _n1_violations(fl, mon, ctg, L, bidx, cidx, lims, emerg, tol)
    assert got_viol == viol
    assert abs(got_maxv - maxv) < 1e-9


def test_contingencies_validation_accepts_lean_full(tmp_path):
    from open_pcm.validate import check_case
    for val in ('lean', 'full'):
        c = make(tmp_path / val, cfg=dict(n1=dict(mode='preventive', contingencies=val)), validate=False)
        assert not any('contingencies' in p for p in check_case(c))
    c = make(tmp_path / 'some', cfg=dict(n1=dict(mode='preventive', contingencies='some')), validate=False)
    assert any('n1 contingencies' in p for p in check_case(c))
