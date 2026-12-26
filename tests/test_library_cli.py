"""open-pcm library: plain and JSON listing of the bundled models."""
import json
from pathlib import Path
from open_pcm.__main__ import main

def test_library_json(capsys):
    assert main(['library', '--json']) == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows
    for r in rows:
        assert set(r) == {'region', 'name', 'buses', 'plants', 'path'}
        assert (Path(r['path']) / 'nodes.csv').is_file()

def test_library_plain(capsys):
    assert main(['library']) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert lines
    for line in lines:
        region, name, buses, plants, path = line.split('\t')
        assert buses.endswith(' buses') and plants.endswith(' plants')
        assert Path(path).is_dir()
