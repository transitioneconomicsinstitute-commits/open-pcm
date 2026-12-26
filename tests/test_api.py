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


def test_sweep(tmp_path):
    case = os.path.join(os.path.dirname(P.__file__), 'examples', 'synthetic_4node')
    before = open(os.path.join(case, 'nodes.csv'), encoding='utf-8').read()
    rows = P.sweep(case, 'load_scale', [1.0, 1.5], year=2027, hours=(0, 5), out=tmp_path / 's')
    assert [r['value'] for r in rows] == [1.0, 1.5]
    assert rows[1]['load_mwh'] > 1.4 * rows[0]['load_mwh']
    assert open(os.path.join(case, 'nodes.csv'), encoding='utf-8').read() == before
    g = P.sweep(case, 'fuel_price_scale', [1.0, 2.0], year=2027, hours=(0, 5), out=tmp_path / 'g')
    assert g[1]['production_cost_usd'] > g[0]['production_cost_usd']
    import csv
    with open(tmp_path / 's' / 'sweep.csv', encoding='utf-8') as f: c = list(csv.DictReader(f))
    assert [float(x['value']) for x in c] == [1.0, 1.5]
    assert set(c[0]) == {'value', 'load_mwh', 'unserved_mwh', 'mean_price', 'production_cost_usd'}
    assert float(c[1]['load_mwh']) == pytest.approx(rows[1]['load_mwh'])
    with pytest.raises(ValueError): P.sweep(case, 'bogus', [1])


def test_sweep_cli(tmp_path, capsys):
    from open_pcm.__main__ import main
    case = os.path.join(os.path.dirname(P.__file__), 'examples', 'synthetic_4node')
    assert main(['sweep', case, '--param', 'renewable_scale', '--values', '0', '1', '--year', '2027',
                 '--hours', '0', '5', '--out', str(tmp_path / 'c')]) == 0
    assert 'Mean $/MWh' in capsys.readouterr().out
    assert (tmp_path / 'c' / 'sweep.csv').is_file()
