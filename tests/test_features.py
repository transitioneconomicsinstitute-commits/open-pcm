"""Hydro budgets, minimum output, reserves and interchange."""
import json, shutil
from pathlib import Path
import numpy as np, pandas as pd, pytest
import open_pcm as P

SRC = Path(__file__).resolve().parents[1] / 'open_pcm' / 'examples' / 'synthetic_4node'
H = range(48)
quiet = lambda _s: None

def make(tmp_path, gens=None, cfg=None, interchange=None, profiles=None, validate=True, scale=0.5):
    """The example at `scale` x its peak load, so there is spare capacity."""
    d = tmp_path / 'case'
    shutil.copytree(SRC, d)
    n = pd.read_csv(d / 'nodes.csv'); n['peak_MW'] *= scale; n.to_csv(d / 'nodes.csv', index=False)
    if gens is not None:
        g = pd.read_csv(d / 'generators.csv')
        pd.concat([g, pd.DataFrame(gens)], ignore_index=True).to_csv(d / 'generators.csv', index=False)
    if cfg:
        c = json.loads((d / 'case.json').read_text(encoding='utf-8')); c.update(cfg)
        (d / 'case.json').write_text(json.dumps(c), encoding='utf-8')
    if interchange is not None:
        pd.DataFrame(interchange).to_csv(d / 'interchange.csv', index=False)
    if profiles:
        p = pd.read_csv(d / 'profiles.csv')
        for k, v in profiles.items(): p[k] = v
        p.to_csv(d / 'profiles.csv', index=False)
    return P.Case(d, validate=validate)

def gen_of(r, name):
    return float(r['gen'].set_index('name').loc[name, 'MWh'])

def test_hydro_uses_at_most_its_budget(tmp_path):
    c = make(tmp_path, gens=[dict(name='Hydro H', node=2, type='hydro', mw=300, energy_mwh_year=8760*50)])
    r = P.dispatch(c, 2027, H, log=quiet)
    assert gen_of(r, 'Hydro H') == pytest.approx(48*50, rel=1e-5)

def test_hydro_profile_shares_the_budget(tmp_path):
    shape = np.zeros(8760); shape[:24] = 1.0
    c = make(tmp_path, gens=[dict(name='Hydro H', node=2, type='hydro', mw=300, energy_mwh_year=1000, profile='inflow')],
             profiles=dict(inflow=shape))
    r = P.dispatch(c, 2027, range(24, 48), log=quiet)
    assert gen_of(r, 'Hydro H') == pytest.approx(0, abs=1e-4)
    r = P.dispatch(c, 2027, range(0, 24), log=quiet)
    assert gen_of(r, 'Hydro H') == pytest.approx(1000, rel=1e-5)

def test_must_run_min_mw_forces_output(tmp_path):
    base = P.dispatch(make(tmp_path / 'a'), 2027, H, log=quiet)
    assert gen_of(base, 'Oil engines C') < 48*100
    c = make(tmp_path / 'b')
    g = c.generators; g['min_mw'] = 0.0; g.loc[g.name == 'Oil engines C', 'min_mw'] = 100
    g['must_run'] = g.name == 'Oil engines C'
    r = P.dispatch(c, 2027, H, log=quiet)
    assert gen_of(r, 'Oil engines C') >= 48*100 - 1e-4

def test_min_mw_above_mw_is_rejected(tmp_path):
    c = make(tmp_path)
    c.generators['min_mw'] = 0.0; c.generators.loc[0, 'min_mw'] = 1e6
    assert any('min_mw' in p for p in P.check_case(c))

def test_reserve_requirement_is_met_and_priced(tmp_path):
    c = make(tmp_path, cfg=dict(reserve_up_frac=0.1))
    r = P.dispatch(c, 2027, H, log=quiet)
    res = r['reserve']
    assert len(res) == 48
    assert np.allclose(res.held_MW, res.requirement_MW, atol=1e-4)
    assert (res.shortfall_MW < 1e-4).all()
    assert (res.price_usd_mw >= -1e-6).all()
    assert r['gen'].reserve_MWh.sum() == pytest.approx(res.held_MW.sum(), rel=1e-5)

def test_reserve_shortfall_when_impossible(tmp_path):
    c = make(tmp_path, cfg=dict(reserve_up_mw=1e5, reserve_penalty_usd_mwh=900))
    r = P.dispatch(c, 2027, range(6), log=quiet)
    assert (r['reserve'].shortfall_MW > 0).all()
    assert np.allclose(r['reserve'].price_usd_mw, 900, atol=1e-3)

def test_no_reserve_table_by_default(tmp_path):
    r = P.dispatch(make(tmp_path), 2027, H, log=quiet)
    assert 'reserve' not in r and 'reserve_MWh' not in r['gen'].columns

def test_cheap_import_displaces_gas(tmp_path):
    ic = [dict(name='Tie X', node=3, import_mw=100, export_mw=0, price_usd_mwh=1.0)]
    base = P.dispatch(make(tmp_path / 'a'), 2027, H, log=quiet)
    r = P.dispatch(make(tmp_path / 'b', interchange=ic), 2027, H, log=quiet)
    t = r['interchange'].iloc[0]
    assert t.import_MWh == pytest.approx(48*100, rel=1e-5)
    assert t.net_cost_usd == pytest.approx(48*100*1.0, rel=1e-5)
    assert r['gen'].MWh.sum() < base['gen'].MWh.sum()

def test_export_at_high_price_profile(tmp_path):
    ic = [dict(name='Tie Y', node=3, import_mw=0, export_mw=50, price_profile='px')]
    c = make(tmp_path, interchange=ic, profiles=dict(px=np.full(8760, 500.0)))
    assert P.check_case(c) == []
    r = P.dispatch(c, 2027, H, log=quiet)
    assert r['interchange'].iloc[0].export_MWh == pytest.approx(48*50, rel=1e-5)

def test_interchange_needs_a_price(tmp_path):
    c = make(tmp_path, interchange=[dict(name='T', node=3, import_mw=10)], validate=False)
    assert any('price' in p for p in P.check_case(c))

@pytest.mark.parametrize('mode', ['zonal', 'zonal-nodal'])
def test_features_in_zonal_modes(tmp_path, mode):
    c = make(tmp_path, gens=[dict(name='Hydro H', node=2, type='hydro', mw=300, energy_mwh_year=8760*50)],
             cfg=dict(reserve_up_frac=0.05),
             interchange=[dict(name='Tie X', node=3, import_mw=50, export_mw=0, price_usd_mwh=1.0)])
    r = P.dispatch(c, 2027, H, mode=mode, log=quiet)
    assert gen_of(r, 'Hydro H') <= 48*50 + 1e-3
    assert 'interchange' in r

def test_blocks_stitch_new_tables(tmp_path):
    c = make(tmp_path, cfg=dict(reserve_up_frac=0.05),
             interchange=[dict(name='Tie X', node=3, import_mw=50, export_mw=0, price_usd_mwh=1.0)])
    one = P.dispatch(c, 2027, H, log=quiet)
    two = P.dispatch(c, 2027, H, blocks=24, log=quiet)
    assert len(two['reserve']) == 48
    assert two['interchange'].import_MWh.sum() == pytest.approx(one['interchange'].import_MWh.sum(), rel=1e-5)
    assert two['gen'].reserve_MWh.sum() == pytest.approx(one['gen'].reserve_MWh.sum(), rel=1e-4)


# --- optional economic load shedding -----------------------------------------

def objective(m):
    return float(np.concatenate(m['lp'].c) @ m['x'])

def test_shedding_off_matches_baseline(tmp_path):
    """With the tier absent (the default), the model and every table are unchanged."""
    base = make(tmp_path / 'base', scale=0.75)
    off = make(tmp_path / 'off', cfg=dict(shed_usd_mwh=None, shed_frac=0.25), scale=0.75)
    mb = P.solve(P.build(base, np.arange(48), year=2027))
    mo = P.solve(P.build(off, np.arange(48), year=2027))
    assert objective(mb) == objective(mo)
    rb = P.dispatch(base, 2027, H, log=quiet)
    ro = P.dispatch(off, 2027, H, log=quiet)
    for key in ('gen', 'use', 'price', 'gen_hourly'):
        pd.testing.assert_frame_equal(rb[key], ro[key])
    assert 'shed_MWh' not in ro['use'].columns
    assert 'shed' not in ro['gen_hourly'].columns

def test_shedding_price_displaces_the_most_expensive_plant(tmp_path):
    """A shedding price below oil's $165.8/MWh cost pushes it out and caps the nodal price."""
    base = P.dispatch(make(tmp_path / 'base', scale=1.3), 2027, H, log=quiet)
    price = 80.0
    c = make(tmp_path / 'shed', cfg=dict(shed_usd_mwh=price), scale=1.3)
    r = P.dispatch(c, 2027, H, log=quiet)
    assert gen_of(r, 'Oil engines C') < gen_of(base, 'Oil engines C')
    assert r['use'].shed_MWh.sum() > 0
    assert r['gen_hourly'].shed.sum() == pytest.approx(r['use'].shed_MWh.sum(), rel=1e-6)
    assert r['gen_hourly'].unserved.sum() == pytest.approx(r['use'].unserved_MWh.sum(), rel=1e-6)
    assert r['use'].unserved_MWh.sum() >= r['use'].shed_MWh.sum()
    m = P.solve(P.build(c, np.arange(48), year=2027))
    shed, L, dual = m['x'][m['shed']], m['L'], m['dual'][m['bal']]
    interior = (shed > 1e-6) & (shed < 0.25 * L - 1e-6)
    assert interior.any()
    # A bus-hour that sheds below its cap has a nodal price equal to the shedding price.
    assert np.allclose(dual[interior], price, atol=1e-4)

def test_shedding_never_exceeds_its_share_of_load(tmp_path):
    c = make(tmp_path, cfg=dict(shed_usd_mwh=80, shed_frac=0.1), scale=1.3)
    r = P.dispatch(c, 2027, H, log=quiet)
    assert r['use'].shed_MWh.sum() > 0
    assert (r['use'].shed_MWh <= 0.1 * r['use'].load_MWh + 1e-6).all()
    m = P.solve(P.build(c, np.arange(48), year=2027))
    assert np.all(m['x'][m['shed']] <= 0.1 * m['L'] + 1e-6)

def test_shedding_price_can_be_overridden_per_node(tmp_path):
    c = make(tmp_path, cfg=dict(shed_usd_mwh=90), scale=1.3)
    c.nodes['shed_usd_mwh'] = np.nan             # blank cells keep the case default
    c.nodes.loc[c.nodes.node == 4, 'shed_usd_mwh'] = 60
    assert P.check_case(c) == []
    from open_pcm.model import shed_price
    assert shed_price(c).tolist() == [90, 90, 90, 60]
    from open_pcm.zonal import aggregate
    view, _ = aggregate(c)
    # SW holds buses 3 and 4: the peak-weighted price is (600*90 + 150*60) / 750.
    prices = dict(zip(view.nodes.node, view.nodes.shed_usd_mwh))
    assert prices[2] == pytest.approx(84)

def test_shedding_stitches_blocks(tmp_path):
    c = make(tmp_path, cfg=dict(shed_usd_mwh=80), scale=1.3)
    whole = P.dispatch(c, 2027, H, log=quiet)
    part = P.dispatch(c, 2027, H, blocks=24, log=quiet)
    assert part['use'].shed_MWh.sum() == pytest.approx(whole['use'].shed_MWh.sum(), rel=1e-4)
    assert part['gen_hourly'].shed.sum() == pytest.approx(whole['gen_hourly'].shed.sum(), rel=1e-4)

def test_shedding_works_in_zonal_mode(tmp_path):
    c = make(tmp_path, cfg=dict(shed_usd_mwh=80), scale=1.3)
    r = P.dispatch(c, 2027, H, mode='zonal', log=quiet)
    assert r['use'].shed_MWh.sum() > 0
    assert r['gen_hourly'].shed.sum() == pytest.approx(r['use'].shed_MWh.sum(), rel=1e-6)

def test_shedding_validation_rejects_bad_values(tmp_path):
    bad = {
        'frac_high': dict(shed_frac=1.5),
        'frac_negative': dict(shed_frac=-0.1),
        'price_zero': dict(shed_usd_mwh=0),
        'price_negative': dict(shed_usd_mwh=-5),
        'price_at_voll': dict(shed_usd_mwh=1500),
        'price_above_voll': dict(shed_usd_mwh=2000),
        'price_not_a_number': dict(shed_usd_mwh='cheap'),
    }
    for name, cfg in bad.items():
        problems = P.check_case(make(tmp_path / name, cfg=cfg, validate=False))
        assert any('shed' in p for p in problems), (name, problems)
    c = make(tmp_path / 'node', validate=False)
    c.nodes['shed_usd_mwh'] = np.nan
    c.nodes.loc[0, 'shed_usd_mwh'] = -1
    assert any('shed_usd_mwh' in p for p in P.check_case(c))
    c = make(tmp_path / 'blank', validate=False)
    c.nodes['shed_usd_mwh'] = np.nan
    c.nodes.loc[0, 'shed_usd_mwh'] = 50
    assert any('no default' in p for p in P.check_case(c))
