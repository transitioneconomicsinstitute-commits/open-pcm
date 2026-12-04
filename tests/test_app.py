"""Model library, file explorer, editing and the dashboard payload."""
import json, shutil
from pathlib import Path
import pytest
import open_pcm as P
from open_pcm import gui, library

EX = Path(__file__).resolve().parents[1] / 'open_pcm' / 'examples' / 'synthetic_4node'

@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv('OPEN_PCM_HOME', str(tmp_path / 'home'))
    monkeypatch.setattr(gui, 'ALLOW_PATHS', True)
    return tmp_path / 'home'

def test_library_lists_packaged_models(home):
    models = library.list_models()
    paths = [m['path'] for m in models]
    assert str(EX.resolve()) in paths
    ex = next(m for m in models if m['path'] == str(EX.resolve()))
    assert ex['readonly'] and ex['nodes'] == 4

def test_packaged_library_models_are_valid():
    lib = Path(library.PKG) / 'library'
    found = [p.parent for p in lib.rglob('nodes.csv')] if lib.is_dir() else []
    for folder in found:
        assert P.check_case(P.Case(str(folder), validate=False)) == [], folder

def test_copy_edit_and_run(home):
    out = gui.copy_model(str(EX), 'My test')
    path = out['path']
    assert Path(path).parent == library.workspace() and not library.is_packaged(path)
    m = gui.open_model(path)
    assert not m['info']['readonly'] and m['problems'] == []
    t = m['tables']['generators']
    i = t['columns'].index('mw'); t['rows'][0][i] = 999
    r = gui.save_table(path, 'generators', t['columns'], t['rows'])
    assert r['problems'] == [] and P.Case(path).generators.mw.iloc[0] == 999
    cfg = m['config']; cfg['reserve_up_frac'] = 0.05
    gui.save_config(path, cfg)
    res = gui.run_case(path, 2027, 0, 23, save=True)
    d = res['dashboard']
    assert set(d['mix']) >= {'thermal', 'load', 'unserved'} and len(d['mean_price']) == 24
    assert 'reserve' in d and d['summary']['hours'] == 24
    assert Path(res['saved_to'], 'report_2027.html').is_file()
    assert gui.location_series(res['run_id'], '1')['values']

def test_packaged_models_are_read_only(home):
    with pytest.raises(PermissionError):
        library.write_table(EX, 'nodes', [[1, 'a', 1]], ['node', 'name', 'peak_MW'])

def test_copy_refuses_existing(home):
    gui.copy_model(str(EX), 'twice')
    with pytest.raises(FileExistsError):
        gui.copy_model(str(EX), 'twice')

def test_browse(home, tmp_path):
    shutil.copytree(EX, tmp_path / 'cases' / 'mine')
    (tmp_path / 'cases' / 'book.xlsx').write_bytes(b'')
    b = gui.browse(str(tmp_path / 'cases'))
    kinds = {e['name']: e['kind'] for e in b['entries']}
    assert kinds == {'mine': 'case', 'book.xlsx': 'workbook'}
    assert gui.browse(str(tmp_path / 'cases' / 'mine'))['is_case']

def test_browse_and_edit_need_loopback(monkeypatch, tmp_path):
    monkeypatch.setattr(gui, 'ALLOW_PATHS', False)
    with pytest.raises(PermissionError):
        gui.browse(str(tmp_path))
    with pytest.raises(PermissionError):
        gui.copy_model(str(EX), 'x')
    # packaged models still open read-only
    assert gui.open_model(str(EX))['info']['readonly']

def test_dashboard_map_with_coordinates(home, tmp_path):
    d = tmp_path / 'geo'; shutil.copytree(EX, d)
    import pandas as pd
    n = pd.read_csv(d / 'nodes.csv'); n['lat'] = [1, 2, 3, 4]; n['lon'] = [5, 6, 7, 8]; n.to_csv(d / 'nodes.csv', index=False)
    res = gui.run_case(str(d), 2027, 0, 11)
    m = res['dashboard']['map']
    assert len(m['nodes']) == 4 and m['lines'] and all('path' in l for l in m['lines'])

def test_run_with_unit_commitment_switch(home):
    ex = str(Path(gui.__file__).parent / 'examples' / 'synthetic_4node')
    args = gui.parse_run(dict(case=ex, year=2027, start=0, end=23, unit_commitment=True))
    assert args['unit_commitment'] is True
    res = gui.run_case(**args)
    assert 'commitment' in res['dashboard']['summary']


def test_run_controls_and_pool_summary(home):
    args=gui.parse_run(dict(case=str(EX),year=2026,start=0,end=23,blocks=24,lookahead=168,
                            detail_hours=48,terminal_policy='initial',market_pools={'NE':'Pool','SW':'Pool'},pool_area_column='zone'))
    args['unit_commitment']=True
    r=gui.run_case(**args)
    assert r['hours']==24 and r['dashboard']['pools'][0]['pool']=='Pool'
    case,result=gui.RUNS[r['run_id']]
    assert result['meta']['lookahead_hours']==168
    assert result['meta']['detail_hours']==48
    assert result['meta']['final_state']['next_hour']==24
    assert len(r['dashboard']['pools'])==1


@pytest.mark.parametrize('field,value',[('lookahead',-1),('lookahead',1.5),('detail_hours',0),('detail_hours',2.5),('terminal_policy','missing'),('market_pools',{'NE':''})])
def test_bad_chronology_request(field,value):
    body=dict(case=str(EX),year=2026);body[field]=value
    with pytest.raises(ValueError): gui.parse_run(body)


def test_saved_pool_setup_and_full_detail_override(home):
    out=gui.copy_model(str(EX),'Pool setup')
    path=out['path'];cfg=gui.open_model(path)['config']
    cfg.update(decision_hours=24,lookahead_hours=168,detail_hours=48,market_pools={'NE':'Pool','SW':'Pool'},pool_area_column='zone')
    assert gui.save_config(path,cfg)['problems']==[]
    body=dict(case=path,year=2026,start=0,end=23,detail_hours=None)
    result=gui.run_case(**gui.parse_run(body))
    _,r=gui.RUNS[result['run_id']]
    assert r['meta']['lookahead_hours']==168
    assert r['meta']['detail_hours'] is None
    assert r['meta']['market_pools']=={'NE':'Pool','SW':'Pool'}
    assert len(result['dashboard']['pools'])==1
