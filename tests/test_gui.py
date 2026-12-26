import json, shutil, threading, urllib.error, urllib.parse, urllib.request
from pathlib import Path
import pandas as pd
import pytest
import open_pcm as P
from open_pcm import gui

CASE = 'synthetic_4node'
SRC = Path(__file__).resolve().parents[1] / 'open_pcm' / 'examples' / CASE

@pytest.fixture(scope='module')
def server():
    httpd = gui.make_server('127.0.0.1', 0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    host, port = httpd.server_address[:2]
    yield f'http://{host}:{port}'
    httpd.shutdown()
    httpd.server_close()

def get(url):
    with urllib.request.urlopen(url, timeout=30) as r:
        return r.status, r.headers.get_content_type(), r.read()

def post(url, obj):
    data = json.dumps(obj).encode()
    req = urllib.request.Request(url, data=data, headers={'Content-Type':'application/json'}, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())

def run_api(server, body, timeout=120):
    """Start a run and wait for it, returning (status, result or error body)."""
    import time
    status, out = post(server + '/api/run', body)
    if status != 200: return status, out
    end = time.time() + timeout
    while time.time() < end:
        _s, st = get_json(server + '/api/run_status')
        if st['state'] == 'done': return 200, st['result']
        if st['state'] == 'error': return 500, dict(error=st['error'])
        time.sleep(0.2)
    raise AssertionError('run did not finish')

def get_json(url):
    status, _typ, body = get(url)
    return status, json.loads(body.decode())

def copy_case(tmp_path, name='case'):
    dest = tmp_path / name
    shutil.copytree(SRC, dest)
    return dest

def test_example_names():
    assert CASE in gui.example_names()

def test_resolve_rejects_traversal():
    with pytest.raises(ValueError):
        gui.resolve_case('../synthetic_4node')
    with pytest.raises(ValueError):
        gui.resolve_case('synthetic_4node/../../open_pcm')
    with pytest.raises(ValueError):
        gui.resolve_case('/tmp')

def test_page(server):
    status, typ, body = get(server + '/')
    assert status == 200 and typ == 'text/html'
    text = body.decode()
    assert 'OPEN-PCM' in text and '/api/run' in text
    assert 'id="series"' in text and 'id="cmpCard"' in text

def test_page_library_filter(server):
    text = get(server + '/')[2].decode()
    assert 'id="libFilter"' in text and 'for="libFilter"' in text and 'Filter models' in text
    assert 'function filterLib' in text and 'No models match' in text and "'Escape'" in text

def test_examples_api(server):
    status, typ, body = get(server + '/api/examples')
    assert status == 200
    data = json.loads(body.decode())
    assert CASE in data['examples']
    assert data['modes'] == ['nodal', 'zonal', 'zonal-nodal']

def test_run_matches_dispatch(server):
    status, out = run_api(server, dict(case=CASE, year=2027, start=0, end=23, mode='nodal'))
    assert status == 200
    assert out['status'] == 'Optimal'
    assert out['mode'] == 'nodal'
    assert out['hours'] == 24 and len(out['chart']['hour']) == 24
    assert len(out['chart']['mean_price_usd_mwh']) == 24
    assert out['chart']['series'] and all(len(v) == 24 for v in out['chart']['series'].values())
    assert out['generation_MWh'] > 0
    assert out['unserved_MWh'] >= 0
    direct = P.dispatch(P.Case(gui.resolve_case(CASE)), 2027, range(24), log=lambda s: None)
    assert out['generation_MWh'] == pytest.approx(float(direct['gen']['MWh'].sum()), rel=1e-6, abs=1e-6)
    assert out['load_MWh'] == pytest.approx(float(direct['use']['load_MWh'].sum()), rel=1e-6, abs=1e-6)
    assert out['unserved_MWh'] == pytest.approx(float(direct['use']['unserved_MWh'].sum()), rel=1e-6, abs=1e-6)

def test_run_rejects_bad_case(server):
    status, out = post(server + '/api/run', dict(case='../secret', year=2027, start=0, end=3, mode='nodal'))
    assert status == 400
    assert 'example' in out['error']

def test_save_config_shedding_round_trip(server, tmp_path):
    case = copy_case(tmp_path)
    cfg = json.loads((case / 'case.json').read_text(encoding='utf-8'))
    cfg.update(shed_usd_mwh=80, shed_frac=0.2)
    status, out = post(server + '/api/save_config', dict(path=str(case), config=cfg))
    assert status == 200 and out['problems'] == []
    saved = json.loads((case / 'case.json').read_text(encoding='utf-8'))
    assert saved['shed_usd_mwh'] == 80 and saved['shed_frac'] == 0.2
    status, model = get_json(server + '/api/model?path=' + urllib.parse.quote(str(case)))
    assert status == 200
    assert model['config']['shed_usd_mwh'] == 80
    assert model['config']['shed_frac'] == 0.2
    # Validation problems from check_case are returned so the GUI can show them.
    cfg['shed_usd_mwh'] = 2000        # at or above voll_usd_mwh
    status, out = post(server + '/api/save_config', dict(path=str(case), config=cfg))
    assert status == 200 and any('shed' in p for p in out['problems'])

def test_run_reports_shedding_summary(server, tmp_path):
    case = copy_case(tmp_path)
    nodes = pd.read_csv(case / 'nodes.csv')
    nodes['peak_MW'] *= 0.75          # spare capacity, so the shedding price is what binds
    nodes.to_csv(case / 'nodes.csv', index=False)
    cfg = json.loads((case / 'case.json').read_text(encoding='utf-8'))
    cfg.update(shed_usd_mwh=80, shed_frac=0.25)
    status, saved = post(server + '/api/save_config', dict(path=str(case), config=cfg))
    assert status == 200 and saved['problems'] == []
    status, out = run_api(server, dict(case=str(case), year=2027, start=0, end=47, mode='nodal'))
    assert status == 200 and out['status'] == 'Optimal'
    assert out['shed_MWh'] > 0 and out['hours_with_shedding'] > 0
    summary = out['dashboard']['summary']
    assert summary['shed_MWh'] == pytest.approx(out['shed_MWh'], rel=1e-6)
    assert summary['hours_with_shedding'] == out['hours_with_shedding']
    assert summary['shed_share'] == pytest.approx(out['shed_share'], rel=1e-6)

def test_run_without_shedding_has_no_shedding_fields(server, tmp_path):
    case = copy_case(tmp_path)
    cfg = json.loads((case / 'case.json').read_text(encoding='utf-8'))
    cfg.update(shed_usd_mwh=None, shed_frac=0.25)   # what un-ticking the GUI box saves
    status, saved = post(server + '/api/save_config', dict(path=str(case), config=cfg))
    assert status == 200 and saved['problems'] == []
    status, out = run_api(server, dict(case=str(case), year=2027, start=0, end=23, mode='nodal'))
    assert status == 200 and out['status'] == 'Optimal'
    assert 'shed_MWh' not in out and 'hours_with_shedding' not in out
    summary = out['dashboard']['summary']
    assert 'shed_MWh' not in summary and 'hours_with_shedding' not in summary
    # Everything else matches the same case solved without the option.
    direct = P.dispatch(P.Case(gui.resolve_case(CASE)), 2027, range(24), log=lambda s: None)
    assert out['generation_MWh'] == pytest.approx(float(direct['gen']['MWh'].sum()), rel=1e-6, abs=1e-6)
    assert out['load_MWh'] == pytest.approx(float(direct['use']['load_MWh'].sum()), rel=1e-6, abs=1e-6)
    assert out['unserved_MWh'] == pytest.approx(float(direct['use']['unserved_MWh'].sum()), rel=1e-6, abs=1e-6)
    assert out['price_mean_usd_mwh'] == pytest.approx(summary['price_mean_usd_mwh'], rel=1e-9)

def test_cli_help():
    with pytest.raises(SystemExit) as e:
        gui.main(['--help'])
    assert e.value.code == 0


def test_demo_endpoint(server):
    st, j = post(server + '/api/demo', {})
    assert st == 200
    assert j['year'] == 2027 and j['unserved_mwh'] >= 0 and 'load' in j['text']
    status, ctype, body = get(server + j['report_url'])
    assert status == 200 and ctype == 'text/html' and b'<html' in body.lower()

def test_demo_report_unknown(server):
    with pytest.raises(urllib.error.HTTPError) as e: get(server + '/api/demo_report?id=nope')
    assert e.value.code == 404

def test_page_has_load_example(server):
    assert b'Load example' in get(server + '/')[2]

def test_doctor_api(server):
    j = json.loads(get(server + '/api/doctor')[2])
    assert {r['check'] for r in j['rows']} >= {'python', 'solver'}
    assert all(set(r) >= {'status', 'check', 'detail', 'hint'} for r in j['rows'])

def test_page_has_check_installation(server):
    assert b'Check installation' in get(server + '/')[2]


def _solved_example():
    case = P.Case(str(Path(P.__file__).parent / 'examples' / 'synthetic_4node'))
    return case, P.dispatch(case, 2026, range(48), log=lambda *a: None)


def test_map_data_averages_only():
    from open_pcm import report
    case, res = _solved_example()
    m = report.map_data(case, res)
    assert len(m['nodes']) == 4 and len(m['lines']) == 4
    b = m['nodes'][0]
    assert set(b) == {'node', 'name', 'lat', 'lon', 'price', 'unserved'} and 7 <= b['lat'] <= 9
    assert b['price'] == round(float(res['price'][1].mean()), 2)
    assert all(0 <= l['loading'] and len(l['path']) == 2 for l in m['lines'])
    assert 'Click a bus' in report.html_report('x', report.summary(case, res, 2026), res, case)


def test_map_data_none_without_coordinates():
    from open_pcm import report
    case, res = _solved_example()
    case.nodes = case.nodes.drop(columns=['lat', 'lon'])
    assert report.map_data(case, res) is None

def test_new_case_endpoint(server, tmp_path, monkeypatch):
    monkeypatch.setenv('HOME', str(tmp_path)); monkeypatch.setenv('USERPROFILE', str(tmp_path))
    st, r = post(server + '/api/new_case', dict(name='mine', mode='zonal', year=2030))
    assert st == 200 and r['path'] == str(tmp_path / 'open_pcm_cases' / 'mine')
    assert isinstance(r['problems'], list)
    cfg = json.loads((tmp_path / 'open_pcm_cases' / 'mine' / 'case.json').read_text(encoding='utf-8'))
    assert cfg['mode'] == 'zonal' and cfg['base_year'] == 2030
    st, _ = post(server + '/api/new_case', dict(name='mine', mode='nodal', year=2030))
    assert st == 400
    for bad in ('../x', 'a/b', '', '.hidden'):
        assert post(server + '/api/new_case', dict(name=bad, mode='nodal', year=2030))[0] == 400
    assert post(server + '/api/new_case', dict(name='ok2', mode='bogus', year=2030))[0] == 400
    assert sorted(p.name for p in (tmp_path / 'open_pcm_cases').iterdir()) == ['mine']


def test_run_status_idle_then_done(server, monkeypatch):
    status, st = get_json(server + '/api/run_status')
    assert status == 200 and st['state'] in ('idle', 'done', 'error')
    status, out = post(server + '/api/run', dict(case=CASE, year=2027, start=0, end=5, mode='nodal'))
    assert status == 200 and out['started'] is True
    import time
    for _ in range(600):
        _s, st = get_json(server + '/api/run_status')
        if st['state'] != 'running': break
        time.sleep(0.2)
    assert st['state'] == 'done' and st['result']['status'] == 'Optimal'
    assert st['elapsed_s'] >= 0 and 'message' in st

def test_second_run_refused_while_running(server, monkeypatch):
    release = threading.Event()
    def slow(**kw):
        kw['log']('Solving window 1')
        release.wait(30)
        return dict(status='Optimal')
    monkeypatch.setattr(gui, 'run_case', slow)
    body = dict(case=CASE, year=2027, start=0, end=5, mode='nodal')
    try:
        status, _ = post(server + '/api/run', body)
        assert status == 200
        status, out = post(server + '/api/run', body)
        assert status == 409 and 'already' in out['error']
        _s, st = get_json(server + '/api/run_status')
        assert st['state'] == 'running' and st['message'] == 'Solving window 1'
    finally:
        release.set()
    import time
    for _ in range(100):
        _s, st = get_json(server + '/api/run_status')
        if st['state'] != 'running': break
        time.sleep(0.1)
    assert st['state'] == 'done'

def test_run_error_is_reported(server, monkeypatch):
    def boom(**kw): raise ValueError('hours out of range for this case')
    monkeypatch.setattr(gui, 'run_case', boom)
    status, out = post(server + '/api/run', dict(case=CASE, year=2027, start=0, end=5, mode='nodal'))
    assert status == 200
    import time
    for _ in range(100):
        _s, st = get_json(server + '/api/run_status')
        if st['state'] != 'running': break
        time.sleep(0.1)
    assert st['state'] == 'error' and 'hours out of range' in st['error']

def test_run_error_has_plain_help(server, monkeypatch):
    def boom(**kw): raise RuntimeError('Problem is infeasible')
    monkeypatch.setattr(gui, 'run_case', boom)
    post(server + '/api/run', dict(case=CASE, year=2027, start=0, end=5, mode='nodal'))
    import time
    for _ in range(100):
        _s, st = get_json(server + '/api/run_status')
        if st['state'] != 'running': break
        time.sleep(0.1)
    assert st['state'] == 'error' and 'No dispatch meets demand' in st['help'] and 'infeasible' in st['error']

def test_json_nan_and_inf_become_null():
    payload = dict(a=float('nan'), b=float('inf'), c=[-float('inf'), __import__('numpy').nan, dict(d=__import__('numpy').float64('nan'))], e=pd.NA, f=1.5)
    out = json.loads(json.dumps(gui._clean(payload), allow_nan=False, default=gui._jsonable))
    assert out == dict(a=None, b=None, c=[None, None, dict(d=None)], e=None, f=1.5)

def test_open_sapp_model_returns_200(server):
    code, ct, body = get(server + '/api/models')
    sapp = [m for m in json.loads(body)['models'] if 'SAPP' in m.get('name', '')]
    if not sapp:
        pytest.skip('SAPP model data not present')
    code, ct, body = get(server + '/api/model?path=' + urllib.parse.quote(sapp[0]['path']))
    assert code == 200

def test_export_results_excel(tmp_path, monkeypatch):
    openpyxl = pytest.importorskip('openpyxl')
    monkeypatch.setenv('OPEN_PCM_HOME', str(tmp_path / 'home'))
    from open_pcm.__main__ import main
    from open_pcm.export import export_results
    out = tmp_path / 'run'
    assert main(['demo', str(out)]) == 0
    x = export_results(out, tmp_path / 'r.xlsx')
    wb = openpyxl.load_workbook(x, read_only=True)
    csvs = [p.stem for p in out.glob('*.csv')]
    assert 'Summary' in wb.sheetnames and len(wb.sheetnames) >= len(csvs) + 1
    assert main(['export-results', str(out), '--out', str(tmp_path / 'c.xlsx')]) == 0
    assert (tmp_path / 'c.xlsx').is_file()
    from open_pcm import gui
    httpd = gui.make_server('127.0.0.1', 0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = 'http://%s:%s' % httpd.server_address[:2]
    dest = gui.library.results_root() / 'm' / 't'; dest.mkdir(parents=True)
    for f in out.iterdir():
        if f.is_file(): shutil.copy(f, dest)
    try:
        with urllib.request.urlopen(base + '/api/export_excel?path=' + urllib.parse.quote(str(dest))) as r:
            assert 'attachment' in r.headers['Content-Disposition'] and r.read()[:2] == b'PK'
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(base + '/api/export_excel?path=' + urllib.parse.quote(str(out)))
    finally:
        httpd.shutdown(); httpd.server_close()


def test_sweep_endpoint(server, tmp_path, monkeypatch):
    monkeypatch.setenv('HOME', str(tmp_path)); monkeypatch.setenv('USERPROFILE', str(tmp_path))
    import time
    assert post(server + '/api/sweep', dict(case=CASE, param='bogus', values=[1], year=2027))[0] == 400
    assert post(server + '/api/sweep', dict(case=CASE, param='load_scale', values=[], year=2027))[0] == 400
    status, out = post(server + '/api/sweep', dict(case=CASE, param='load_scale', values=[0.9, 1.1], year=2027, start=0, end=5))
    assert status == 200 and out['started'] is True
    for _ in range(600):
        _s, st = get_json(server + '/api/run_status')
        if st['state'] != 'running': break
        time.sleep(0.2)
    assert st['state'] == 'done', st
    rows = st['result']['rows']
    assert [r['value'] for r in rows] == [0.9, 1.1] and rows[1]['load_mwh'] > rows[0]['load_mwh']

def test_compare_saved_runs(server, tmp_path, monkeypatch):
    monkeypatch.setenv('OPEN_PCM_HOME', str(tmp_path / 'home'))
    root = gui.library.results_root()
    for i, name in enumerate(('t1', 't2')):
        d = root / 'm' / name; d.mkdir(parents=True)
        (d / 'summary_2027.json').write_text(json.dumps(dict(load_MWh=100, price_mean_usd_mwh=10 + i)), encoding='utf-8')
    q = urllib.parse.quote
    a, b = str(root / 'm' / 't1'), str(root / 'm' / 't2')
    assert len(get_json(server + '/api/runs')[1]['runs']) == 2
    s, out = get_json(server + f'/api/compare?a={q(a)}&b={q(b)}')
    assert s == 200 and any(r['key'] == 'price_mean_usd_mwh' and r['diff'] == 1 for r in out['rows'])
    code, ct, body = get(server + f'/api/compare_csv?a={q(a)}&b={q(b)}')
    assert code == 200 and ct == 'text/csv' and body.startswith(b'metric,unit')
    for bad in (str(tmp_path), str(root / 'm' / '..' / '..'), '/etc'):
        with pytest.raises(urllib.error.HTTPError) as e:
            get(server + f'/api/compare?a={q(bad)}&b={q(b)}')
        assert e.value.code == 400
        with pytest.raises(urllib.error.HTTPError) as e:
            get(server + f'/api/compare_csv?a={q(a)}&b={q(bad)}')
        assert e.value.code == 400


def test_start_page_has_compare_card(server):
    page = get(server + '/')[2]
    assert b'id="svCard"' in page and b'Save results ticked' in page


def test_example_is_saved_with_runs(server, tmp_path, monkeypatch):
    monkeypatch.setenv('HOME', str(tmp_path)); monkeypatch.setenv('USERPROFILE', str(tmp_path))
    monkeypatch.delenv('OPEN_PCM_HOME', raising=False)
    monkeypatch.setattr(gui, 'ALLOW_PATHS', True)
    st, j = post(server + '/api/demo', {})
    assert st == 200 and '/synthetic_4node/' in j['saved_to'].replace('\\', '/')
    st, r = get_json(server + '/api/runs')
    assert any(x['path'] == j['saved_to'] for x in r['runs'])

def test_run_refused_when_case_has_problems(server, tmp_path):
    bad = tmp_path / 'broken'
    shutil.copytree(SRC, bad)
    nodes = pd.read_csv(bad / 'nodes.csv')
    nodes.loc[0, 'load_profile'] = 'no_such_profile'
    nodes.to_csv(bad / 'nodes.csv', index=False)
    status, out = post(server + '/api/run', dict(case=str(bad), year=2024, start=0, end=5))
    assert status == 400
    assert out['problems'] and out['problem_rows']
    assert gui.RUN['state'] != 'running'


def test_page_accessibility(server):
    from html.parser import HTMLParser
    _, _, body = get(server + '/')

    class P(HTMLParser):
        def __init__(self):
            super().__init__()
            self.labelled, self.bad, self.live, self.stack = set(), [], False, []
            self.ctrls = []
        def handle_starttag(self, tag, attrs):
            a = dict(attrs)
            if 'aria-live' in a: self.live = True
            if tag == 'label':
                self.stack.append(1)
                if a.get('for'): self.labelled.add(a['for'])
            if tag in ('input', 'select', 'textarea') and a.get('type') != 'hidden':
                self.ctrls.append((a, bool(self.stack)))
        def handle_endtag(self, tag):
            if tag == 'label' and self.stack: self.stack.pop()
    p = P()
    p.feed(body.decode())
    bad = [a for a, wrapped in p.ctrls if not (wrapped or a.get('aria-label') or a.get('id') in p.labelled)]
    assert not bad, bad
    assert p.live


def test_estimate_remaining():
    assert gui.estimate_remaining(10, 5, 100) is None
    assert gui.estimate_remaining(10, 0, 100) is None
    assert gui.estimate_remaining(60, 50, 100) == 60
    assert gui.estimate_remaining(60, 100, 100) == 0


def test_map_has_screen_reader_summary():
    from pathlib import Path
    import open_pcm
    html = (Path(open_pcm.__file__).parent / "gui_page.html").read_text(encoding="utf-8")
    assert 'role="img" aria-label="${esc(mapSummary)}"' in html
    assert "const mapSummary=`Network map:" in html
    assert "Prices by location and Most loaded lines tables" in html
