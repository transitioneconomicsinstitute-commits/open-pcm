import pytest
import os
import open_pcm as P

def test_demo(tmp_path):
    r = P.demo(tmp_path / 'd')
    assert r.load_mwh > 0 and r.unserved_mwh >= 0 and r.mean_price > 0
    assert os.path.exists(r.report) and 'mean price' in r.summary()

def test_run_case_small_horizon(tmp_path):
    case = os.path.join(os.path.dirname(P.__file__), 'examples', 'synthetic_4node')
    r = P.run_case(case, 2027, tmp_path / 'o', hours=(0, 11))
    assert r.year == 2027 and r.load_mwh > 0 and os.path.exists(r.report)
    r2 = P.run_case(case, out=tmp_path / 'o2', hours=(0, 5))
    assert r2.year == 2026

def test_compare(tmp_path):
    case = os.path.join(os.path.dirname(P.__file__), 'examples', 'synthetic_4node')
    a = P.run_case(case, 2027, tmp_path / 'a', hours=(0, 11))
    b = P.run_case(case, 2027, tmp_path / 'b', hours=(0, 23))
    c = P.compare(a, b)
    rows = {r['key']: r for r in c}
    assert rows['load_MWh']['diff'] == pytest.approx(b.load_mwh - a.load_mwh) and rows['load_MWh']['diff'] > 0
    assert rows['load_MWh']['better'] is None
    assert P.compare(a, a).rows[2]['diff'] == 0
    assert 'Mean price' in str(c) and str(P.compare(str(tmp_path / 'a'), str(tmp_path / 'b'))) == str(c)

def test_compare_better_and_missing():
    a = dict(load_MWh=10, unserved_MWh=2, price_mean_usd_mwh=50, production_cost_usd=100)
    b = dict(load_MWh=10, unserved_MWh=1, price_mean_usd_mwh=60, production_cost_usd=100, curtailment=dict(curtailed_MWh=3))
    r = {x['key']: x for x in P.compare(a, b)}
    assert r['unserved_MWh']['better'] == 'b' and r['price_mean_usd_mwh']['better'] == 'a'
    assert r['production_cost_usd']['better'] is None and r['curtailment_MWh']['diff'] is None
