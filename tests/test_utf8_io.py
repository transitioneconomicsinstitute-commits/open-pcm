import json
from pathlib import Path
import pandas as pd
from open_pcm import library, workbook

NAME = 'Zürich–Ost'

def test_non_ascii_names_round_trip(tmp_path):
    folder = tmp_path / 'c'
    workbook.new_case(folder)
    library.write_table(folder, 'nodes', [[1, NAME, 10, NAME]], ['node', 'name', 'peak_MW', 'zone'])
    library.write_config(folder, dict(base_year=2026, title=NAME))
    (folder / 'conversion_notes.md').write_text(NAME + '\n', encoding='utf-8')
    df = pd.read_csv(folder / 'nodes.csv')
    assert df['name'][0] == NAME and df['zone'][0] == NAME
    assert json.loads((folder / 'case.json').read_text(encoding='utf-8'))['title'] == NAME
    assert (folder / 'conversion_notes.md').read_bytes().decode('utf-8').strip() == NAME
