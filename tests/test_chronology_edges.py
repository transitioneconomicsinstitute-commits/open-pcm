"""Valid cases that must solve, and solve the hours that were asked for."""
import json
import numpy as np, pandas as pd, pytest
from open_pcm.case import Case
from open_pcm.run import dispatch

quiet=lambda *a,**k:None
BASE=dict(name='base',node=1,type='thermal',mw=200,heat_rate=10,fuel_usd_mmbtu=3,vom=0)

def make(tmp_path, gens, load, cfg=None, storage=None, **profiles):
    pd.DataFrame([dict(node=1,name='a',peak_MW=100)]).to_csv(tmp_path/'nodes.csv',index=False)
    pd.DataFrame(gens).to_csv(tmp_path/'generators.csv',index=False)
    pd.DataFrame(columns=['from','to','MVA','x_pu','name']).to_csv(tmp_path/'branches.csv',index=False)
    pd.DataFrame(dict(load=load,**profiles)).to_csv(tmp_path/'profiles.csv',index=False)
    (tmp_path/'case.json').write_text(json.dumps(dict(base_year=2026,**(cfg or {}))), encoding='utf-8')
    if storage: pd.DataFrame(storage).to_csv(tmp_path/'storage.csv',index=False)
    return Case(str(tmp_path))

@pytest.mark.parametrize('mode',['nodal','zonal'])
def test_separate_hours_are_the_hours_solved(tmp_path, mode):
    load=np.full(8760,.5); load[100]=.9; load[200]=.7
    case=make(tmp_path,[BASE],load,cfg=dict(zones={'1':'A'}))
    out=dispatch(case,2026,hours=[0,100,200],mode=mode,log=quiet)
    assert out['price'].hour.tolist()==[0,100,200]
    assert out['use'].load_MWh.sum()==pytest.approx(210)

def test_hydro_minimum_fits_each_period_budget(tmp_path):
    inflow=np.ones(8760); inflow[24:48]=.01
    hydro=dict(name='h',node=1,type='hydro',mw=50,energy_mwh_year=219000,min_mw=20,must_run=True,profile='inflow',vom=0)
    case=make(tmp_path,[BASE,hydro],np.full(8760,.5),inflow=inflow)
    out=dispatch(case,2026,hours=np.arange(24),blocks=24,lookahead=24,log=quiet)
    assert out['gen'].set_index('name').MWh['h']>=20*24-1e-6

def peaker(**kw):
    return [dict(BASE,mw=40,commit=0),
            dict(BASE,name='u',mw=80,heat_rate=15,min_mw=20,min_up_h=12,profile='av',commit=1,**kw)]

def evening():
    load=np.full(8760,.3); load[20:24]=.9
    return load

def test_outage_ends_a_minimum_run_carried_over_a_join(tmp_path):
    av=np.ones(8760); av[24:]=0
    case=make(tmp_path,peaker(),evening(),cfg=dict(unit_commitment=True),av=av)
    out=dispatch(case,2026,hours=np.arange(48),blocks=24,log=quiet)
    assert out['gen'].set_index('name').MWh['u']==pytest.approx(200,abs=40)

@pytest.mark.parametrize('derate_at',[24,26])
def test_derate_may_outpace_the_ramp_limit(tmp_path, derate_at):
    av=np.ones(8760); av[derate_at:]=.3
    case=make(tmp_path,peaker(ramp_down_mw=5),evening(),cfg=dict(unit_commitment=True),av=av)
    dispatch(case,2026,hours=np.arange(48),blocks=24,log=quiet)

def test_storage_alone_is_solved_exactly(tmp_path):
    h=np.arange(8760); load=.55+.25*np.sin(2*np.pi*(h-9)/24)
    gens=[dict(BASE,name=f'g{i}',mw=12,heat_rate=6+i) for i in range(10)]
    store=[dict(name=f's{i}',node=1,mw=4+i,mwh=16+4*i,efficiency=.85+.01*i,initial_mwh=0,vom=0) for i in range(5)]
    case=make(tmp_path,gens,load,storage=store)
    out=dispatch(case,2026,hours=np.arange(168),log=quiet)
    cost=sum(g['heat_rate']*3*m for g,m in zip(gens,out['gen'].MWh))
    case.cfg['uc_mip_gap']=1e-9
    tight=dispatch(case,2026,hours=np.arange(168),log=quiet)
    assert cost==pytest.approx(sum(g['heat_rate']*3*m for g,m in zip(gens,tight['gen'].MWh)),rel=1e-7)
    st=out['storage']; assert np.minimum(st.charge_mw,st.discharge_mw).max()<1e-4


@pytest.mark.parametrize('new_capacity,expected',[(80,55),(40,40)])
def test_derate_exception_only_applies_when_capacity_forces_the_drop(tmp_path,new_capacity,expected):
    load=np.full(8760,.35);load[0]=.6
    av=np.ones(8760);av[1:]=new_capacity/100
    g=dict(BASE,mw=100,min_mw=1,profile='av',ramp_down_mw=5,initial_on=1,
           initial_state_hours=1,initial_mw=60,min_up_h=4)
    case=make(tmp_path,[g],load,cfg=dict(unit_commitment=True),av=av)
    result=dispatch(case,2026,[0,1],log=quiet)
    assert result['gen_hourly'].thermal.tolist()==pytest.approx([60,expected])
