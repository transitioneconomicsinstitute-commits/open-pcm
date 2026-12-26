"""open-pcm info: short case summary on the bundled example."""
import json
from pathlib import Path
import open_pcm
from open_pcm.__main__ import main

EX = str(Path(open_pcm.__file__).parent / 'examples' / 'synthetic_4node')

def test_info_plain(capsys):
    assert main(['info', EX]) == 0
    out = capsys.readouterr().out
    assert 'Buses: 4' in out and 'Lines:' in out and 'thermal' in out and 'peak' in out and '2026' in out

def test_info_json(capsys):
    assert main(['info', EX, '--json']) == 0
    d = json.loads(capsys.readouterr().out)
    assert d['buses'] == 4 and d['years'] == [2026] and d['peak_load_mw'] > 0 and d['load_hours'] > 0
    assert sum(p['count'] for p in d['plants']) == d['plants_total']['count']

def test_info_missing_case(capsys, tmp_path):
    assert main(['info', str(tmp_path / 'nope')]) == 2
    assert 'Cannot read case' in capsys.readouterr().err
