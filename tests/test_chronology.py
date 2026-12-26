"""Chronological operating constraints and retained-window accounting."""
import json
import numpy as np
import pandas as pd
import pytest
import open_pcm as P
from open_pcm.model import build, solve, terminal_commitment
from test_blocks import write_case, tank_case

QUIET=lambda *a:None

def one_bus(tmp_path, load, gens=None, storage=None):
    if gens is None:
        gens=[dict(name='Gas',node=1,type='thermal',mw=10,heat_rate=1,fuel_usd_mmbtu=10,vom=0,profile='')]
    folder=write_case(tmp_path/'case',[dict(node=1,name='Bus',peak_MW=10,zone='A')],gens,storage)
    p=pd.read_csv(folder/'profiles.csv'); p.loc[:len(load)-1,'load']=load
    for asset in storage or []:
        if asset.get('availability_profile'): p[asset['availability_profile']]=1.
    p.to_csv(folder/'profiles.csv',index=False)
    return P.Case(folder)

def dispatch(c,n,**kw):
    return P.dispatch(c,2026,range(n),log=QUIET,**kw)

@pytest.mark.parametrize('mode',['nodal','zonal','zonal-nodal'])
def test_minimum_up_time_survives_midnight(tmp_path,mode):
    c=one_bus(tmp_path,[0]*8)
    c.cfg['unit_commitment']=True
    c.generators=c.generators.assign(min_mw=5,min_up_h=4,initial_on=1,initial_state_hours=1,initial_mw=5)
    r=dispatch(c,6,blocks=1,mode=mode)
    assert r['gen'].iloc[0].hours_on==pytest.approx(3)
    assert r['gen'].iloc[0].starts==0
    assert r['gen'].iloc[0].MWh==pytest.approx(15)
    assert r['meta']['final_state']['commitment']['Gas']['hours_in_state']==3

def test_start_at_first_hour_is_charged_once(tmp_path):
    c=one_bus(tmp_path,[1]*6); c.cfg['unit_commitment']=True
    c.generators=c.generators.assign(start_usd=100,min_up_h=3)
    r=dispatch(c,6,blocks=2,lookahead=2)
    assert r['gen'].iloc[0].starts==pytest.approx(1)
    assert r['gen'].iloc[0].start_cost_usd==pytest.approx(100)
    assert r['gen'].iloc[0].MWh==pytest.approx(60)
    assert r['price'].hour.tolist()==list(range(6))

def test_minimum_down_time_and_ramp_cross_boundary(tmp_path):
    c=one_bus(tmp_path,[1]*5); c.cfg['unit_commitment']=True
    c.generators=c.generators.assign(min_down_h=3,initial_on=0,initial_state_hours=1)
    r=dispatch(c,4,blocks=1)
    assert r['use'].unserved_MWh.sum()==pytest.approx(20)
    c.generators=c.generators.assign(min_down_h=1,initial_on=1,initial_state_hours=5,initial_mw=2,ramp_up_mw=2)
    r=dispatch(c,3,blocks=1)
    assert r['gen_hourly'].thermal.tolist()==pytest.approx([4,6,8])

@pytest.mark.parametrize('mode',['nodal','zonal','zonal-nodal'])
def test_storage_looks_past_retained_block(tmp_path,mode):
    st=[dict(name='Battery',node=1,mw=20,mwh=20,efficiency=1,initial_mwh=0,vom=0.01)]
    c=one_bus(tmp_path,[0,1,1,0,0],storage=st)
    c.generators.loc[0,'mw']=20; c.generators['profile']='available'
    c.profiles['available']=0.; c.profiles.loc[0,'available']=1
    blind=dispatch(c,3,blocks=1,mode=mode)
    aware=dispatch(c,3,blocks=1,lookahead=2,detail_hours=2,mode=mode)
    assert blind['use'].unserved_MWh.sum()==pytest.approx(20)
    assert aware['use'].unserved_MWh.sum()==pytest.approx(0,abs=1e-5)
    assert aware['storage'].charge_mw.sum()==pytest.approx(20)
    assert aware['storage'].discharge_mw.sum()==pytest.approx(20)
    assert len(aware['price'])==3
    assert aware['gen'].MWh.sum()==pytest.approx(20)
    assert aware['meta']['final_state']['storage']['Battery']==pytest.approx(0)

def test_terminal_target_prevents_free_end_energy(tmp_path):
    c=P.Case(tank_case(tmp_path/'tank'))
    free=dispatch(c,2,blocks=1)
    target=dispatch(c,2,blocks=1,lookahead=1,terminal_policy='initial')
    assert free['storage'].soc_mwh.iloc[-1]==pytest.approx(0)
    assert target['storage'].soc_mwh.iloc[-1]==pytest.approx(10)
    assert target['gen'].MWh.sum()==pytest.approx(20)

def test_no_simultaneous_charge_discharge_at_negative_prices(tmp_path):
    st=[dict(name='Battery',node=1,mw=10,mwh=10,efficiency=.8,initial_mwh=10,vom=0)]
    c=one_bus(tmp_path,[0,0],storage=st)
    c.interchange=pd.DataFrame([dict(name='Grid',node=1,import_mw=100,export_mw=0,price_usd_mwh=-100)])
    r=dispatch(c,2,terminal_policy='initial')
    assert np.max(np.minimum(r['storage'].charge_mw,r['storage'].discharge_mw))<1e-6
    assert r['interchange'].import_MWh.sum()==pytest.approx(0,abs=1e-6)

def test_storage_reserve_has_sustained_energy(tmp_path):
    st=[dict(name='Battery',node=1,mw=10,mwh=10,efficiency=1,initial_mwh=5,vom=0)]
    c=one_bus(tmp_path,[0],storage=st); c.generators.loc[0,'mw']=0
    c.cfg.update(reserve_up_mw=10,reserve_duration_h=2)
    r=dispatch(c,1)
    assert r['reserve'].held_MW.iloc[0]==pytest.approx(2.5)
    assert r['reserve'].shortfall_MW.iloc[0]==pytest.approx(7.5)

def test_weekly_tail_reports_only_retained_hours(tmp_path):
    c=one_bus(tmp_path,[1]*200);c.cfg['unit_commitment']=True
    c.generators=c.generators.assign(start_usd=100)
    r=dispatch(c,24,blocks=24,lookahead=168,detail_hours=48)
    assert len(r['price'])==24 and r['gen'].MWh.sum()==pytest.approx(240)
    assert r['gen'].iloc[0].starts==1
    assert r['meta']['lookahead_hours']==168
    assert r['meta']['tail_method']=='relaxed commitment'
    assert r['meta']['final_state']['commitment']['Gas']['hours_in_state']==24

@pytest.mark.parametrize('kw',[{'lookahead':-1},{'lookahead':1.5},{'blocks':24,'detail_hours':12},{'terminal_policy':'bogus'}])
def test_invalid_windows_fail_before_solving(tmp_path,kw):
    with pytest.raises(ValueError): dispatch(one_bus(tmp_path,[1]*24),24,**kw)


def test_checkpoint_resume_preserves_starts_and_state(tmp_path):
    c=one_bus(tmp_path,[1]*8);c.cfg['unit_commitment']=True
    c.generators=c.generators.assign(start_usd=100,min_up_h=5)
    first=dispatch(c,3,blocks=1)
    state=first['meta']['final_state']
    resumed=P.dispatch(c,2026,range(3,6),blocks=1,initial_state=state,log=QUIET)
    assert first['gen'].iloc[0].starts==1 and resumed['gen'].iloc[0].starts==0
    assert resumed['meta']['final_state']['commitment']['Gas']['hours_in_state']==6
    with pytest.raises(ValueError,match='next_hour'):
        P.dispatch(c,2026,range(4,6),initial_state=state,log=QUIET)


def test_separate_efficiencies_and_standing_loss(tmp_path):
    st=[dict(name='Battery',node=1,mw=10,mwh=10,charge_efficiency=.8,discharge_efficiency=.9,
             initial_mwh=5,standing_loss_per_h=.01,vom=0)]
    c=one_bus(tmp_path,[1,1],storage=st)
    r=dispatch(c,2,blocks=1)
    previous=5
    for rec in r['storage'].to_dict('records'):
        expected=.99*previous+.8*rec['charge_mw']-rec['discharge_mw']/.9
        assert rec['soc_mwh']==pytest.approx(expected,abs=1e-6)
        previous=rec['soc_mwh']


def test_storage_availability_and_asymmetric_power(tmp_path):
    st=[dict(name='Battery',node=1,mw=10,mwh=10,charge_mw=2,discharge_mw=5,initial_mwh=10,
             availability_profile='battery_available',vom=0)]
    c=one_bus(tmp_path,[1,1],storage=st);c.profiles['battery_available']=1.
    c.profiles.loc[0,'battery_available']=0.
    r=dispatch(c,2)
    assert r['storage'].discharge_mw.tolist()==pytest.approx([0,5])
    assert r['storage'].charge_mw.max()<=2


def test_reserve_cannot_count_energy_not_yet_charged(tmp_path):
    st=[dict(name='Battery',node=1,mw=10,mwh=20,initial_mwh=0,efficiency=1,vom=0)]
    c=one_bus(tmp_path,[0],storage=st); c.cfg.update(reserve_up_mw=20)
    c.generators['reserve_mw']=0
    r=dispatch(c,1)
    row=r['storage'].iloc[0]
    # At the start of the hour the battery is empty. Its only upward response is stopping charge.
    assert r['reserve'].held_MW.iloc[0]<=row.charge_mw+1e-6


def test_partial_retained_results_include_only_earned_wheeling(tmp_path):
    from test_pools import western_case
    c=western_case(tmp_path)
    r=P.dispatch(c,2026,range(2),blocks=1,lookahead=168,detail_hours=1,log=QUIET)
    assert r['wheeling'].MWh.sum()==pytest.approx(6)
    assert r['wheeling'].usd.sum()==pytest.approx(30)
    assert r['flows'].congested_h.sum()==2


def test_year_end_truncates_lookahead_without_wrapping(tmp_path):
    c=one_bus(tmp_path,[1]*2)
    r=P.dispatch(c,2026,range(8758,8760),blocks=1,lookahead=168,detail_hours=1,log=QUIET)
    assert r['price'].hour.tolist()==[8758,8759]
    assert r['meta']['final_state']['next_hour']==8760


def test_lookahead_does_not_spend_future_hydro_budget_repeatedly(tmp_path):
    c=one_bus(tmp_path,[1]*200)
    hydro=dict(name='Hydro',node=1,type='hydro',mw=10,energy_mwh_year=8760,vom=0,profile='')
    c.generators=pd.concat([c.generators,pd.DataFrame([hydro])],ignore_index=True)
    r=dispatch(c,4,blocks=1,lookahead=168,detail_hours=1)
    assert r['gen'].set_index('name').loc['Hydro','MWh']==pytest.approx(4)
    assert r['gen'].set_index('name').loc['Gas','MWh']==pytest.approx(36)


@pytest.mark.parametrize('accept',[None,.01])
def test_time_limited_commitment_is_not_hidden_by_price_solve(tmp_path,monkeypatch,accept):
    import highspy
    real=highspy.Highs
    calls=[]
    class TimeLimited:
        def __init__(self): self.solver=real()
        def __getattr__(self,name): return getattr(self.solver,name)
        def modelStatusToString(self,status): return 'Time limit reached'
    def factory():
        calls.append(1)
        return TimeLimited() if len(calls)==1 else real()
    monkeypatch.setattr(highspy,'Highs',factory)
    c=one_bus(tmp_path,[1]);c.cfg['unit_commitment']=True
    if accept is None:
        with pytest.raises(RuntimeError,match='Time limit reached'): dispatch(c,1)
    else:
        r=dispatch(c,1,accept_gap=accept)
        assert r['meta']['status']=='Time limit reached' and r['meta']['flagged']
        assert len(calls)==2  # commitment plus fixed-integer pricing


def test_cli_window_and_checkpoint_roundtrip(tmp_path):
    import subprocess,sys
    c=one_bus(tmp_path,[1]*12);c.cfg['unit_commitment']=True
    c.generators=c.generators.assign(start_usd=100,min_up_h=5)
    c.generators.to_csv(c.path/'generators.csv',index=False)
    (c.path/'case.json').write_text(json.dumps(c.cfg), encoding='utf-8')
    first=tmp_path/'first';second=tmp_path/'second'
    base=[sys.executable,'-m','open_pcm',str(c.path)]
    subprocess.run(base+[str(first),'--year','2026','--hours','0','1','--blocks','1','--lookahead','2','--detail-hours','2'],check=True,capture_output=True)
    subprocess.run(base+[str(second),'--year','2026','--hours','2','3','--blocks','1','--initial-state',str(first/'meta.json')],check=True,capture_output=True)
    assert pd.read_csv(first/'generation_2026.csv').starts.sum()==1
    assert pd.read_csv(second/'generation_2026.csv').starts.sum()==0
    assert json.loads((second/'meta.json').read_text(encoding='utf-8'))['final_state']['next_hour']==4
