import numpy as np
import pytest

from open_pcm.n1_sens import ptdf, bridges, lodf



# 5-node, 7-branch network: parallel pair C/D (1-3), radial G (3-5).
NODES = ["1", "2", "3", "4", "5"]
BRANCHES = [
    ("A", "1", "2", 0.10),
    ("B", "2", "3", 0.20),
    ("C", "1", "3", 0.15),
    ("D", "1", "3", 0.25),
    ("E", "3", "4", 0.10),
    ("F", "4", "1", 0.30),
    ("G", "3", "5", 0.20),
]
REF = "1"
RADIAL = "G"


def direct_flow(nodes, branches, ref, p):
    """Solve B theta = p directly (dense) and return branch flows."""
    idx = {n: i for i, n in enumerate(nodes)}
    n = len(nodes)
    B = np.zeros((n, n))
    for name, frm, to, x in branches:
        b = 1.0 / x
        f, t = idx[frm], idx[to]
        B[f, f] += b
        B[t, t] += b
        B[f, t] -= b
        B[t, f] -= b
    keep = [i for i, v in enumerate(nodes) if v != ref]
    theta = np.zeros(n)
    theta[keep] = np.linalg.solve(B[np.ix_(keep, keep)], p[keep])
    return np.array(
        [(1.0 / x) * (theta[idx[f]] - theta[idx[t]]) for _, f, t, x in branches]
    )


def random_balanced(nodes, ref, rng):
    p = rng.normal(size=len(nodes))
    p[nodes.index(ref)] = 0.0
    p[nodes.index(ref)] = -p.sum()
    return p


def test_ptdf_matches_direct():
    P, bidx, nidx = ptdf(NODES, BRANCHES, REF)
    assert P.shape == (len(BRANCHES), len(NODES))
    assert np.all(P[:, nidx[REF]] == 0.0)
    rng = np.random.default_rng(42)
    for _ in range(3):
        p = random_balanced(NODES, REF, rng)
        flows = direct_flow(NODES, BRANCHES, REF, p)
        assert np.max(np.abs(P @ p - flows)) < 1e-9


def test_lodf_matches_direct_outage():
    P, bidx, nidx = ptdf(NODES, BRANCHES, REF)
    br = bridges(NODES, BRANCHES)
    outage_names = [name for name, *_ in BRANCHES if name not in br]
    L = lodf(P, bidx, BRANCHES, outage_names)
    rng = np.random.default_rng(7)
    p = random_balanced(NODES, REF, rng)
    f = direct_flow(NODES, BRANCHES, REF, p)
    for j, k in enumerate(outage_names):
        kept = [b for b in BRANCHES if b[0] != k]
        f_post = direct_flow(NODES, kept, REF, p)
        for m, (name, *_rest) in enumerate(BRANCHES):
            if name == k:
                continue
            pred = f[m] + L[m, j] * f[bidx[k]]
            kept_row = [b[0] for b in kept].index(name)
            assert abs(pred - f_post[kept_row]) < 1e-8


def test_bridges_exact():
    br = bridges(NODES, BRANCHES)
    assert br == {RADIAL}


def test_lodf_on_bridge_raises():
    P, bidx, nidx = ptdf(NODES, BRANCHES, REF)
    with pytest.raises(ValueError, match=RADIAL):
        lodf(P, bidx, BRANCHES, [RADIAL])
