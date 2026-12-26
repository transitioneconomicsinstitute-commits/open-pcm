"""Region hierarchy, wheeling charges, region limits and unit commitment."""
import json, shutil
from pathlib import Path
import pandas as pd, pytest
import open_pcm as P
from open_pcm import regions as R

EX = Path(P.__file__).parent / 'examples' / 'synthetic_4node'
quiet = lambda *a: None

@pytest.fixture
def case_dir(tmp_path):
    d = tmp_path / 'c'; shutil.copytree(EX, d)
    n = pd.read_csv(d / 'nodes.csv'); n['peak_MW'] *= 0.45; n.to_csv(d / 'nodes.csv', index=False)
    g = pd.read_csv(d / 'generators.csv'); g.loc[3, 'mw'] = 300; g.loc[4, 'mw'] = 400; g.to_csv(d / 'generators.csv', index=False)
    (d / 'regions.csv').write_text('region,parent,max_export_mw,max_import_mw\nNE,Pool,,\nSW,Pool,,\n', encoding='utf-8')
    return d

def run(d, hours=48, **kw):
    c = P.Case(str(d)); return c, P.dispatch(c, 2026, range(hours), log=quiet, **kw)

def test_rollup_sums_children(case_dir):
    c, r = run(case_dir)
    rg = R.rollup(c, r).set_index('region')
    assert list(R.rollup(c, r).region) == ['Pool', 'NE', 'SW']
    assert rg.loc['Pool', 'load_MWh'] == pytest.approx(rg.loc['NE', 'load_MWh'] + rg.loc['SW', 'load_MWh'], rel=1e-6)
    assert rg.loc['Pool', 'level'] == 1 and rg.loc['NE', 'level'] == 0
    assert 'regions' in P.summary(c, r, 2026)

def test_wheeling_charged_and_reduces_flow(case_dir):
    (case_dir / 'wheeling.csv').write_text('a,b,usd_mwh\nNE,SW,0\n', encoding='utf-8')
    _, r0 = run(case_dir)
    (case_dir / 'wheeling.csv').write_text('a,b,usd_mwh\nNE,SW,20\n', encoding='utf-8')
    c, r1 = run(case_dir)
    w = r1['wheeling'].set_index('border')
    assert w.loc['NE-SW', 'usd'] == pytest.approx(20 * w.loc['NE-SW', 'MWh'])
    assert w.loc['NE-SW', 'MWh'] <= r0['wheeling'].MWh.sum() + 1e-6
    assert P.summary(c, r1, 2026)['wheeling']['usd'] > 0

def test_wheeling_at_parent_level(case_dir):
    (case_dir / 'regions.csv').write_text('region,parent\nNE,A\nSW,B\nA,Top\nB,Top\n', encoding='utf-8')
    (case_dir / 'wheeling.csv').write_text('a,b,usd_mwh\nA,B,7\n', encoding='utf-8')
    _, r = run(case_dir)
    assert r['wheeling'].border.tolist() == ['A-B']

def test_region_import_limit(case_dir):
    (case_dir / 'regions.csv').write_text('region,parent,max_export_mw,max_import_mw\nNE,Pool,,10\nSW,Pool,,\n', encoding='utf-8')
    _, r = run(case_dir)
    assert 'region_limits' in r and r['region_limits'].region.tolist() == ['NE']

def test_bad_wheeling_region_is_reported(case_dir):
    (case_dir / 'wheeling.csv').write_text('a,b,usd_mwh\nNE,XX,5\n', encoding='utf-8')
    assert any('XX' in p for p in P.check_case(P.Case(str(case_dir), validate=False)))

def test_unit_commitment_lets_plants_turn_off(case_dir):
    g = pd.read_csv(case_dir / 'generators.csv'); g['min_mw'] = [150, 60, 40, 0, 0]
    g['start_usd'] = [5000, 500, 300, None, None]; g['must_run'] = [1, 1, 1, 0, 0]; g.to_csv(case_dir / 'generators.csv', index=False)
    c0, r0 = run(case_dir, 72)
    g['must_run'] = 0; g.to_csv(case_dir / 'generators.csv', index=False)
    cfg = json.loads((case_dir / 'case.json').read_text(encoding='utf-8')); cfg.update(unit_commitment=True, uc_min_up_h=4, uc_min_down_h=4)
    (case_dir / 'case.json').write_text(json.dumps(cfg), encoding='utf-8')
    c1, r1 = run(case_dir, 72, blocks=24)
    g1 = r1['gen'].set_index('name')
    assert {'starts', 'hours_on', 'start_cost_usd'} <= set(r1['gen'].columns)
    assert g1.loc['Gas peaker B', 'hours_on'] < 72
    s0, s1 = P.summary(c0, r0, 2026), P.summary(c1, r1, 2026)
    assert s1['production_cost_usd'] <= s0['production_cost_usd'] + 1e-6
    assert 'commitment' in s1 and s1['unserved_MWh'] == pytest.approx(0, abs=1e-3)

def test_commit_column_excludes_plant(case_dir):
    g = pd.read_csv(case_dir / 'generators.csv'); g['commit'] = [1, 0, 1, None, None]; g.to_csv(case_dir / 'generators.csv', index=False)
    cfg = json.loads((case_dir / 'case.json').read_text(encoding='utf-8')); cfg['unit_commitment'] = True
    (case_dir / 'case.json').write_text(json.dumps(cfg), encoding='utf-8')
    _, r = run(case_dir, 24)
    assert r['gen'].set_index('name').loc['Gas peaker B', 'hours_on'] == 24
