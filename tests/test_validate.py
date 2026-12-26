import shutil, pandas as pd, pytest
from pathlib import Path
import open_pcm as P
from open_pcm import validate as V

CASE=Path(__file__).resolve().parents[1]/'open_pcm'/'examples'/'synthetic_4node'

def copy(tmp_path):
    d=tmp_path/'case'; shutil.copytree(CASE,d); return d

def edit(d,f,fn):
    df=pd.read_csv(d/f); df=fn(df); df.to_csv(d/f,index=False)

def problems(d):
    with pytest.raises(P.CaseError) as e: P.Case(str(d))
    return e.value.problems

def test_example_is_clean():
    assert P.check_case(P.Case(str(CASE)))==[]

def test_unknown_generator_node(tmp_path):
    d=copy(tmp_path); edit(d,'generators.csv',lambda g: g.assign(node=g.node.where(g.index!=0,99)))
    p=problems(d)
    assert len(p)==1 and 'generators.csv row 2' in p[0] and 'node=99' in p[0]

def test_branch_problems_are_all_reported(tmp_path):
    d=copy(tmp_path)
    def bad(b):
        b.loc[0,'x_pu']=0; b.loc[1,'to']=42; return b
    edit(d,'branches.csv',bad)
    p=problems(d)
    assert any('x_pu must be > 0' in s for s in p)
    assert any('to=42' in s for s in p)

def test_missing_profile_column(tmp_path):
    d=copy(tmp_path)
    edit(d,'generators.csv',lambda g: g.assign(profile=g.profile.where(g.type=='thermal','sun')))
    assert any("profile 'sun'" in s for s in problems(d))

def test_unknown_type_and_missing_column(tmp_path):
    d=copy(tmp_path); edit(d,'generators.csv',lambda g: g.assign(type=g.type.replace('thermal','nuclear')))
    assert any("type='nuclear'" in s for s in problems(d))
    d2=tmp_path/'c2'; shutil.copytree(CASE,d2); edit(d2,'branches.csv',lambda b: b.drop(columns='MVA'))
    assert len(problems(d2))==1 and problems(d2)[0].startswith('branches.csv is missing column(s): MVA')

def test_short_profiles_and_bad_cf(tmp_path):
    d=copy(tmp_path)
    edit(d,'profiles.csv',lambda p: p.iloc[:100])
    assert any('8760 rows, got 100' in s for s in problems(d))
    d2=tmp_path/'c2'; shutil.copytree(CASE,d2)
    edit(d2,'profiles.csv',lambda p: p.assign(solar=p.solar*5))
    assert any('solar must be between 0 and 1' in s for s in problems(d2))

def test_validate_can_be_skipped(tmp_path):
    d=copy(tmp_path); edit(d,'generators.csv',lambda g: g.assign(node=99))
    c=P.Case(str(d),validate=False)
    assert P.check_case(c)

def test_friendly_unknown_bus_negative_capacity_missing_column(tmp_path):
    d=copy(tmp_path)
    edit(d,'generators.csv',lambda g: g.assign(node=g.node.where(g.index!=0,99),mw=g.mw.where(g.index!=1,-5)))
    d2=tmp_path/'c2'; shutil.copytree(CASE,d2); edit(d2,'branches.csv',lambda b: b.drop(columns=['x_pu']))
    p=P.check_case(P.Case(str(d),validate=False))+P.check_case(P.Case(str(d2),validate=False))
    assert any('generators.csv row 2' in s and 'node=99' in s and 'Fix:' in s for s in p)
    assert any('generators.csv row 3' in s and 'mw must be >= 0' in s and 'Fix:' in s for s in p)
    assert any('branches.csv is missing column' in s and 'x_pu' in s and 'Fix:' in s for s in p)
    text=P.validate.format_problems(p)
    assert text.splitlines()[-1]==f'{len(p)} problems found.' and 'generators.csv (2):' in text


def test_row_problems_name_row_and_column(tmp_path):
    import shutil
    d = tmp_path / 'c'; shutil.copytree(CASE, d)
    g = pd.read_csv(d / 'generators.csv'); g.loc[2, 'node'] = 999; g.to_csv(d / 'generators.csv', index=False)
    probs = P.check_case(P.Case(str(d), validate=False))
    msg = [p for p in probs if p.startswith('generators.csv row 4')]
    assert msg and ', column node' in msg[0] and 'Fix:' in msg[0]
    rows = V.problem_rows(probs)
    r = [x for x in rows if x['row'] == 4][0]
    assert (r['file'], r['column']) == ('generators.csv', 'node') and r['fix']
    assert V.problem_rows(['case.json: shed_frac must be a number'])[0]['row'] is None
