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
