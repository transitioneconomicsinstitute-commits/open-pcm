"""open-pcm doctor: all OK, and a missing optional dependency is a WARN, not a FAIL."""
import builtins, json
from open_pcm.__main__ import main

def test_doctor_all_ok(capsys, tmp_path, monkeypatch):
    monkeypatch.setenv('HOME', str(tmp_path)); monkeypatch.setenv('USERPROFILE', str(tmp_path))
    assert main(['doctor', '--json']) == 0
    rows = json.loads(capsys.readouterr().out)
    assert {r['check'] for r in rows} >= {'python', 'open-pcm', 'solver', 'excel', 'gui', 'results folder', 'bundled example'}
    assert all(r['status'] in ('OK', 'WARN') for r in rows)

def test_doctor_missing_openpyxl_warns(capsys, tmp_path, monkeypatch):
    monkeypatch.setenv('HOME', str(tmp_path)); monkeypatch.setenv('USERPROFILE', str(tmp_path))
    real = builtins.__import__
    def fake(name, *a, **k):
        if name == 'openpyxl': raise ImportError('no openpyxl')
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, '__import__', fake)
    monkeypatch.delitem(__import__('sys').modules, 'openpyxl', raising=False)
    assert main(['doctor']) == 0
    out = capsys.readouterr().out
    assert 'WARN  excel' in out and 'FAIL' not in out and 'open-pcm[excel]' in out
