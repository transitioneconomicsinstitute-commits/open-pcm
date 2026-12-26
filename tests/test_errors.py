from open_pcm.errors import explain_error, GENERIC
from open_pcm.validate import CaseError

def test_infeasible():
    r = explain_error(RuntimeError('Model is infeasible'))
    assert 'No dispatch meets demand' in r['help'] and r['detail'] == 'Model is infeasible'

def test_missing_file():
    assert 'not found' in explain_error(FileNotFoundError('x.csv')).get('help')

def test_memory_and_solver():
    assert 'memory' in explain_error(MemoryError()).get('help')
    assert 'solver' in explain_error('HiGHS failed').get('help').lower()

def test_case_error():
    assert 'case inputs' in explain_error(CaseError('bad bus')).get('help')

def test_unknown_falls_back():
    assert explain_error(KeyError('zzz'))['help'] == GENERIC
    assert explain_error('')['help'] == GENERIC
