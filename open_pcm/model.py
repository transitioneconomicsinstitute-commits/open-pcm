"""Nodal production cost model: thermal and renewable plants, DC power flow, unserved energy.
Solved as one LP with HiGHS. Optional storage links the hours. Hydro plants share an energy budget over the
solved hours, plants can have a minimum output, an upward reserve requirement can be co-optimised with energy,
interchange points buy or sell at a given price, flows between regions can pay wheeling charges, regions can have
net export and import limits, and with `unit_commitment` on thermal plants get on/off decisions (a MIP). No expansion.
transport=True drops the DC angles and keeps branch ratings as transfer limits."""
import time, warnings
import numpy as np, pandas as pd
from .lp import LP, within_gap
from .case import num
from . import regions as R
from . import n1_sens, n1_lp

def has_storage(case):
    st=getattr(case,'storage',None)
    return st is not None and len(st)>0

def build(case, hours, year=None, transport=False, injections=None, feas_penalty=None, refs=None, storage_state=None, commitment_state=None, detail_hours=None, terminal_policy="free", budget_hours=None, n1=None):
    """Build a single-block dispatch LP for the given hour-of-year indices.

    transport keeps ratings as transfer limits and skips DC angles.
    injections is MW into each bus, shape (nodes, hours); positive injects. It is must-take: any part the
    network cannot use is must-take surplus at that bus, or a `spill` slack when feas_penalty is set.
    feas_penalty, if set, is the $/MWh cost of shortage and spill slacks. It must be positive.
    refs fixes the angle at each listed bus. The default is the case reference bus.
    storage_state, if set, is name -> starting MWh and overrides storage.csv.
    """
    c=case.cfg; nodes=case.nodes; nid=nodes.node.values.astype(int); ni={b:i for i,b in enumerate(nid)}; N=len(nid)
    H=np.asarray(hours); T=len(H); w=np.ones(T); y=case.cfg['base_year'] if year is None else year
    net_load=case.load(y,H); L=gross_up(case,net_load)
    # Output that has to be taken whatever the price: the only energy that may be surplus, and only at its own bus.
    must=np.maximum(-L,0.)
    if injections is None:
        rhs=L
    else:
        inj=np.asarray(injections,float)
        if inj.shape!=(N,T): raise ValueError(f'injections must have shape {(N,T)}, got {inj.shape}')
        rhs=L-inj
        if feas_penalty is None: must+=np.maximum(inj,0.)
    lp=LP(); bal=lp.rows((N,T),rhs,rhs); units=[]; lines=[]; lossy=lossy_branches(case)
    for g in case.generators.to_dict('records'):
        b=ni[int(g['node'])]; cap=float(g['mw']); t=g['type']
        if t=='thermal':
            cost=(num(g.get('heat_rate'),0)*num(g.get('fuel_usd_mmbtu'),0)+num(g.get('vom'),0))*w
            ub=np.full(T,cap)
            p=g.get('profile')
            if isinstance(p,str) and p and p in case.profiles.columns:
                ub=cap*case.profiles[p].values[H]  # availability: outages, derates, seasonal limits
            commit=_committed(c,g)
            if commit:
                gen=lp.var((T,),cost,0,ub)
                uc=_commit(c,g,lp,gen,ub,min(num(g.get('min_mw'),0),cap),cap,T,w, (commitment_state or {}).get(str(g["name"])), detail_hours)
                # A committed plant is must-take only while its starting state keeps it on. Later the model can shut it down.
                must[b]+=uc['forced_mw']
            else:
                lo=np.minimum(min(held_minimum(c,g),cap),ub); gen=lp.var((T,),cost,lo,ub); must[b]+=lo
                uc=None
        elif t in ('solar','wind'):
            cf=case.profiles[g['profile']].values[H]
            ub=cap*cf; gen=lp.var((T,),num(g.get('vom'),0)*w,0,ub)
        elif t=='hydro':
            budget=hydro_budget(case,g,H)
            # The minimum output cannot need more water than the budget of any decision period.
            step=T if budget_hours is None else min(T,int(budget_hours))
            lo=np.concatenate([np.full(min(T,k+step)-k,min(held_minimum(c,g),cap,
                hydro_budget(case,g,H[k:k+step])/(min(T,k+step)-k))) for k in range(0,T,step)])
            ub=np.full(T,cap); gen=lp.var((T,),num(g.get('vom'),0)*w,lo,ub); must[b]+=lo
            row=lp.rows((1,),-np.inf,budget); lp.a(np.repeat(row,T),gen)
            if budget_hours is not None and budget_hours<T:
                # Allocated hydro budgets cannot be borrowed or donated across the
                # decision periods, including the discarded look-ahead periods.
                for begin in range(0,T,budget_hours):
                    end=min(T,begin+budget_hours)
                    period_budget=hydro_budget(case,g,H[begin:end])
                    row=lp.rows((1,),-np.inf,period_budget); lp.a(np.repeat(row,end-begin),gen[begin:end])
        else:
            raise ValueError(f'core dispatch supports thermal, hydro, solar and wind; got {t!r}')
        lp.a(bal[b],gen); units.append((dict(name=g['name'],bus=int(g['node']),type=t,cap=cap,ub=ub,
                                             reserve=reserve_cap(g,cap),uc=uc if t=='thermal' else None,
                                             budget=hourly_budget(case,g,H) if t=='hydro' else None),gen))
    # Angle variables stay in this position so the default nodal LP is unchanged.
    if not transport:
        th=lp.var((N,T),0,-np.inf,np.inf)
    wtab=R.wheeling_table(case); parents=R.parent_map(case); breg=dict(zip(nid,R.base_regions(case)))
    for r in case.branches.to_dict('records'):
        a_,b_=int(r['from']),int(r['to']); mva=float(r['MVA']); x=float(r['x_pu'])
        wc,pair=R.line_charge(breg.get(a_),breg.get(b_),parents,wtab)
        frac=branch_loss(case,r); loss=frac if lossy else 0.  # losses in demand leave the branch itself lossless
        ia,ib=ni[a_],ni[b_]
        fp=lp.var((T,),(c['flow_cost_usd_mwh']+wc)*w,0,mva); fm=lp.var((T,),(c['flow_cost_usd_mwh']+wc)*w,0,mva)
        if not transport:
            row=lp.rows((T,),0,0); lp.a(row,fp); lp.a(row,fm,-1); lp.a(row,th[ia],-1/x); lp.a(row,th[ib],1/x)
        lp.a(bal[ia],fp,-1); lp.a(bal[ia],fm,1-loss); lp.a(bal[ib],fp,1-loss); lp.a(bal[ib],fm,-1)
        lines.append((a_,b_,mva,r.get('name',f'{a_}-{b_}'),fp,fm,wc,pair,loss,frac))
    if not transport:
        if refs is None: refs=island_refs(nodes,case.branches,int(c['ref_node']))
        for b in refs:
            rr=lp.rows((T,),0,0); lp.a(rr,th[ni[int(b)]])
    use_at=len(lp.ub); use=lp.var((N,T),c['voll_usd_mwh']*w[None,:],0,np.maximum(L,0.)); lp.a(bal,use)
    shed=shed_at=None
    shed_price_bus=shed_price(case)
    if shed_price_bus is not None:
        # Optional economic shedding: load priced out of the market before the VOLL tier.
        shed_at=len(lp.ub); shed=lp.var((N,T),shed_price_bus[:,None]*w[None,:],0,shed_frac(case)*np.maximum(L,0.)); lp.a(bal,shed)
    dump=None
    if (must>0).any():
        # Must-take output the network cannot use, at most the must-take output of that bus and hour.
        # The upper bound is zero at every other bus: no grid can dispose of energy where nothing has to run.
        dump=lp.var((N,T),must_take_price(case)*w[None,:],0,must); lp.a(bal,dump,-1)
    short=spill=None
    if feas_penalty is not None:
        if not np.isfinite(float(feas_penalty)) or float(feas_penalty)<=0: raise ValueError('feas_penalty must be positive')
        pen=float(feas_penalty)*w
        short=lp.var((N,T),pen,0,np.inf); lp.a(bal,short)
        spill=lp.var((N,T),pen,0,np.inf); lp.a(bal,spill,-1)
    stores=_storage(case,lp,bal,ni,T,w,storage_state,detail_hours,terminal_policy,H)
    n1_flows=None
    if n1 is not None:
        n1_flows={ln[3]:('lv',ln[4],ln[5]) for ln in lines}
        if n1.get('pairs') and not transport:
            ac=[(r.get('name',f"{int(r['from'])}-{int(r['to'])}"),int(r['from']),int(r['to']),float(r['x_pu'])) for r in case.branches.to_dict('records')]
            P,bidx,nidx=n1_sens.ptdf(list(nid),ac,int(c['ref_node']))
            ctg=list(n1['ctg']); cidx={k:j for j,k in enumerate(ctg)}
            L1=n1_sens.lodf(P,bidx,ac,ctg,nidx)
            pairs=[(m,k,float(L1[bidx[m],cidx[k]])) for (m,k) in n1['pairs']]
            lims={ln[3]:float(ln[2]) for ln in lines}
            mfrom={ln[3]:ln[0] for ln in lines}; mto={ln[3]:ln[1] for ln in lines}
            emerg=float(n1.get('emerg',1.0))
            if n1.get('mode')=='corrective':
                n1_lp.add_pair_rows_corrective(lp,n1_flows,pairs,lims,lims,T,emerg,P,bidx,nidx,mfrom,mto,stores)
            else:
                n1_lp.add_pair_rows(lp,n1_flows,pairs,lims,lims,T,emerg=emerg)
    ties=_interchange(case,lp,bal,ni,H,w)
    reserve=_reserves(case,lp,units,stores,net_load,T,w)
    region_rows=_region_limits(case,lp,lines,nid,T)
    uc_cfg=dict(time_limit=num(c.get('uc_time_limit_s'),300.),mip_gap=num(c.get('uc_mip_gap'),0.01))
    res=dict(region_rows=region_rows,uc_cfg=uc_cfg,lp=lp,bal=bal,units=units,lines=lines,use=use,shed=shed,L=L,w=w,nid=nid,hours=H,short=short,spill=spill,stores=stores,
             interchange=ties,reserve=reserve,dump=dump,must_take=must,
             must_take_bus=(must>0).any(1).tolist(),net_load=net_load,losses_in_demand=losses_in_demand(case))
    if not lossy and losses_in_demand(case) is None and any(ln[9]>0 for ln in lines):
        # solve() adds the branches' own losses to demand: what it needs to move the balance and the load bounds.
        res['auto_losses']=dict(rhs=rhs,load=L,use_at=use_at,shed_at=shed_at,shed_frac=shed_frac(case))
        res['losses_in_demand']=True
    if n1 is not None: res['n1_flows']=n1_flows
    return res

def island_refs(nodes, branches, prefer):
    """One reference bus per electrical island, so no island has free angles. `prefer` is used for its own island."""
    from .zonal import component_refs
    return component_refs(nodes, branches, prefer)

def shed_price(case):
    """$/MWh at which each bus may shed load; None when economic shedding is off.

    The case.json default applies to every bus. A numeric `shed_usd_mwh` column on
    nodes.csv overrides it per bus (blank cells keep the default), so a zone or
    area can carry its own price by repeating it on its buses.
    """
    c=case.cfg
    raw=c.get('shed_usd_mwh'); default=None
    if raw is not None and not (isinstance(raw,str) and not raw.strip()):
        default=num(raw,np.nan)
        if not np.isfinite(default): default=None
    values=None
    if 'shed_usd_mwh' in case.nodes.columns:
        values=pd.to_numeric(case.nodes.shed_usd_mwh,errors='coerce').to_numpy(float)
        if not np.isfinite(values).any(): values=None
    if default is None and values is None: return None
    out=np.full(len(case.nodes),default if default is not None else np.nan)
    if values is not None: out=np.where(np.isfinite(values),values,out)
    if not np.isfinite(out).all():
        raise ValueError('shed_usd_mwh is empty for some buses and case.json has no default')
    return out

def shed_frac(case):
    """Most of each bus-hour load that may be shed at shed_usd_mwh (default 0.25)."""
    return num(case.cfg.get('shed_frac'),0.25)

# Default price of must-take surplus: dear enough that running a plant nobody can use is a last resort, after
# curtailing wind and solar, exporting or storing, and well below the cost of unserved energy.
MUST_TAKE_USD_MWH=50.

def must_take_price(case):
    """$/MWh paid to dispose of must-take surplus: spill_usd_mwh, or the default when it is unset or 0.

    It is never free, so wind and solar are curtailed first. The price at a bus with surplus is minus this value.
    """
    v=num(case.cfg.get('spill_usd_mwh'),0.)
    if v<0: raise ValueError('spill_usd_mwh must not be negative')
    return v if v>0 else MUST_TAKE_USD_MWH

def lossy_branches(case):
    """True for the older model, `"line_losses": "branch"`, in which each branch loses a share of what it carries."""
    mode=str(case.cfg.get('line_losses') or 'demand').strip().lower()
    if mode not in ('demand','branch'): raise ValueError(f'line_losses must be demand or branch; got {mode!r}')
    if mode=='branch' and losses_in_demand(case) is not None:
        raise ValueError('losses_in_demand_pct cannot be combined with line_losses "branch"')
    return mode=='branch'

def losses_in_demand(case):
    """System losses as a fraction of demand when `losses_in_demand_pct` states them; None when branches set them."""
    v=case.cfg.get('losses_in_demand_pct')
    if v is None or (isinstance(v,str) and not v.strip()): return None
    f=num(v,np.nan)/100
    if not np.isfinite(f) or not 0<=f<1: raise ValueError('losses_in_demand_pct must be a number from 0 to below 100')
    return f

def gross_up(case, load):
    """Demand raised by a stated `losses_in_demand_pct`. Negative load is an injection and is kept."""
    f=losses_in_demand(case)
    return load if f is None else np.where(load>0,load*(1+f),load)

def branch_loss(case, row):
    """Loss fraction of one branch: its loss_pct, else line_loss_frac. Zero when losses_in_demand_pct replaces it."""
    if losses_in_demand(case) is not None: return 0.
    return num(row.get('loss_pct'),case.cfg['line_loss_frac']*100)/100

def hydro_budget(case, g, H):
    """MWh a hydro plant may release over hours H: its annual energy, shared by its profile (or evenly)."""
    e=num(g.get('energy_mwh_year'),0.)
    p=g.get('profile')
    if isinstance(p,str) and p and p in case.profiles.columns:
        shape=case.profiles[p].values.astype(float); tot=shape.sum()
        return float(e*shape[H].sum()/tot) if tot>0 else 0.
    return float(e*len(H)/8760)

def hourly_budget(case, g, H):
    """hydro_budget split over the hours H. It sums to hydro_budget over any subset of them."""
    e=num(g.get('energy_mwh_year'),0.); p=g.get('profile')
    if isinstance(p,str) and p and p in case.profiles.columns:
        shape=case.profiles[p].values.astype(float); tot=shape.sum()
        return e*shape[H]/tot if tot>0 else np.zeros(len(H))
    return np.full(len(H),e/8760)

def reserve_cap(g, cap):
    """MW of upward reserve a plant can hold. Thermal and hydro default to their capacity, solar and wind to 0."""
    v=g.get('reserve_mw')
    if v is not None and v==v and str(v).strip()!='': return min(max(num(v,0.),0.),cap)
    return cap if g['type'] in ('thermal','hydro') else 0.

def reserve_requirement(case, L):
    """Hourly MW of upward reserve: reserve_up_frac x system load + reserve_up_mw."""
    c=case.cfg
    return num(c.get('reserve_up_frac'),0.)*L.sum(0)+num(c.get('reserve_up_mw'),0.)

def _reserves(case, lp, units, stores, L, T, w):
    req=reserve_requirement(case,L)
    if not np.any(req>0): return None
    c=case.cfg
    pen=num(c.get('reserve_penalty_usd_mwh'),None) if c.get('reserve_penalty_usd_mwh') is not None else 0.5*float(c['voll_usd_mwh'])
    # Awards add up to the requirement exactly; holding more is never needed and would leave awards arbitrary.
    sysrow=lp.rows((T,),req,req); held=[]
    for u,gen in units:
        if u['reserve']<=0: continue
        r=lp.var((T,),0,0,u['reserve'])
        # Energy and reserve share the plant's headroom, read from the energy variable's own upper bound.
        if u.get('uc') is not None:
            row=lp.rows((T,),-np.inf,0); lp.a(row,gen); lp.a(row,r); lp.a(row,u['uc']['on'],-np.asarray(u['ub'],float))
        else:
            row=lp.rows((T,),-np.inf,u['ub']); lp.a(row,gen); lp.a(row,r)
        lp.a(sysrow,r); held.append((u['name'],r))
    for st in stores:
        r=lp.var((T,),0,0,np.inf)
        mw=st['discharge_limit']
        row=lp.rows((T,),-np.inf,mw); lp.a(row,st['discharge']); lp.a(row,st['charge'],-1); lp.a(row,r)
        duration=num(c.get('reserve_duration_h'),1.)
        if not np.isfinite(duration) or duration<=0: raise ValueError('reserve_duration_h must be positive')
        bounds=np.full(T,-st['min_mwh']*st['discharge_efficiency'])
        bounds[0]+=st['initial_mwh']*(1-st['standing_loss'])*st['discharge_efficiency']
        row=lp.rows((T,),-np.inf,bounds)
        lp.a(row,r,duration); lp.a(row,st['discharge'],duration); lp.a(row,st['charge'],-duration)
        if T>1: lp.a(row[1:],st['soc'][:-1],-(1-st['standing_loss'])*st['discharge_efficiency'])
        lp.a(sysrow,r); held.append((st['name'],r))
    short=lp.var((T,),pen*w,0,np.inf); lp.a(sysrow,short)
    return dict(row=sysrow,req=req,held=held,short=short)

def must_run(g):
    """True for a plant marked `must_run` on generators.csv: it keeps its min_mw in every mode and is never shut down."""
    v=g.get('must_run')
    return v is not None and str(v).strip().lower() in ('1','1.0','true','yes','y')

def held_minimum(cfg, g):
    """The min_mw a plant without an on/off decision must hold. With commitment off the model cannot represent "off",
    so holding the minimum would force the plant to run: only a must-run plant holds it."""
    return num(g.get('min_mw'),0.) if cfg.get('unit_commitment') or must_run(g) else 0.

def relaxed_minimums(case):
    """(plants, MW) whose min_mw is not enforced because commitment is off and they are not marked must-run."""
    left=[num(g.get('min_mw'),0.) for g in case.generators.to_dict('records')
          if g['type'] in ('thermal','hydro') and num(g.get('min_mw'),0.)>held_minimum(case.cfg,g)]
    return len(left),float(sum(left))

def _committed(cfg, g):
    if not cfg.get('unit_commitment') or must_run(g): return False
    v=g.get('commit')
    if v is None or (isinstance(v,float) and v!=v) or str(v).strip()=='': return True
    return str(v).strip().lower() not in ('0','0.0','false','no','n')

def uc_params(cfg, g, cap):
    """Start cost ($ per start), minimum up and down hours for a committed plant."""
    start=num(g.get('start_usd'),np.nan)
    if start!=start: start=num(g.get('start_usd_mw'),num(cfg.get('uc_start_usd_mw'),0.))*cap
    up=int(max(1,round(num(g.get('min_up_h'),num(cfg.get('uc_min_up_h'),1)))))
    down=int(max(1,round(num(g.get('min_down_h'),num(cfg.get('uc_min_down_h'),1)))))
    return float(start),up,down

def _commit(cfg, g, lp, gen, ub, mn, cap, T, w, state=None, detail_hours=None):
    """Chronological commitment. Only the distant look-ahead may be relaxed."""
    start,up,down=uc_params(cfg,g,cap)
    if state is None:
        was_on=int(num(g.get('initial_on'),0))
        elapsed=int(num(g.get('initial_state_hours'),up if was_on else down))
        previous=num(g.get('initial_mw'),mn if was_on else 0.)
    else:
        if not isinstance(state,dict) or not {'on','hours_in_state','mw'}<=set(state): raise ValueError('invalid commitment checkpoint')
        was_on=int(state['on']); elapsed=int(state['hours_in_state']); previous=float(state['mw'])
        if was_on!=state['on'] or elapsed!=state['hours_in_state']: raise ValueError('commitment checkpoint status and hours must be integers')
    if state is None and (num(g.get('initial_on'),0)!=was_on or num(g.get('initial_state_hours'),elapsed)!=elapsed):
        raise ValueError(f"initial commitment state must use integer status and hours for {g['name']}")
    if was_on not in (0,1) or elapsed<0 or not np.isfinite(previous) or previous<0 or previous>cap or (not was_on and previous>0):
        raise ValueError(f"invalid initial commitment state for {g['name']}")
    detailed=T if detail_hours is None else min(T,int(detail_hours))
    on=np.concatenate([lp.var((detailed,),0,0,1,integer=True),lp.var((T-detailed,),0,0,1)])
    st=lp.var((T,),start*w,0,1); sd=lp.var((T,),0,0,1)
    row=lp.rows((T,),-np.inf,0); lp.a(row,gen); lp.a(row,on,-np.asarray(ub,float))
    if mn>0:
        row=lp.rows((T,),0,np.inf); lp.a(row,gen); lp.a(row,on,-mn)
    rhs=np.zeros(T); rhs[0]=-was_on
    row=lp.rows((T,),rhs,rhs)
    lp.a(row,st); lp.a(row,sd,-1); lp.a(row,on,-1)
    if T>1: lp.a(row[1:],on[:-1])
    row=lp.rows((T,),-np.inf,0); lp.a(row,st); lp.a(row,on,-1)
    row=lp.rows((T,),-np.inf,1); lp.a(row,sd); lp.a(row,on)
    owed=max(0,(up if was_on else down)-elapsed)
    avail=np.asarray(ub,float)
    if was_on:
        # An outage the previous solve could not see trips the plant and ends its minimum run.
        out=np.flatnonzero(avail<mn-1e-9)
        if out.size: owed=min(owed,int(out[0]))
    # Output the starting state forces: the minimum until the plant may shut down, or more if it can only ramp down slowly.
    forced_mw=np.zeros(T)
    if was_on: forced_mw[:owed]=mn
    if owed:
        row=lp.rows((min(T,owed),),was_on,was_on); lp.a(row,on[:min(T,owed)])
    for t in range(T):
        if up>1:
            k=np.arange(max(0,t-up+1),t+1); row=lp.rows((1,),-np.inf,0); lp.a(np.repeat(row,len(k)),st[k]); lp.a(row,on[t:t+1],-1)
        if down>1:
            k=np.arange(max(0,t-down+1),t+1); row=lp.rows((1,),-np.inf,1); lp.a(np.repeat(row,len(k)),sd[k]); lp.a(row,on[t:t+1])
    for field,sign,event in [('ramp_up_mw',1,st),('ramp_down_mw',-1,sd)]:
        ramp=num(g.get(field),np.nan)
        if np.isfinite(ramp):
            if ramp<0: raise ValueError(f'{field} must be nonnegative')
            bounds=np.full(T,ramp); bounds[0]+=sign*previous
            if sign<0:
                # While the plant may not shut down, it can only ramp down from its previous output.
                level=previous
                for t in range(min(T,owed) if was_on else 0):
                    level=min(avail[t],max(mn,level-ramp)); forced_mw[t]=level
                # At the initial boundary previous MW is known, so the exact forced
                # drop is available directly. Internal transitions use a disjunction below.
                bounds[0]=max(bounds[0],-avail[0])
            row=lp.rows((T,),-np.inf,bounds); lp.a(row,gen,sign); lp.a(row,event,-cap)
            if T>1: lp.a(row[1:],gen[:-1],-sign)
            if sign<0:
                drops=np.flatnonzero(avail[1:]<avail[:-1]-1e-9)+1
                if len(drops):
                    near=int((drops<detailed).sum())
                    forced=np.concatenate([lp.var((near,),0,0,1,integer=True),lp.var((len(drops)-near,),0,0,1)])
                    # Either obey the normal ramp or land at available capacity.
                    # A nonbinding derate must never permit a voluntary faster ramp.
                    lp.a(row[drops],forced,-cap)
                    floor=lp.rows((len(drops),),0,np.inf)
                    lp.a(floor,gen[drops]); lp.a(floor,forced,-avail[drops])
    return dict(on=on,start=st,stop=sd,start_usd=start,initial_on=was_on,initial_elapsed=elapsed,forced_mw=forced_mw)


def terminal_commitment(m, count=None):
    """State at the retained boundary, never at the end of discarded look-ahead."""
    count=len(m['hours']) if count is None else int(count)
    result={}
    for u,gen in m['units']:
        uc=u.get('uc')
        if uc is None: continue
        on=np.rint(m['x'][uc['on'][:count]]).astype(int); last=int(on[-1])
        elapsed=0
        for v in on[::-1]:
            if v!=last: break
            elapsed+=1
        if elapsed==count and last==uc['initial_on']: elapsed+=uc['initial_elapsed']
        result[str(u['name'])]=dict(on=last,hours_in_state=elapsed,mw=max(0.,min(float(u['cap']),float(m['x'][gen[count-1]]))))
    return result


def retained_model(m, count):
    """Slice time-indexed model references before aggregating retained results."""
    T=len(m['hours'])
    def trim(v):
        if isinstance(v,np.ndarray) and v.ndim and v.shape[-1]==T: return v[..., :count]
        if isinstance(v,dict): return {k:trim(x) for k,x in v.items()}
        if isinstance(v,list): return [trim(x) for x in v]
        if isinstance(v,tuple): return tuple(trim(x) for x in v)
        return v
    # These are full solver vectors / bus identifiers, not time-indexed arrays.
    return {k:v if k in ('x','dual','nid','lp','report') else trim(v) for k,v in m.items()}


def _region_limits(case, lp, lines, nid, T):
    """Net export of a region (any level) = sum of flows leaving it minus flows arriving, sending-end MW."""
    lim=R.limits(case)
    if not lim: return []
    anc=dict(zip(nid,R.ancestors_by_bus(case))); out=[]
    for reg,(ex,im) in lim.items():
        row=lp.rows((T,),-im,ex); n=0
        for l in lines:
            ia=reg in anc.get(l[0],()); ib=reg in anc.get(l[1],())
            if ia==ib: continue
            sgn=1. if ia else -1.
            lp.a(row,l[4],sgn); lp.a(row,l[5],-sgn); n+=1
        out.append(dict(region=reg,row=row,max_export_mw=ex,max_import_mw=im,lines=n))
    return out

def interchange_price(case, rec, H):
    p=rec.get('price_profile')
    if isinstance(p,str) and p and p in case.profiles.columns:
        return case.profiles[p].values[H].astype(float)
    return np.full(len(H),num(rec.get('price_usd_mwh'),0.))

def _interchange(case, lp, bal, ni, H, w):
    """Imports cost, and exports earn, the interchange price at that bus."""
    ic=getattr(case,'interchange',None)
    if ic is None or not len(ic): return []
    T=len(H); out=[]
    for rec in ic.to_dict('records'):
        b=ni[int(rec['node'])]; price=interchange_price(case,rec,H)
        imp=lp.var((T,),price*w,0,num(rec.get('import_mw'),0.))
        exp=lp.var((T,),-price*w,0,num(rec.get('export_mw'),0.))
        lp.a(bal[b],imp); lp.a(bal[b],exp,-1)
        out.append(dict(name=str(rec['name']),bus=int(rec['node']),imp=imp,exp=exp,price=price))
    return out

def _storage(case, lp, bal, ni, T, w, storage_state, detail_hours=None, terminal_policy="free", hours=None):
    """Physical storage, with optional terminal target/value and a relaxed distant tail."""
    if not has_storage(case): return []
    state=storage_state or {}; stores=[]; seen=set()
    for g in case.storage.to_dict('records'):
        name=str(g['name'])
        if name in seen: raise ValueError(f'storage name {name!r} is repeated')
        seen.add(name); node=int(g['node'])
        if node not in ni: raise ValueError(f'storage {name} is on unknown bus {node}')
        mw=float(g['mw']); mwh=float(g['mwh'])
        cm=num(g.get('charge_mw'),mw); dm=num(g.get('discharge_mw'),mw)
        eta=num(g.get('efficiency'),1.)
        ec=num(g.get('charge_efficiency'),eta); ed=num(g.get('discharge_efficiency'),1.)
        minimum=num(g.get('min_mwh'),0.)
        if not all(np.isfinite(v) for v in (mw,mwh,cm,dm,ec,ed,minimum)) or min(mw,mwh,cm,dm,ec,ed)<=0 or max(ec,ed)>1 or minimum<0 or minimum>mwh:
            raise ValueError(f'storage {name}: invalid ratings, efficiencies or minimum charge')
        vom=num(g.get('vom'),0.)+num(g.get('cycle_cost_usd_mwh'),0.)/2
        s0=float(state[name]) if name in state else num(g.get('initial_mwh'),0.)
        if not np.isfinite(s0) or s0<minimum-1e-6 or s0>mwh+1e-6: raise ValueError(f'storage {name}: initial level outside charge bounds')
        s0=float(min(max(s0,minimum),mwh))
        availability=np.ones(T)
        profile=g.get('availability_profile')
        if isinstance(profile,str) and profile:
            if profile not in case.profiles: raise ValueError(f'storage {name}: unknown availability profile')
            availability=case.profiles[profile].to_numpy(float)[hours]
            if not np.isfinite(availability).all() or np.any((availability<0)|(availability>1)): raise ValueError(f'storage {name}: availability must lie in 0..1')
        cm_limit=cm*availability; dm_limit=dm*availability
        loss=num(g.get('standing_loss_per_h'),0.)
        if not np.isfinite(loss) or not 0<=loss<1: raise ValueError(f'storage {name}: standing_loss_per_h must lie in [0,1)')
        ch=lp.var((T,),vom*w,0,cm_limit); dis=lp.var((T,),vom*w,0,dm_limit); soc=lp.var((T,),0,minimum,mwh)
        detailed=T if detail_hours is None else min(T,int(detail_hours))
        direction=np.concatenate([lp.var((detailed,),0,0,1,integer=True),lp.var((T-detailed,),0,0,1)])
        lp.exclusive.append((ch[:detailed],dis[:detailed],direction[:detailed]))
        row=lp.rows((T,),-np.inf,0); lp.a(row,ch); lp.a(row,direction,-cm_limit)
        row=lp.rows((T,),-np.inf,dm_limit); lp.a(row,dis); lp.a(row,direction,dm_limit)
        rhs=np.zeros(T); rhs[0]=s0*(1-loss)
        row=lp.rows((T,),rhs,rhs); lp.a(row,soc); lp.a(row,dis,1/ed); lp.a(row,ch,-ec)
        if T>1: lp.a(row[1:],soc[:-1],-(1-loss))
        if terminal_policy in ('initial','target'):
            target=num(g.get('terminal_mwh'),num(g.get('initial_mwh'),0.))
            if not np.isfinite(target) or not minimum<=target<=mwh: raise ValueError(f'storage {name}: invalid terminal target')
            row=lp.rows((1,),target,np.inf); lp.a(row,soc[-1:])
        elif terminal_policy=='value':
            value=num(g.get('terminal_value_usd_mwh'),np.nan)
            if not np.isfinite(value) or value<0: raise ValueError(f'storage {name}: terminal value is required and must be nonnegative')
            # A linked variable prices only the final stored energy.
            salvage=lp.var((1,),-value,minimum,mwh)
            row=lp.rows((1,),0,0); lp.a(row,salvage); lp.a(row,soc[-1:],-1)
        elif terminal_policy!='free': raise ValueError('unknown terminal storage policy')
        lp.a(bal[ni[node]],dis); lp.a(bal[ni[node]],ch,-1)
        stores.append(dict(name=name,bus=node,mw=dm,charge_mw=cm,soc=soc,charge=ch,discharge=dis,eta=ec,discharge_efficiency=ed,mwh=mwh,min_mwh=minimum,initial_mwh=s0,standing_loss=loss,discharge_limit=dm_limit))
    return stores

def solve(model,method='ipm',tol=None,threads=None,time_limit=None,accept_gap=None):
    lp=model['lp']; uc=model.get('uc_cfg') or {}; auto=model.get('auto_losses')
    end=None if time_limit is None else time.time()+float(time_limit); passes=0
    def run():
        nonlocal passes
        passes+=1; kw={}; left=None if end is None else max(0.,end-time.time())
        if lp.integer:
            if left is None: left=uc.get('time_limit')
            kw['mip_gap']=uc.get('mip_gap',0.01)
        return lp.solve(method,tol=tol,threads=threads,time_limit=left,accept_gap=accept_gap,**kw)
    if auto is None:
        st,x,dual=run()
    else:
        def usable(st): return st=='Optimal' or within_gap(st,lp.report,accept_gap)
        def settle(extra,tol=LOSS_SETTLED,warm=False):
            """Solve, set demand to load plus the losses of the flows found, and repeat until the two agree.
            From the third solve each starts from the last one. That takes a fraction of the time, and keeps the choice
            between equally good schedules (which hour a reservoir or battery runs) from changing with every solve."""
            off=None; lp.reuse=warm
            try:
                for n in range(1,LOSS_PASSES+1):
                    _add_losses(model,extra); st,x,dual=run()
                    if not usable(st): return st,x,dual,extra,extra,None
                    want=branch_losses(model,x); off=loss_gap(want,extra); lp.reuse=n>1 or off<0.2
                    if off<=tol or n==LOSS_PASSES: return st,x,dual,extra,want,off
                    extra=want
            finally: lp.reuse=False
        extra=model.get('loss_start'); extra=np.zeros_like(auto['load']) if extra is None else extra
        integer=lp.integer; hard=lp._hard() if integer else []
        if integer:
            # Settle the linear relaxation first: it is much faster and leaves little to correct.
            lp.integer=[]
            try: extra=settle(extra)[4]
            finally: lp.integer=integer
        if not len(hard):
            # Storage directions are decided anew in each solve, so with storage the first close match is taken.
            st,x,dual,used,want,off=settle(extra,LOSS_TOL if integer else LOSS_SETTLED,warm=bool(integer))
        else:
            # Decide commitment once, then settle the losses of that commitment, so that the integer solve is not repeated.
            _add_losses(model,extra); st,x,dual=run(); used=extra; off=None
            if usable(st):
                first=st,lp.report; want=branch_losses(model,x); off=loss_gap(want,used)
                if off>LOSS_SETTLED:
                    undo=lp.fix(hard,np.round(x[hard])); lp.integer=[k for _,_,k in lp.exclusive]
                    try: last=settle(want)
                    finally: lp.integer=integer; undo()
                    if usable(last[0]) and last[5]<=LOSS_TOL:
                        st,x,dual,used,want,off=last; st=first[0]; lp.report=first[1]  # status and gap are the commitment's
                    elif off>LOSS_TOL:
                        st,x,dual,used,want,off=settle(want,LOSS_TOL)
                    else: lp.report=first[1]
            _add_losses(model,used)
        if off is not None and off>LOSS_TOL:
            warnings.warn(f'line losses did not settle: losses in demand and those of the final flows differ by {100*off:.1f}%',
                          RuntimeWarning,stacklevel=2)
        model.update(loss_added=used,loss_passes=passes)
    if len(x): net_lossless(model,x)
    model.update(status=st,x=x,dual=dual,report=lp.report); return model

LOSS_SETTLED=1e-6  # the losses in demand are adjusted until they match those of the flows within this share of losses
LOSS_TOL=0.01      # what is accepted when they stop getting closer; beyond it the run warns
LOSS_PASSES=12     # most solves while the losses settle

def branch_losses(m, x):
    """MW lost at each bus and hour, shape (nodes, hours): loss fraction x net flow, half at each end of the branch."""
    at={int(b):i for i,b in enumerate(m['nid'])}; out=np.zeros(m['bal'].shape)
    for l in m['lines']:
        if l[9]>0:
            half=l[9]*np.abs(x[l[4]]-x[l[5]])/2; out[at[l[0]]]+=half; out[at[l[1]]]+=half
    return out

def loss_gap(want, have):
    """Hourly system losses in demand against those of the flows, as a share of losses. Under 1 kWh in all is nothing."""
    off=float(np.abs(want.sum(0)-have.sum(0)).sum())
    return 0. if off<1e-3 else off/max(float(want.sum()),1e-9)

def _add_losses(m, extra):
    """Set demand to load plus these losses: the bus balances, and the most each bus can leave unserved or shed."""
    a=m['auto_losses']; lp=m['lp']; L=a['load']+extra; top=np.maximum(a['load'],0.)+extra
    lp.rl[0]=lp.ru[0]=(a['rhs']+extra).ravel(); lp.ub[a['use_at']]=top.ravel(); m['L']=L
    if a['shed_at'] is not None: lp.ub[a['shed_at']]=(a['shed_frac']*top).ravel()

def net_lossless(m, x):
    """On a branch that loses nothing, forward and reverse flow in the same hour cancel exactly. Keep the net flow."""
    for l in m['lines']:
        if l[8]==0:
            both=np.minimum(x[l[4]],x[l[5]]); both=np.where(both>0,both,0.); x[l[4]]-=both; x[l[5]]-=both

def terminal_storage(m):
    """MWh in each tank at the last hour. This is the level the next block starts from."""
    x=m['x']
    return {s['name']:float(x[s['soc'][-1]]) for s in m.get('stores') or []}

def curtailment(m):
    """Wind and solar MW available but not generated, per plant and hour, and the plant totals."""
    x=m['x']; wide={'hour':m['hours']}; rows=[]
    for u,g in m['units']:
        if u['type'] not in ('solar','wind'): continue
        avail=np.asarray(u['ub'],float); cut=np.maximum(avail-x[g],0.)
        wide[u['name']]=cut
        rows.append(dict(name=u['name'],node=u['bus'],type=u['type'],available_MWh=float(avail.sum()),
                         generated_MWh=float(x[g].sum()),curtailed_MWh=float(cut.sum())))
    return pd.DataFrame(wide),pd.DataFrame(rows,columns=['name','node','type','available_MWh','generated_MWh','curtailed_MWh'])

def unused_hydro(m):
    """Water budget each hydro plant left unused over the solved hours. It is an energy total, not hourly curtailment."""
    x=m['x']
    rows=[dict(name=u['name'],node=u['bus'],budget_MWh=float(np.sum(u['budget'])),generated_MWh=float(x[g].sum()),
               unused_budget_MWh=max(0.,float(np.sum(u['budget'])-x[g].sum()))) for u,g in m['units'] if u['type']=='hydro']
    return pd.DataFrame(rows,columns=['name','node','budget_MWh','generated_MWh','unused_budget_MWh'])

def two_way(fwd, rev, loss):
    """Energy sent both ways over a branch at once (MWh each way) and what that burns as losses in the model.

    Losses are a share of forward plus reverse flow, so circulating energy loses 2 x loss x circulation.
    """
    circ=np.minimum(fwd,rev); circ=np.where(circ>TWO_WAY_TOL_MW,circ,0.)
    return float(circ.sum()),float(2*loss*circ.sum())

TWO_WAY_TOL_MW=1e-4  # smaller overlaps are solver noise

def two_way_note(result):
    """A warning when two-way flow burns more than a millionth of load (and 0.001 MWh), otherwise None."""
    fl=result.get('flows'); use=result.get('use')
    if fl is None or use is None or 'two_way_loss_MWh' not in fl.columns or not len(fl): return None
    burnt=float(fl.two_way_loss_MWh.sum())
    if burnt<=max(1e-3,1e-6*float(use.load_MWh.sum())): return None
    worst=fl.loc[fl.two_way_loss_MWh.idxmax()]
    return (f'{int((fl.two_way_loss_MWh>0).sum())} branch(es) carry forward and reverse flow in the same hour, which burns '
            f'{burnt:,.3f} MWh as losses that no real line has (most on {worst["name"]}, {worst.two_way_loss_MWh:,.3f} MWh). '
            'It happens where prices are negative and line_losses is "branch". The default, "demand", rules it out.')

def extract(m):
    """Hourly prices, generation by unit, unserved energy and line flows."""
    x=m['x']; du=m['dual']; nid=list(m['nid']); w=m['w']; H=m['hours']
    pr=du[m['bal']]/w[None,:]
    price=pd.DataFrame(pr.T,columns=nid); price.insert(0,'hour',H)
    gen=pd.DataFrame([dict(name=u['name'],node=u['bus'],type=u['type'],MWh=float(x[g].sum())) for u,g in m['units']])
    res=m.get('reserve')
    if res is not None:
        held={n:float(x[r].sum()) for n,r in res['held']}
        if len(gen): gen['reserve_MWh']=[held.get(n,0.) for n in gen.name]
    if any(u.get('uc') is not None for u,_ in m['units']):
        gen['starts']=[float(np.round(x[u['uc']['start']]).sum()) if u.get('uc') is not None else 0. for u,_ in m['units']]
        gen['start_cost_usd']=[float(np.round(x[u['uc']['start']]).sum())*u['uc']['start_usd'] if u.get('uc') is not None else 0. for u,_ in m['units']]
        gen['hours_on']=[float(np.round(x[u['uc']['on']]).sum()) if u.get('uc') is not None else float(len(H)) for u,_ in m['units']]
    shed_MWh=x[m['shed']].sum(1) if m.get('shed') is not None else 0.
    use=pd.DataFrame(dict(node=nid,unserved_MWh=x[m['use']].sum(1)+shed_MWh,load_MWh=m['L'].sum(1)))
    if m.get('shed') is not None: use['shed_MWh']=shed_MWh
    fl=pd.DataFrame([dict(frm=l[0],to=l[1],MVA=l[2],name=l[3],
        fwd_MWh=float(x[l[4]].sum()),rev_MWh=float(x[l[5]].sum()),
        congested_h=float(((x[l[4]]+x[l[5]])>=0.999*l[2]).sum()) if l[2]>0 else 0.,
        net_MWh=float((x[l[4]]-x[l[5]]).sum()),loss_MWh=float(l[9]*(x[l[4]]+x[l[5]]).sum()),
        **dict(zip(('two_way_MWh','two_way_loss_MWh'),two_way(x[l[4]],x[l[5]],l[8])))) for l in m['lines']])
    if not len(fl): fl=pd.DataFrame(columns=['frm','to','MVA','name','fwd_MWh','rev_MWh','congested_h','net_MWh','loss_MWh','two_way_MWh','two_way_loss_MWh'])
    types=sorted({u['type'] for u,_ in m['units']})
    gh={t:np.zeros(len(H)) for t in types}
    for u,g in m['units']: gh[u['type']]+=x[g]
    gen_hourly=pd.DataFrame({'hour':H,**gh})
    for st in m.get('stores') or []:
        gen_hourly['storage']=gen_hourly.get('storage',0)+x[st['discharge']]-x[st['charge']]
    for t in m.get('interchange') or []:
        gen_hourly['net_import']=gen_hourly.get('net_import',0)+x[t['imp']]-x[t['exp']]
    gen_hourly['unserved']=x[m['use']].sum(0)+(x[m['shed']].sum(0) if m.get('shed') is not None else 0.)
    if m.get('shed') is not None: gen_hourly['shed']=x[m['shed']].sum(0)
    if m.get('dump') is not None: gen_hourly['must_take_surplus']=x[m['dump']].sum(0)
    gen_hourly['load']=m['L'].sum(0)
    out=dict(price=price,gen=gen,use=use,flows=fl,gen_hourly=gen_hourly)
    if any(u['type'] in ('solar','wind') for u,_ in m['units']): out['curtailment'],out['curtailment_by_plant']=curtailment(m)
    if any(u['type']=='hydro' for u,_ in m['units']): out['hydro_budget']=unused_hydro(m)
    # Always present, so blocks with and without must-take output still line up. The hourly table has a column per must-take bus.
    lim=m['must_take']; sur=x[m['dump']] if m.get('dump') is not None else np.zeros_like(lim)
    use['must_take_MWh']=lim.sum(1); use['must_take_surplus_MWh']=sur.sum(1)
    out['must_take_surplus']=pd.DataFrame({'hour':H,**{n:sur[i] for i,n in enumerate(nid) if m['must_take_bus'][i]}})
    if m.get('losses_in_demand') is not None: use['losses_in_demand_MWh']=(m['L']-m['net_load']).sum(1)
    wl=[l for l in m['lines'] if l[7]]
    if wl:
        agg={}
        for l in wl:
            e=float(x[l[4]].sum()+x[l[5]].sum()); d=agg.setdefault(l[7],[0.,0.,l[6]]); d[0]+=e; d[1]+=e*l[6]
        out['wheeling']=pd.DataFrame([dict(border=k,MWh=v[0],usd=v[1]) for k,v in sorted(agg.items())])
    if m.get('region_rows'):
        out['region_limits']=pd.DataFrame([dict(region=r['region'],max_export_mw=r['max_export_mw'],max_import_mw=r['max_import_mw'],
            hours_binding=float((np.abs(du[r['row']])>1e-6).sum()),mean_shadow_usd_mwh=float(np.abs(du[r['row']]/w).mean()))
            for r in m['region_rows']])
    if res is not None:
        out['reserve']=pd.DataFrame(dict(hour=H,requirement_MW=res['req'],held_MW=res['req']-x[res['short']],
                                         shortfall_MW=x[res['short']],price_usd_mw=du[res['row']]/w))
    if m.get('interchange'):
        out['interchange']=pd.DataFrame([dict(name=t['name'],node=t['bus'],import_MWh=float(x[t['imp']].sum()),
            export_MWh=float(x[t['exp']].sum()),net_cost_usd=float((t['price']*(x[t['imp']]-x[t['exp']])).sum()))
            for t in m['interchange']])
    if m.get('stores'):
        rows=[]
        for s in m['stores']:
            for t,h in enumerate(H):
                rows.append(dict(name=s['name'],hour=int(h),soc_mwh=float(x[s['soc'][t]]),
                                 charge_mw=float(x[s['charge'][t]]),discharge_mw=float(x[s['discharge'][t]])))
        out['storage']=pd.DataFrame(rows)
    return out
