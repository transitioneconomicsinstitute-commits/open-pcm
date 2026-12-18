"""DC power-flow sensitivities (PTDF, LODF) and graph bridges.

Conventions: branch (name, frm, to, x) has series reactance x in pu (> 0) and
susceptance b = 1/x.  The DC flow on a branch is positive from frm to to.
Node columns of the PTDF are ordered by sorted node id; use the returned
``nidx`` mapping to look up a column.
"""

from collections import deque

import numpy as np
from scipy.sparse import csc_matrix
from scipy.sparse.linalg import splu


def _check_branches(branches):
    names = set()
    for br in branches:
        name, frm, to, x = br
        if name in names:
            raise ValueError(f"duplicate branch name: {name}")
        names.add(name)
        if not (x > 0) or not np.isfinite(x):
            raise ValueError(f"branch {name} has invalid reactance {x}")
    return names


def ptdf(nodes, branches, ref):
    """Return (P, bidx, nidx) DC PTDF matrix.

    P[l, i] is the flow on branch l per 1 MW injected at node i and withdrawn
    at the reference node ``ref``.  Raises ValueError if the network is not
    connected.
    """
    nodes = list(nodes)
    if ref not in nodes:
        raise ValueError(f"reference node {ref} not in nodes")
    if len(set(nodes)) != len(nodes):
        raise ValueError("duplicate node ids")
    _check_branches(branches)

    order = sorted(nodes)
    nidx = {n: i for i, n in enumerate(order)}
    bidx = {br[0]: l for l, br in enumerate(branches)}
    n = len(order)

    for name, frm, to, x in branches:
        if frm not in nidx:
            raise ValueError(f"branch {name} has unknown node {frm}")
        if to not in nidx:
            raise ValueError(f"branch {name} has unknown node {to}")

    # Connectivity check.
    adj = {v: [] for v in order}
    for name, frm, to, x in branches:
        adj[frm].append(to)
        adj[to].append(frm)
    seen = {ref}
    dq = deque([ref])
    while dq:
        v = dq.popleft()
        for u in adj[v]:
            if u not in seen:
                seen.add(u)
                dq.append(u)
    if len(seen) != n:
        missing = sorted(set(order) - seen)[0]
        raise ValueError(
            f"network is not connected: node {missing} is not reachable from ref {ref}"
        )

    # Reduced incidence and susceptance matrix.
    nonref = [v for v in order if v != ref]
    redpos = {v: i for i, v in enumerate(nonref)}
    nr = n - 1
    m = len(branches)

    rows, cols, vals = [], [], []
    for l, (name, frm, to, x) in enumerate(branches):
        b = 1.0 / x
        for a, c in ((frm, frm), (frm, to), (to, frm), (to, to)):
            if a == ref or c == ref:
                continue
            rows.append(redpos[a])
            cols.append(redpos[c])
            vals.append(b if a == c else -b)
    Bred = csc_matrix((vals, (rows, cols)), shape=(nr, nr))
    lu = splu(Bred)
    # Solve B_red * Theta = I; column j is theta for injection at nonref[j].
    Theta = lu.solve(np.eye(nr))

    # Branch flows: flow_l = b_l * (theta_frm - theta_to).
    bf_rows, bf_cols, bf_vals = [], [], []
    bvec = np.empty(m)
    for l, (name, frm, to, x) in enumerate(branches):
        b = 1.0 / x
        bvec[l] = b
        if frm != ref:
            bf_rows.append(l)
            bf_cols.append(redpos[frm])
            bf_vals.append(b)
        if to != ref:
            bf_rows.append(l)
            bf_cols.append(redpos[to])
            bf_vals.append(-b)
    Bf = csc_matrix((bf_vals, (bf_rows, bf_cols)), shape=(m, nr))
    P_red = Bf @ Theta

    P = np.zeros((m, n))
    P[:, [nidx[v] for v in nonref]] = P_red
    return P, bidx, nidx


def bridges(nodes, branches):
    """Return the set of branch names whose removal disconnects the network.

    Parallel branches are treated as a multigraph and are not bridges.
    Iterative Tarjan low-link algorithm (no recursion).
    """
    adj = {v: [] for v in nodes}
    edge_names = []
    for idx, br in enumerate(branches):
        name, frm, to, x = br
        edge_names.append(name)
        adj.setdefault(frm, []).append((idx, to))
        adj.setdefault(to, []).append((idx, frm))

    disc = {}
    low = {}
    parent = {}
    parent_edge = {}
    timer = 0
    result = set()

    for root in adj:
        if root in disc:
            continue
        disc[root] = low[root] = timer
        timer += 1
        parent[root] = None
        parent_edge[root] = None
        stack = [(root, 0)]
        while stack:
            v, i = stack[-1]
            if i < len(adj[v]):
                e, u = adj[v][i]
                stack[-1] = (v, i + 1)
                if e == parent_edge[v]:
                    continue
                if u not in disc:
                    parent[u] = v
                    parent_edge[u] = e
                    disc[u] = low[u] = timer
                    timer += 1
                    stack.append((u, 0))
                else:
                    if disc[u] < low[v]:
                        low[v] = disc[u]
            else:
                stack.pop()
                p = parent[v]
                if p is not None:
                    if low[v] > disc[p]:
                        result.add(edge_names[parent_edge[v]])
                    if low[v] < low[p]:
                        low[p] = low[v]
    return result


def lodf(P, bidx, branches, outages, nidx=None):
    """Return LODF matrix L of shape (n_branches, len(outages)).

    L[m, j] is the line outage distribution factor for flow on m due to the
    outage of ``outages[j]``; post-outage flow is f_m + L[m, j] * f_k.
    """
    P = np.asarray(P, dtype=float)
    br_by_name = {br[0]: br for br in branches}
    if nidx is None:
        all_nodes = set()
        for name, frm, to, x in branches:
            all_nodes.add(frm)
            all_nodes.add(to)
        order = sorted(all_nodes)
        if len(order) != P.shape[1]:
            raise ValueError(
                "cannot infer node ordering from branches; pass nidx explicitly"
            )
        nidx = {v: i for i, v in enumerate(order)}

    L = np.zeros((P.shape[0], len(outages)))
    for j, k in enumerate(outages):
        if k not in bidx or k not in br_by_name:
            raise ValueError(f"unknown outage branch {k}")
        row_k = bidx[k]
        _, frm, to, _ = br_by_name[k]
        col_f = P[:, nidx[frm]]
        col_t = P[:, nidx[to]]
        ptdf_k = col_f - col_t  # PTDF_{m,k} for all m
        denom = 1.0 - ptdf_k[row_k]
        if denom < 1e-6:
            raise ValueError(f"branch {k} is a bridge (1 - PTDF_kk = {denom:.3g})")
        L[:, j] = ptdf_k / denom
        L[row_k, j] = -1.0
    return L
