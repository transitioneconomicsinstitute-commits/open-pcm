"""Every packaged library model must open the way the GUI opens it."""
import pytest
from open_pcm import Case, gui, library

MODELS = [m['path'] for m in library.list_models() if m['readonly']]
IDS = [m.replace('\\', '/').split('/')[-1] for m in MODELS]


def test_library_not_empty():
    assert MODELS


@pytest.mark.parametrize('path', MODELS, ids=IDS)
def test_metadata_loads(path):
    case = Case(path, validate=False)
    info = library.describe(path)
    assert info['name']
    assert len(case.nodes) > 0 and len(case.generators) > 0
    assert info['nodes'] == len(case.nodes)


@pytest.mark.slow
@pytest.mark.parametrize('path', MODELS, ids=IDS)
def test_gui_open_and_check(path):
    out = gui.open_model(path)
    assert out['info']['name'] and out['config'] is not None
    print(f"{out['info']['name']}: {len(out['problems'])} problem(s)")
