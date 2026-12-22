"""Commercial pools retain the physical network and its trade costs."""
import pandas as pd
import numpy as np
import pytest
import open_pcm as P
from open_pcm.run import pool_mapping
from test_blocks import write_case


def western_case(tmp_path):
    nodes=[dict(node=1,name='North',peak_MW=0,zone='NW'),dict(node=2,name='South',peak_MW=10,zone='SW')]
    gens=[dict(name='Cheap',node=1,type='thermal',mw=20,heat_rate=1,fuel_usd_mmbtu=10,vom=0,profile=''),
          dict(name='Local',node=2,type='thermal',mw=20,heat_rate=1,fuel_usd_mmbtu=100,vom=0,profile='')]
    folder=write_case(tmp_path/'west',nodes,gens,None)
    pd.DataFrame([dict(name='Tie',**{'from':1,'to':2},MVA=3,x_pu=.1,loss_pct=10)]).to_csv(folder/'branches.csv',index=False)
    c=P.Case(folder);c.wheeling=pd.DataFrame([dict(a='NW',b='SW',usd_mwh=5)])
    return c


def test_grouping_keeps_congestion_losses_and_wheeling(tmp_path):
    c=western_case(tmp_path); c.cfg['line_losses']='branch'
    baseline=P.dispatch(c,2026,range(2),log=lambda *a:None)
    c.cfg['market_pools']={'NW':'Western pool','SW':'Western pool'}
    r=P.dispatch(c,2026,range(2),blocks=1,lookahead=1,log=lambda *a:None)
    pd.testing.assert_frame_equal(baseline['gen'],r['gen'])
    assert r['flows'].fwd_MWh.sum()==pytest.approx(6)
    assert r['wheeling'].usd.sum()==pytest.approx(30)
    assert r['pool_positions'].internal_losses_MW.sum()==pytest.approx(.6)
    assert np.abs(r['pool_positions'].net_export_MW).max()<1e-6
    assert r['pool_positions'].pool.unique().tolist()==['Western pool']
    assert P.summary(c,r,2026)['pools'][0]['load_MWh']==20
    assert P.summary(c,r,2026)['production_cost_usd']==pytest.approx(1550)


def test_separate_pools_receive_loss_adjusted_trade(tmp_path):
    c=western_case(tmp_path);c.cfg['market_pools']={'NW':'Northern pool'};c.cfg['line_losses']='branch'
    r=P.dispatch(c,2026,range(1),log=lambda *a:None)
    pp=r['pool_positions'].set_index('pool')
    assert pp.loc['Northern pool','net_export_MW']==pytest.approx(3)
    assert pp.loc['SW','net_export_MW']==pytest.approx(-2.7)
    assert r['use'].unserved_MWh.sum()==pytest.approx(0)


def test_pools_show_losses_carried_in_demand(tmp_path):
    c=western_case(tmp_path);c.cfg['market_pools']={'NW':'Northern pool'}
    pp=P.dispatch(c,2026,range(1),log=lambda *a:None)['pool_positions'].set_index('pool')
    # The tie carries 3 MW and loses 0.3, half at each end. Net exports cancel because the tie itself is lossless.
    assert pp.internal_losses_MW.tolist()==pytest.approx([.15,.15])
    assert pp.load_MW.tolist()==pytest.approx([0,10])
    assert pp.net_export_MW.tolist()==pytest.approx([3,-3])


def test_wheeling_can_make_trade_uneconomic(tmp_path):
    c=western_case(tmp_path);c.cfg['market_pools']={'NW':'One','SW':'One'}
    c.wheeling.loc[0,'usd_mwh']=100
    r=P.dispatch(c,2026,range(1),log=lambda *a:None)
    assert r['flows'].fwd_MWh.sum()==pytest.approx(0)
    assert r['gen'].set_index('name').loc['Local','MWh']==pytest.approx(10)


@pytest.mark.parametrize('mapping',[{'Missing':'Pool'},{'NW':''},['NW']])
def test_invalid_pool_names_are_rejected(tmp_path,mapping):
    c=western_case(tmp_path); c.cfg['market_pools']=mapping
    with pytest.raises(ValueError): pool_mapping(c)
    assert P.check_case(c)


def test_grouped_zonal_nodal_storage_is_physically_feasible(tmp_path):
    c=western_case(tmp_path);c.cfg.update(unit_commitment=True,market_pools={'NW':'Western','SW':'Western'})
    c.storage=pd.DataFrame([dict(name='B',node=2,mw=5,mwh=10,efficiency=.9,initial_mwh=5,vom=.1)])
    r=P.dispatch(c,2026,range(4),blocks=2,lookahead=2,detail_hours=2,log=lambda *a:None,mode='zonal-nodal')
    assert r['flows'].fwd_MWh.sum()<=12+1e-6
    assert r['storage'].charge_mw.mul(r['storage'].discharge_mw).max()<1e-6
    assert r['price'].hour.tolist()==[0,1,2,3]
    assert len(r['schedule_adjustments'])==4
    assert np.abs(r['pool_positions'].net_export_MW).max()<1e-5
