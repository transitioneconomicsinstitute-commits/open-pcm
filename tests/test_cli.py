"""Command line, workbook round trip, report, and opening cases by path in the GUI."""
import json, sys
from pathlib import Path
import pandas as pd, pytest
import open_pcm as P
from open_pcm.__main__ import main
from open_pcm import gui, workbook

SRC = Path(__file__).resolve().parents[1] / 'open_pcm' / 'examples' / 'synthetic_4node'

def test_version(capsys):
    from importlib.metadata import version
    for arg in ('--version', 'version'):
        assert main([arg]) == 0
        assert version('open-pcm') in capsys.readouterr().out

def test_new_check_run(tmp_path, capsys):
    case = tmp_path / 'mine'; out = tmp_path / 'out'
    assert main(['new', str(case)]) == 0
    assert (case / 'interchange.csv').exists() and (case / 'storage.csv').exists()
    assert main(['check', str(case)]) == 0
    assert main([str(case), str(out), '--year', '2027', '--hours', '0', '23']) == 0
    s = json.loads((out / 'summary_2027.json').read_text(encoding='utf-8'))
    assert s['hours'] == 24 and s['load_MWh'] > 0 and s['production_cost_usd'] > 0
    html = (out / 'report_2027.html').read_text(encoding='utf-8')
    assert '<title>OPEN-PCM run: mine 2027</title>' in html and '<svg' in html
    assert main(['run', str(case), str(tmp_path / 'o2'), '--year', '2027', '--hours', '0', '5', '--no-report']) == 0
    assert not (tmp_path / 'o2' / 'report_2027.html').exists()

def test_new_refuses_non_empty(tmp_path):
    (tmp_path / 'x').mkdir(); (tmp_path / 'x' / 'f').write_text('1', encoding='utf-8')
    with pytest.raises(FileExistsError):
        workbook.new_case(tmp_path / 'x')

def test_empty_template_reports_missing_data(tmp_path, capsys):
    case = tmp_path / 'blank'
    assert main(['new', str(case), '--empty']) == 0
    assert main(['check', str(case)]) == 1

def test_check_lists_problems(tmp_path, capsys):
    case = tmp_path / 'bad'; workbook.new_case(case)
    g = pd.read_csv(case / 'generators.csv'); g.loc[0, 'node'] = 99; g.to_csv(case / 'generators.csv', index=False)
    assert main(['check', str(case)]) == 1
    assert 'not a node' in capsys.readouterr().out

def test_xlsx_round_trip(tmp_path):
    book = tmp_path / 'case.xlsx'
    assert main(['to-xlsx', str(SRC), str(book)]) == 0
    back = tmp_path / 'back'
    assert main(['from-xlsx', str(book), str(back)]) == 0
    a = P.dispatch(P.Case(SRC), 2027, range(24), log=lambda _s: None)
    b = P.dispatch(P.Case(back), 2027, range(24), log=lambda _s: None)
    c = P.dispatch(P.Case(str(book)), 2027, range(24), log=lambda _s: None)
    for r in (b, c):
        assert r['gen'].MWh.sum() == pytest.approx(a['gen'].MWh.sum(), rel=1e-6)
    assert json.loads((back / 'case.json').read_text(encoding='utf-8'))['ref_node'] == 3

def test_gui_opens_absolute_paths_only_on_loopback(tmp_path):
    case = tmp_path / 'mine'; workbook.new_case(case)
    assert gui.resolve_case(str(case), allow_paths=True) == case.resolve()
    with pytest.raises(ValueError):
        gui.resolve_case(str(case), allow_paths=False)
    with pytest.raises(ValueError):
        gui.resolve_case(str(tmp_path), allow_paths=True)
    gui.make_server('127.0.0.1', 0).server_close()
    assert gui.ALLOW_PATHS
    r = gui.run_case(str(case), 2027, 0, 23)
    assert r['case'] == 'mine' and r['hours'] == 24

def test_year_defaults_to_base_year_and_summary_line(tmp_path, capsys):
    case = tmp_path / 'mine'; out = tmp_path / 'out'; main(['new', str(case)])
    capsys.readouterr()
    assert main([str(case), str(out), '--hours', '0', '5']) == 0
    text = capsys.readouterr().out
    year = json.loads((case / 'case.json').read_text(encoding='utf-8'))['base_year']
    assert (out / f'report_{year}.html').exists()
    line = [l for l in text.splitlines() if l.startswith('load ')][0]
    assert 'unserved' in line and 'mean price' in line and f'report_{year}.html' in line

def test_compare_cli(tmp_path, capsys):
    for n, h in (('a', '5'), ('b', '11')):
        assert main([str(SRC), str(tmp_path / n), '--year', '2027', '--hours', '0', h]) == 0
    capsys.readouterr()
    assert main(['compare', str(tmp_path / 'a'), str(tmp_path / 'b')]) == 0
    out = capsys.readouterr().out
    assert 'Load (MWh)' in out and 'Line losses' in out and '+' in out
    assert main(['compare', str(tmp_path / 'a'), str(tmp_path / 'nope')]) == 2

def test_compare_csv(tmp_path, capsys):
    for n, h in (('a', '5'), ('b', '11')):
        assert main([str(SRC), str(tmp_path / n), '--year', '2027', '--hours', '0', h]) == 0
    capsys.readouterr()
    out_csv = tmp_path / 'cmp.csv'
    assert main(['compare', str(tmp_path / 'a'), str(tmp_path / 'b'), '--csv', str(out_csv)]) == 0
    printed = capsys.readouterr().out
    assert 'Load (MWh)' in printed
    df = pd.read_csv(out_csv)
    assert list(df.columns) == ['metric', 'unit', 'a', 'b', 'diff_b_minus_a', 'pct', 'better']
    assert list(df['metric']) == ['Load', 'Unserved energy', 'Mean price', 'Production cost', 'Curtailment', 'Line losses']
    assert df.loc[0, 'b'] > df.loc[0, 'a'] and df.loc[0, 'diff_b_minus_a'] == pytest.approx(df.loc[0, 'b'] - df.loc[0, 'a'])

def test_check_json_clean(tmp_path, capsys):
    case = tmp_path / 'ok'; workbook.new_case(case)
    assert main(['check', str(case), '--json']) == 0
    assert json.loads(capsys.readouterr().out) == []

def test_check_json_problem(tmp_path, capsys):
    case = tmp_path / 'bad'; workbook.new_case(case)
    g = pd.read_csv(case / 'generators.csv'); g.loc[0, 'node'] = 99; g.to_csv(case / 'generators.csv', index=False)
    assert main(['check', str(case), '--json']) == 1
    rows = json.loads(capsys.readouterr().out)
    assert len(rows) == 1 and rows[0]['file'] == 'generators.csv' and 'not a node' in rows[0]['problem']
    assert {'file', 'row', 'column', 'problem', 'fix'} <= set(rows[0])

def test_run_prints_next_steps_with_real_folder(tmp_path, capsys):
    case = tmp_path / 'mine'; out = tmp_path / 'out dir'; main(['new', str(case)])
    capsys.readouterr()
    assert main([str(case), str(out), '--hours', '0', '5']) == 0
    text = capsys.readouterr().out
    assert 'Next steps:' in text
    q = '"' if sys.platform == 'win32' else "'"
    assert f"open-pcm export-results {q}{out}{q}" in text
    assert f"open-pcm compare {q}{out}{q} OTHER_OUTPUT_FOLDER" in text
    assert text.index('done') < text.index('Next steps:')

def test_next_steps_quoting_per_platform(monkeypatch, capsys):
    from open_pcm.__main__ import _next_steps
    monkeypatch.setattr(sys, 'platform', 'win32')
    _next_steps(r'C:\my out', 2030)
    text = capsys.readouterr().out
    assert 'open-pcm export-results "C:\\my out"' in text and "'" not in text
    _next_steps(r'C:\out', 2030, report=False)
    assert 'open-pcm export-results C:\\out\n' in capsys.readouterr().out
    monkeypatch.setattr(sys, 'platform', 'linux')
    _next_steps('/my out', 2030)
    assert "open-pcm export-results '/my out'" in capsys.readouterr().out

def _bad_case(tmp_path):
    case = tmp_path / 'bad'; workbook.new_case(case)
    g = pd.read_csv(case / 'generators.csv'); g.loc[0, 'node'] = 99; g.to_csv(case / 'generators.csv', index=False)
    return case

def test_run_checks_before_solving(tmp_path, capsys):
    case = _bad_case(tmp_path); out = tmp_path / 'out'
    assert main(['run', str(case), str(out), '--hours', '0', '5']) == 1
    text = capsys.readouterr().out
    assert 'generators.csv' in text and 'Fix' in text
    assert not out.exists()

def test_run_skip_check_bypasses(tmp_path, capsys):
    case = _bad_case(tmp_path)
    try: main(['run', str(case), str(tmp_path / 'out'), '--hours', '0', '5', '--skip-check'])
    except Exception: pass
    assert 'Not solving' not in capsys.readouterr().out
