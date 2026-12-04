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
        c = json.loads((d / 'case.json').read_text()); c.update(cfg)
        (d / 'case.json').write_text(json.dumps(c))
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

def test_min_mw_forces_output(tmp_path):
    base = P.dispatch(make(tmp_path / 'a'), 2027, H, log=quiet)
    assert gen_of(base, 'Oil engines C') < 48*100
    c = make(tmp_path / 'b')
    g = c.generators; g['min_mw'] = 0.0; g.loc[g.name == 'Oil engines C', 'min_mw'] = 100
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
