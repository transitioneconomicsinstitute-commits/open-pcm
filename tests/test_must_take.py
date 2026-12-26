"""No free disposal of energy: must-take surplus, curtailment, two-way flow and losses carried in demand."""
import json, warnings
import numpy as np, pandas as pd, pytest
import open_pcm as P
from open_pcm import model as M

quiet = lambda _s: None
T = 6
LINES = [dict(name='L12', a=1, b=2, MVA=500), dict(name='L13', a=1, b=3, MVA=500), dict(name='L23', a=2, b=3, MVA=20)]

def make(tmp_path, load, gens, lines=LINES, loss=0., cfg=None, profiles=None, validate=True, **tables):
    """A small case. load is bus -> MW, flat over the year. The first bus is the reference."""
    d = tmp_path / 'case'; d.mkdir()
    (d / 'case.json').write_text(json.dumps(dict(base_year=2026, voll_usd_mwh=1000, ref_node=1, **(cfg or {}))), encoding='utf-8')
    pd.DataFrame([dict(node=n, name=f'B{n}', zone='A' if n < 3 else 'B', peak_MW=v) for n, v in load.items()]).to_csv(d / 'nodes.csv', index=False)
    pd.DataFrame([dict(name=r['name'], **{'from': r['a'], 'to': r['b']}, MVA=r['MVA'], x_pu=.1, loss_pct=r.get('loss', loss)) for r in lines]).to_csv(d / 'branches.csv', index=False)
    pd.DataFrame([dict(dict(heat_rate=0, fuel_usd_mmbtu=0, profile=''), **g) for g in gens]).to_csv(d / 'generators.csv', index=False)
    pd.DataFrame(dict(dict(load=np.ones(8760), full=np.ones(8760)), **(profiles or {}))).to_csv(d / 'profiles.csv', index=False)
    for name, rows in tables.items(): pd.DataFrame(rows).to_csv(d / f'{name}.csv', index=False)
    return P.Case(d, validate=validate)

def solved(case, **kw):
    m = M.solve(M.build(case, range(T), **kw)); assert m['status'] == 'Optimal'
    return m

def disposal(m):
    """MW disposed of at each bus and hour."""
    return m['x'][m['dump']] if m['dump'] is not None else np.zeros((len(m['nid']), len(m['hours'])))

def imbalance(m, inj=0.):
    """Largest energy imbalance at any bus and hour, from the solution rather than the matrix."""
    x = m['x']; at = {int(b): i for i, b in enumerate(m['nid'])}
    net = x[m['use']] - m['L'] - disposal(m) + inj
    for u, g in m['units']: net[at[u['bus']]] += x[g]
    for s in m['stores']: net[at[s['bus']]] += x[s['discharge']] - x[s['charge']]
    for t in m['interchange']: net[at[t['bus']]] += x[t['imp']] - x[t['exp']]
    for l in m['lines']:
        f, r, k = x[l[4]], x[l[5]], 1 - l[8]
        net[at[l[0]]] += k * r - f; net[at[l[1]]] += k * f - r
    return np.abs(net).max()

CHEAP = dict(name='Cheap', node=1, type='thermal', mw=1000, vom=1)
def meshed(tmp_path, **cfg):
    """Serving bus 3 overloads L23 unless energy is thrown away at bus 2, which has no plant."""
    return make(tmp_path, {1: 0, 2: 0, 3: 100}, [CHEAP], cfg=dict(spill_usd_mwh=0, **cfg))

def test_no_disposal_at_a_bus_without_a_plant(tmp_path):
    m = solved(meshed(tmp_path))
    assert disposal(m).max() == pytest.approx(0, abs=1e-6)
    assert m['x'][m['use']][2] == pytest.approx(np.full(T, 40), abs=1e-4)   # L23 carries a third of the transfer
    assert imbalance(m) < 1e-5

@pytest.mark.parametrize('mode', ['nodal', 'zonal', 'zonal-nodal'])
def test_every_mode_reports_the_disposal_it_allows(tmp_path, mode):
    must = dict(name='Must', node=1, type='thermal', mw=80, min_mw=80, must_run=True, vom=1)
    c = make(tmp_path, {1: 10, 2: 0, 3: 30}, [must], cfg=dict(spill_usd_mwh=5))
    r = P.dispatch(c, 2026, range(T), log=quiet, mode=mode)
    assert r['use'].must_take_surplus_MWh.sum() == pytest.approx(40 * T, rel=1e-5)
    assert r['use'].must_take_MWh.sum() == pytest.approx(80 * T)
    assert [v for v in r['must_take_surplus'].columns if v != 'hour'] == (['A'] if mode == 'zonal' else [1])
    if mode == 'zonal-nodal': assert r['imbalance'].penalty_usd.sum() == pytest.approx(5 * 40 * T, rel=1e-5)

def test_n1_and_blocks_have_no_free_disposal(tmp_path):
    c = meshed(tmp_path, n1=dict(mode='preventive', contingencies='all'))
    with pytest.warns(RuntimeWarning, match='spill_usd_mwh is 0'):
        r = P.dispatch(c, 2026, range(T), log=quiet, blocks=3)
    assert r['use'].must_take_surplus_MWh.sum() == 0
    assert r['use'].set_index('node').unserved_MWh[3] >= 40 * T - 1e-3   # N-1 is at least as tight

def test_must_take_surplus_stays_at_its_bus_and_within_its_limit(tmp_path):
    # Bus 1 must run 50 MW and can export 10. Bus 2 has a flexible plant and may not dispose of anything.
    gens = [dict(name='Must', node=1, type='thermal', mw=100, min_mw=50, must_run=True, vom=1), dict(name='Flex', node=2, type='thermal', mw=100, vom=20)]
    c = make(tmp_path, {1: 5, 2: 40}, gens, lines=[dict(name='L', a=1, b=2, MVA=10)])
    m = solved(c); d = disposal(m)
    assert d[0] == pytest.approx(np.full(T, 35), abs=1e-4) and d[1].max() == pytest.approx(0, abs=1e-6)
    assert (d <= m['must_take'] + 1e-6).all() and imbalance(m) < 1e-5
    r = M.extract(m)
    assert r['price'][1].to_numpy() == pytest.approx(np.full(T, -M.MUST_TAKE_USD_MWH), abs=1e-4)   # the price floor there
    assert r['use'].set_index('node').must_take_surplus_MWh.to_dict() == pytest.approx({1: 35 * T, 2: 0}, abs=1e-3)
    assert 'spilled' not in r['gen_hourly'] and r['gen_hourly'].must_take_surplus.sum() == pytest.approx(35 * T, rel=1e-5)

def test_wind_is_curtailed_before_must_take_output(tmp_path):
    gens = [dict(name='Must', node=1, type='thermal', mw=50, min_mw=50, must_run=True, vom=1), dict(name='Wind', node=1, type='wind', mw=40, vom=0, profile='wind')]
    wind = np.full(8760, .5); wind[0] = 1.
    c = make(tmp_path, {1: 60, 2: 0, 3: 0}, gens, profiles=dict(wind=wind))
    r = P.dispatch(c, 2026, range(T), log=quiet)
    assert r['curtailment'].Wind.to_numpy() == pytest.approx([30, 10, 10, 10, 10, 10], abs=1e-4)
    row = r['curtailment_by_plant'].iloc[0]
    assert (row.available_MWh, row.generated_MWh, row.curtailed_MWh) == pytest.approx((140, 60, 80), abs=1e-3)
    s = P.summary(c, r, 2026)
    assert s['curtailment']['curtailed_MWh'] == pytest.approx(80, abs=1e-2) and s['must_take_surplus_MWh'] == pytest.approx(0, abs=1e-3)
    parts = P.dispatch(c, 2026, range(T), log=quiet, blocks=4)
    assert parts['curtailment'].Wind.sum() == pytest.approx(80, abs=1e-3)
    assert parts['curtailment_by_plant'].curtailed_MWh.sum() == pytest.approx(80, abs=1e-3)

def test_unused_hydro_budget_is_not_curtailment(tmp_path):
    c = make(tmp_path, {1: 10, 2: 0, 3: 0}, [dict(name='Hydro', node=1, type='hydro', mw=100, vom=1, energy_mwh_year=8760 * 30)])
    r = P.dispatch(c, 2026, range(T), log=quiet, blocks=4)
    row = r['hydro_budget'].iloc[0]
    assert (row.budget_MWh, row.generated_MWh, row.unused_budget_MWh) == pytest.approx((30 * T, 10 * T, 20 * T), abs=1e-3)
    assert 'curtailment' not in r and P.summary(c, r, 2026)['hydro_unused_budget_MWh'] == pytest.approx(20 * T, abs=1e-2)

def test_committed_plant_has_surplus_only_while_its_starting_state_forces_it(tmp_path):
    # On for its first four hours by its initial state, and it can only ramp down 10 MW an hour from 100.
    g = dict(name='Unit', node=1, type='thermal', mw=100, min_mw=70, vom=5, min_up_h=4, initial_on=1, initial_state_hours=0, initial_mw=100, ramp_down_mw=10)
    c = make(tmp_path, {1: 20, 2: 0, 3: 0}, [g, dict(name='Peaker', node=1, type='thermal', mw=50, vom=30, commit=0)], cfg=dict(unit_commitment=True, uc_mip_gap=0))
    m = solved(c); d = disposal(m)
    assert d[0] == pytest.approx([70, 60, 50, 50, 0, 0], abs=1e-4) and d[1:].max() == pytest.approx(0, abs=1e-6)
    assert (d <= m['must_take'] + 1e-6).all() and imbalance(m) < 1e-5

@pytest.mark.parametrize('kind', ['thermal', 'hydro'])
@pytest.mark.parametrize('mode', ['nodal', 'zonal', 'zonal-nodal'])
def test_without_commitment_only_a_must_run_plant_holds_its_minimum(tmp_path, kind, mode):
    # A paid import sets the price at -20, so nothing that can stop should run.
    unit = dict(name='Unit', node=1, type=kind, mw=100, min_mw=70, vom=1, energy_mwh_year=8760 * 90)
    for name, mark, mwh, surplus in (('plain', '', 0, 0), ('marked', 'true', 70, 50)):
        (tmp_path / name).mkdir(); lines = []
        c = make(tmp_path / name, {1: 20, 2: 0, 3: 0}, [dict(unit, must_run=mark)], interchange=[dict(name='Paid', node=1, import_mw=100, export_mw=0, price_usd_mwh=-20)])
        r = P.dispatch(c, 2026, range(T), log=lines.append, mode=mode); s = P.summary(c, r, 2026)
        assert r['price'].drop(columns='hour').to_numpy().max() < 0
        assert r['gen'].MWh.sum() == pytest.approx(mwh * T, abs=1e-3) and r['use'].must_take_surplus_MWh.sum() == pytest.approx(surplus * T, abs=1e-3)
        said = [v for v in lines if 'relaxed to zero' in v]
        if mark: assert not said and 'relaxed_minimums' not in s
        else: assert len(said) == 1 and '1 plant(s) (70 MW)' in said[0] and s['relaxed_minimums'] == dict(plants=1, min_MW=70)

def test_must_run_keeps_a_plant_on_with_commitment(tmp_path):
    unit = dict(name='Unit', node=1, type='thermal', mw=100, min_mw=70, vom=1, must_run=True)
    c = make(tmp_path, {1: 20, 2: 0, 3: 0}, [unit, dict(name='Peaker', node=1, type='thermal', mw=50, vom=900)], cfg=dict(unit_commitment=True, uc_mip_gap=0))
    lines = []; r = P.dispatch(c, 2026, range(T), log=lines.append)
    assert r['gen'].set_index('name').MWh['Unit'] == pytest.approx(70 * T, abs=1e-3)
    assert r['use'].must_take_surplus_MWh.sum() == pytest.approx(50 * T, abs=1e-3) and not any('relaxed' in v for v in lines)

@pytest.mark.parametrize('mark,min_mw,kind', [('maybe', 50, 'thermal'), (True, 0, 'thermal'), (True, 50, 'wind')])
def test_must_run_marks_are_checked(tmp_path, mark, min_mw, kind):
    with pytest.raises(P.CaseError, match='must_run'):
        make(tmp_path, {1: 1, 2: 0, 3: 0}, [dict(name='U', node=1, type=kind, mw=100, vom=1, min_mw=min_mw, must_run=mark, profile='full')])

def test_library_must_run_marks_are_nuclear():
    from open_pcm import library
    marked = {}
    for m in library.list_models():
        g = P.Case(m['path']).generators
        names = [r['name'] for r in g.to_dict('records') if M.must_run(r)]
        if names: marked[str(m['path']).replace('\\', '/').rsplit('/', 1)[1]] = names
    assert set(marked) == {'pakistan_nodal', 'europe_zonal'} and all(n.endswith('_nuclear') for n in marked['europe_zonal'])
    assert sorted(marked['pakistan_nodal']) == ['CHASNUPP_1', 'CHASNUPP_2', 'CHASNUPP_3', 'CHASNUPP_4', 'K2', 'K3']

def test_a_plant_that_can_be_shut_down_does_not_discard_energy(tmp_path):
    # Cheap, but its 70 MW minimum is more than the 20 MW load. Committed, it stays off; as must-run it discards 50 MW.
    unit = dict(name='Unit', node=1, type='thermal', mw=100, min_mw=70, vom=1)
    gens = lambda commit: [dict(unit, commit=commit), dict(name='Peaker', node=1, type='thermal', mw=50, vom=900, commit=0)]
    for sub, commit, unit_mwh, surplus in (('uc', 1, 0, 0), ('must', 0, 70, 50)):
        (tmp_path / sub).mkdir()
        c = make(tmp_path / sub, {1: 20, 2: 0, 3: 0}, gens(commit), cfg=dict(unit_commitment=True, uc_mip_gap=0))
        r = P.dispatch(c, 2026, range(T), log=quiet)
        assert r['gen'].set_index('name').MWh['Unit'] == pytest.approx(unit_mwh * T, abs=1e-3)
        assert r['use'].must_take_surplus_MWh.tolist() == pytest.approx([surplus * T, 0, 0], abs=1e-3)

def test_a_plant_started_in_one_block_is_forced_only_by_its_minimum_run(tmp_path):
    # Hour 1 needs the unit. Its three-hour minimum run then crosses into the second block, where load is low.
    load = np.full(8760, .1); load[1] = 1.
    g = [dict(name='Unit', node=1, type='thermal', mw=100, min_mw=70, vom=1, min_up_h=3), dict(name='Peaker', node=1, type='thermal', mw=20, vom=30, commit=0)]
    c = make(tmp_path, {1: 100, 2: 0, 3: 0}, g, cfg=dict(unit_commitment=True, uc_mip_gap=0), profiles=dict(load=load))
    r = P.dispatch(c, 2026, range(T), log=quiet, blocks=2)
    assert r['must_take_surplus'][1].to_numpy() == pytest.approx([0, 0, 60, 60, 0, 0], abs=1e-3)
    assert r['use'].unserved_MWh.sum() == pytest.approx(0, abs=1e-3)

def test_fixed_imports_stay_feasible(tmp_path):
    # 60 MW has to be taken at bus 2 and 10 MW of negative net load at bus 3, against 20 MW of load.
    c = make(tmp_path, {1: 20, 2: 0, 3: -10}, [CHEAP], validate=False)
    inj = np.zeros((3, T)); inj[1] = 60
    m = solved(c, injections=inj); d = disposal(m)
    assert d.sum(0) == pytest.approx(np.full(T, 50), abs=1e-4) and d[0].max() == pytest.approx(0, abs=1e-6)
    assert (d[1] <= 60 + 1e-6).all() and (d[2] <= 10 + 1e-6).all() and imbalance(m, inj) < 1e-5
    slack = solved(c, injections=inj, feas_penalty=1e4)   # the diagnostic slack still reports an undeliverable schedule
    assert slack['x'][slack['spill']].sum() == pytest.approx(40 * T, rel=1e-5)
    with pytest.raises(ValueError, match='feas_penalty'): M.build(c, range(T), feas_penalty=0)

def paid_import(tmp_path, **cfg):
    """An import that is paid to flow: burning energy in the line earns money."""
    return make(tmp_path, {1: 50, 2: 20}, [CHEAP], lines=[dict(name='L', a=1, b=2, MVA=200)], loss=3.,
                cfg=cfg, interchange=[dict(name='Paid', node=1, import_mw=100, export_mw=0, price_usd_mwh=-20)])

def test_two_way_flow_is_detected_and_warned_about(tmp_path):
    c = paid_import(tmp_path, line_losses='branch')
    with pytest.warns(RuntimeWarning, match='forward and reverse flow'):
        r = P.dispatch(c, 2026, range(T), log=quiet, blocks=3)
    fl = r['flows'].iloc[0]
    # 20 MW arrives at bus 2 for 20/0.97 sent; the reverse flow is pure circulation.
    assert fl.two_way_MWh > 100 * T and fl.two_way_loss_MWh == pytest.approx(2 * .03 * fl.two_way_MWh)
    assert fl.loss_MWh == pytest.approx(.03 * (fl.fwd_MWh + fl.rev_MWh))
    s = P.summary(c, r, 2026)
    assert s['two_way_flow']['loss_MWh'] == pytest.approx(fl.two_way_loss_MWh, abs=1e-2) and s['two_way_flow']['warning']
    assert 'Warning' in P.report.html_report('x', s, r)

@pytest.mark.parametrize('line_losses', ['demand', 'branch'])
def test_ordinary_lossy_flow_does_not_warn(tmp_path, line_losses):
    c = make(tmp_path, {1: 0, 2: 20, 3: 10}, [CHEAP], loss=3., cfg=dict(line_losses=line_losses))
    with warnings.catch_warnings():
        warnings.simplefilter('error'); r = P.dispatch(c, 2026, range(T), log=quiet)
    assert r['flows'].two_way_MWh.sum() == 0 and P.summary(c, r, 2026)['two_way_flow']['warning'] is None

@pytest.mark.parametrize('mode', ['nodal', 'zonal', 'zonal-nodal'])
def test_losses_in_demand_leave_nothing_to_burn(tmp_path, mode):
    c = make(tmp_path, {1: 50, 2: 0, 3: 20}, [CHEAP], loss=3., cfg=dict(losses_in_demand_pct=5),
             interchange=[dict(name='Paid', node=1, import_mw=30, export_mw=0, price_usd_mwh=-20)])
    with warnings.catch_warnings():
        warnings.simplefilter('error'); r = P.dispatch(c, 2026, range(T), log=quiet, mode=mode)
    assert r['flows'].loss_MWh.sum() == 0 and r['flows'].two_way_MWh.sum() == pytest.approx(0, abs=1e-6)
    assert r['use'].load_MWh.sum() == pytest.approx(70 * 1.05 * T)
    assert r['use'].losses_in_demand_MWh.sum() == pytest.approx(70 * .05 * T)
    assert r['gen'].MWh.sum() + r['interchange'].import_MWh.sum() == pytest.approx(70 * 1.05 * T, rel=1e-6)

def one_way(m):
    """Largest MW flowing both ways on any branch in the same hour."""
    return max(np.minimum(m['x'][l[4]], m['x'][l[5]]).max() for l in m['lines'])

@pytest.mark.parametrize('flow_cost', [0., .01])
def test_no_two_way_flow_by_default_at_negative_prices(tmp_path, flow_cost):
    lines = [dict(r, loss=k) for r, k in zip(LINES, (4., 2., 8.))]
    c = make(tmp_path, {1: 50, 2: 10, 3: 60}, [CHEAP, dict(name='Dear', node=3, type='thermal', mw=100, vom=80)], lines=lines, cfg=dict(flow_cost_usd_mwh=flow_cost),
             interchange=[dict(name='Paid', node=1, import_mw=500, export_mw=0, price_usd_mwh=-20)])
    m = solved(c); r = M.extract(m); fl = r['flows']
    assert r['price'][1].min() < -19 and one_way(m) == 0 and imbalance(m) < 1e-5
    # Losses in demand are those of the net flows, half at each end, within the tolerance.
    lost = sum(l[9] * np.abs(m['x'][l[4]] - m['x'][l[5]]) for l in m['lines'])
    assert lost.min() > 1 and (m['L'] - m['net_load']).sum(0) == pytest.approx(lost, rel=M.LOSS_TOL)
    assert r['use'].losses_in_demand_MWh.sum() == pytest.approx(fl.loss_MWh.sum(), rel=M.LOSS_TOL)
    assert fl.loss_MWh.to_numpy() == pytest.approx((np.array([4., 2., 8.]) / 100 * fl.net_MWh.abs()).to_numpy())
    assert fl.two_way_MWh.sum() == 0 and m['loss_passes'] <= 4

@pytest.mark.parametrize('kind', ['nodal', 'zonal', 'zonal-nodal', 'blocks', 'n1', 'commitment', 'storage'])
def test_every_solve_path_carries_losses_in_demand(tmp_path, kind):
    cfg = dict(n1=dict(mode='preventive', contingencies='all', emergency_rating=3.)) if kind == 'n1' else dict(unit_commitment=True) if kind == 'commitment' else {}
    tables = dict(storage=[dict(name='S', node=2, mw=10, mwh=20, efficiency=.8, initial_mwh=5, vom=0)]) if kind == 'storage' else {}
    c = make(tmp_path, {1: 10, 2: 0, 3: 20}, [CHEAP], loss=5., cfg=cfg,
             interchange=[dict(name='Paid', node=1, import_mw=200, export_mw=0, price_usd_mwh=-20)], **tables)
    with warnings.catch_warnings():
        warnings.simplefilter('error')
        r = P.dispatch(c, 2026, range(T), log=quiet, mode=kind if 'nal' in kind or kind == 'nodal' else 'nodal', blocks=2 if kind == 'blocks' else None)
    for part in (r, r.get('zonal', r)):
        lost = part['flows'].loss_MWh.sum()
        assert lost > 5 and part['use'].losses_in_demand_MWh.sum() == pytest.approx(lost, rel=.02)
        assert part['flows'].two_way_MWh.sum() == 0 and part['use'].unserved_MWh.sum() == pytest.approx(0, abs=1e-4)

def test_commitment_settles_losses_without_repeating_the_integer_solve(tmp_path, monkeypatch):
    from open_pcm.lp import LP
    unit = dict(name='Unit', node=1, type='thermal', mw=100, min_mw=20, vom=5, start_usd=100)
    c = make(tmp_path, {1: 10, 2: 0, 3: 60}, [unit, dict(name='Dear', node=3, type='thermal', mw=100, vom=80, start_usd=10)], loss=6.,
             cfg=dict(unit_commitment=True, uc_mip_gap=0), profiles=dict(load=np.linspace(.3, 1, 8760)))
    mips = []; mip = LP._solve_mip
    monkeypatch.setattr(LP, '_solve_mip', lambda s, *a: mips.append(1) or mip(s, *a))
    m = solved(c); lost = sum(l[9] * np.abs(m['x'][l[4]] - m['x'][l[5]]) for l in m['lines'])
    assert len(mips) == 1 and lost.min() > .5 and imbalance(m) < 1e-5
    assert (m['L'] - m['net_load']).sum(0) == pytest.approx(lost, rel=1e-5)
    on = m['x'][m['units'][0][0]['uc']['on']]
    assert np.abs(on - np.round(on)).max() < 1e-6 and len(m['lp'].integer)   # the model is left as it was built

def test_a_case_without_line_losses_is_solved_once_and_unchanged(tmp_path):
    c = make(tmp_path, {1: 5, 2: 40, 3: 100}, [CHEAP, dict(name='Dear', node=3, type='thermal', mw=500, vom=50)])
    m = solved(c); r = M.extract(m)
    c.cfg['line_losses'] = 'branch'; old = M.extract(solved(c))
    assert 'loss_added' not in m and 'losses_in_demand_MWh' not in r['use']
    for k in ('price', 'gen', 'use', 'flows'): pd.testing.assert_frame_equal(r[k], old[k])

def test_losses_in_demand_do_not_raise_the_reserve_requirement(tmp_path):
    c = make(tmp_path, {1: 100, 2: 0, 3: 0}, [CHEAP], cfg=dict(losses_in_demand_pct=10, reserve_up_frac=.1))
    assert solved(c)['reserve']['req'] == pytest.approx(np.full(T, 10))

@pytest.mark.parametrize('key,value', [('spill_usd_mwh', -1), ('spill_usd_mwh', 'x'), ('losses_in_demand_pct', 100), ('losses_in_demand_pct', -1),
    ('line_losses', 'none'), ('flow_cost_usd_mwh', -1)])
def test_settings_are_checked(tmp_path, key, value):
    with pytest.raises(P.CaseError, match=key): make(tmp_path, {1: 1, 2: 0, 3: 0}, [CHEAP], cfg={key: value})

def test_blocks_with_and_without_must_take_output_line_up(tmp_path):
    inflow = np.ones(8760); inflow[3:] = 0.   # the second block has no water, so no minimum output
    c = make(tmp_path, {1: 10, 2: 0, 3: 0}, [CHEAP, dict(name='Hydro', node=2, type='hydro', mw=50, min_mw=30, must_run=True, vom=0, energy_mwh_year=90, profile='inflow')],
             profiles=dict(inflow=inflow))
    r = P.dispatch(c, 2026, range(T), log=quiet, blocks=3)
    assert r['must_take_surplus'][2].to_numpy() == pytest.approx([20, 20, 20, 0, 0, 0], abs=1e-4)
    assert r['use'].must_take_surplus_MWh.sum() == pytest.approx(60, abs=1e-3)

def test_output_files(tmp_path):
    from open_pcm.__main__ import write_outputs
    gens = [dict(name='Must', node=1, type='thermal', mw=50, min_mw=50, must_run=True, vom=1), dict(name='Wind', node=1, type='wind', mw=40, vom=0, profile='full'),
            dict(name='Hydro', node=2, type='hydro', mw=5, vom=0, energy_mwh_year=8760)]
    r = P.dispatch(make(tmp_path, {1: 20, 2: 0, 3: 0}, gens), 2026, range(T), log=quiet)
    write_outputs(r, 2026, str(tmp_path))
    for name in ('curtailment', 'curtailment_by_plant', 'hydro_budget', 'must_take_surplus'):
        assert len(pd.read_csv(tmp_path / f'{name}_2026.csv'))

def test_storage_direction_repair_matches_the_mixed_integer_solve(tmp_path, monkeypatch):
    """With no free disposal prices can be negative, and a battery would burn energy by charging and discharging at once."""
    from open_pcm.lp import LP
    c = make(tmp_path, {1: 50, 2: 20}, [CHEAP], lines=[dict(name='L', a=1, b=2, MVA=200)],
             interchange=[dict(name='Paid', node=1, import_mw=100, export_mw=0, price_usd_mwh=-20)],
             storage=[dict(name=f'S{i}', node=i, mw=10, mwh=20, efficiency=.8, initial_mwh=5, vom=0) for i in (1, 2)])
    mips = []; mip = LP._solve_mip
    monkeypatch.setattr(LP, '_solve_mip', lambda s, *a: mips.append(1) or mip(s, *a))
    m = solved(c); cost = m['x'] @ np.concatenate(m['lp'].c)
    assert not mips and 0 <= m['report']['gap'] <= .01 and imbalance(m) < 1e-5
    assert all(np.minimum(m['x'][s['charge']], m['x'][s['discharge']]).max() < 1e-4 for s in m['stores'])
    monkeypatch.setattr(LP, '_solve_directions', lambda *a: None)
    exact = solved(c)
    assert mips and cost == pytest.approx(exact['x'] @ np.concatenate(exact['lp'].c), rel=.01)

def test_storage_direction_repair_can_fix_a_whole_store():
    """An overlap that moves between hours is settled by fixing every hour, without undoing a direction already fixed."""
    from open_pcm.lp import LP
    lp = LP(); n = 4
    ch = lp.var((n,), -1., 0, 10); dis = lp.var((n,), -.9, 0, 10); way = lp.var((n,), 0, 0, 1, integer=True)
    lp.exclusive.append((ch, dis, way))
    row = lp.rows((n,), -np.inf, 0); lp.a(row, ch); lp.a(row, way, -10)
    row = lp.rows((n,), -np.inf, 10); lp.a(row, dis); lp.a(row, way, 10)
    overlap = iter([[0], [1], [2], []]); fixed = []
    def solve(*a):
        # Hour 0 ends up discharging-only and idle, which must not be read as charging later.
        fixed.append((lp.lb[0][way].copy(), lp.ub[0][way].copy())); x = np.zeros(lp.n)
        for h in next(overlap): x[ch[h]] = x[dis[h]] = 1.
        lp.report = {}; return 'Optimal', x, None
    lp.solve = solve
    x = np.zeros(lp.n); x[ch[0]] = 1; x[dis[0]] = 2
    st, _x, _dual = lp._solve_directions(x, 0., 'ipm', None, None, None, None, True, np.inf)
    assert st == 'Optimal' and len(fixed) == 4
    assert all((lo <= hi).all() for lo, hi in fixed) and (fixed[-1][0] == fixed[-1][1]).all() and fixed[-1][1][0] == 0

def test_stated_losses_and_lossy_branches_cannot_be_combined(tmp_path):
    with pytest.raises(P.CaseError, match='cannot be combined'):
        make(tmp_path, {1: 1, 2: 0, 3: 0}, [CHEAP], cfg=dict(line_losses='branch', losses_in_demand_pct=5))

def test_lossy_branches_warn_that_surplus_may_be_hidden(tmp_path):
    must = dict(name='Must', node=1, type='thermal', mw=80, min_mw=80, must_run=True, vom=1)
    c = make(tmp_path, {1: 10, 2: 0, 3: 30}, [must], loss=3., cfg=dict(line_losses='branch'))
    with pytest.warns(RuntimeWarning, match='surplus may be hidden'): P.dispatch(c, 2026, range(T), log=quiet)
