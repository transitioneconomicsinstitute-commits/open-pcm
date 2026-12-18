"""Nodal production cost model: thermal and renewable plants, DC power flow, unserved energy.
Solved as one LP with HiGHS. Optional storage links the hours. Hydro plants share an energy budget over the
solved hours, plants can have a minimum output, an upward reserve requirement can be co-optimised with energy,
interchange points buy or sell at a given price, flows between regions can pay wheeling charges, regions can have
net export and import limits, and with `unit_commitment` on thermal plants get on/off decisions (a MIP). No expansion.
transport=True drops the DC angles and keeps branch ratings as transfer limits."""
import numpy as np, pandas as pd
from .lp import LP
from .case import num
from . import regions as R
from . import n1_sens, n1_lp

def has_storage(case):
    st=getattr(case,'storage',None)
    return st is not None and len(st)>0

def build(case, hours, year=None, transport=False, injections=None, feas_penalty=None, refs=None, storage_state=None, commitment_state=None, detail_hours=None, terminal_policy="free", budget_hours=None, n1=None):
    """Build a single-block dispatch LP for the given hour-of-year indices.

    transport keeps ratings as transfer limits and skips DC angles.
    injections is MW into each bus, shape (nodes, hours); positive injects.
    feas_penalty, if set, is the $/MWh cost of shortage and spill slacks.
    refs fixes the angle at each listed bus. The default is the case reference bus.
    storage_state, if set, is name -> starting MWh and overrides storage.csv.
    """
    c=case.cfg; nodes=case.nodes; nid=nodes.node.values.astype(int); ni={b:i for i,b in enumerate(nid)}; N=len(nid)
    H=np.asarray(hours); T=len(H); w=np.ones(T); y=case.cfg['base_year'] if year is None else year
    L=case.load(y,H)
    if injections is None:
        rhs=L
    else:
        inj=np.asarray(injections,float)
        if inj.shape!=(N,T): raise ValueError(f'injections must have shape {(N,T)}, got {inj.shape}')
        rhs=L-inj
    lp=LP(); bal=lp.rows((N,T),rhs,rhs); units=[]; lines=[]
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
            else:
                gen=lp.var((T,),cost,np.minimum(min(num(g.get('min_mw'),0),cap),ub),ub)
                uc=None
        elif t in ('solar','wind'):
            cf=case.profiles[g['profile']].values[H]
            ub=cap*cf; gen=lp.var((T,),num(g.get('vom'),0)*w,0,ub)
        elif t=='hydro':
            budget=hydro_budget(case,g,H)
            # The minimum output cannot need more water than the budget of any decision period.
            step=T if budget_hours is None else min(T,int(budget_hours))
            lo=np.concatenate([np.full(min(T,k+step)-k,min(num(g.get('min_mw'),0),cap,
                hydro_budget(case,g,H[k:k+step])/(min(T,k+step)-k))) for k in range(0,T,step)])
            ub=np.full(T,cap); gen=lp.var((T,),num(g.get('vom'),0)*w,lo,ub)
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
                                             reserve=reserve_cap(g,cap),uc=uc if t=='thermal' else None),gen))
    # Angle variables stay in this position so the default nodal LP is unchanged.
    if not transport:
        th=lp.var((N,T),0,-np.inf,np.inf)
    wtab=R.wheeling_table(case); parents=R.parent_map(case); breg=dict(zip(nid,R.base_regions(case)))
    for r in case.branches.to_dict('records'):
        a_,b_=int(r['from']),int(r['to']); mva=float(r['MVA']); x=float(r['x_pu'])
        wc,pair=R.line_charge(breg.get(a_),breg.get(b_),parents,wtab)
        loss=float(r.get('loss_pct',c['line_loss_frac']*100))/100
        ia,ib=ni[a_],ni[b_]
        fp=lp.var((T,),(c['flow_cost_usd_mwh']+wc)*w,0,mva); fm=lp.var((T,),(c['flow_cost_usd_mwh']+wc)*w,0,mva)
        if not transport:
            row=lp.rows((T,),0,0); lp.a(row,fp); lp.a(row,fm,-1); lp.a(row,th[ia],-1/x); lp.a(row,th[ib],1/x)
        lp.a(bal[ia],fp,-1); lp.a(bal[ia],fm,1-loss); lp.a(bal[ib],fp,1-loss); lp.a(bal[ib],fm,-1)
        lines.append((a_,b_,mva,r.get('name',f'{a_}-{b_}'),fp,fm,wc,pair,loss))
    if not transport:
        if refs is None: refs=island_refs(nodes,case.branches,int(c['ref_node']))
        for b in refs:
            rr=lp.rows((T,),0,0); lp.a(rr,th[ni[int(b)]])
    use=lp.var((N,T),c['voll_usd_mwh']*w[None,:],0,L); lp.a(bal,use)
    shed=None
    shed_price_bus=shed_price(case)
    if shed_price_bus is not None:
        # Optional economic shedding: load priced out of the market before the VOLL tier.
        shed=lp.var((N,T),shed_price_bus[:,None]*w[None,:],0,shed_frac(case)*L); lp.a(bal,shed)
    dump=None
    if needs_spill(case):
        # Surplus from must-run output can be disposed of at spill_usd_mwh, which is also the price floor.
        dump=lp.var((N,T),num(c.get('spill_usd_mwh'),0.)*w[None,:],0,np.inf); lp.a(bal,dump,-1)
    short=spill=None
    if feas_penalty is not None:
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
    reserve=_reserves(case,lp,units,stores,L,T,w)
    region_rows=_region_limits(case,lp,lines,nid,T)
    uc_cfg=dict(time_limit=num(c.get('uc_time_limit_s'),300.),mip_gap=num(c.get('uc_mip_gap'),0.01))
    res=dict(region_rows=region_rows,uc_cfg=uc_cfg,lp=lp,bal=bal,units=units,lines=lines,use=use,shed=shed,L=L,w=w,nid=nid,hours=H,short=short,spill=spill,stores=stores,
             interchange=ties,reserve=reserve,dump=dump)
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

def needs_spill(case):
    """A node spill variable is added when a plant has a minimum output, or the case sets spill_usd_mwh."""
    if case.cfg.get('spill_usd_mwh') is not None: return True
    g=case.generators
    return 'min_mw' in g.columns and bool((pd.to_numeric(g.min_mw,errors='coerce').fillna(0)>0).any())

def hydro_budget(case, g, H):
    """MWh a hydro plant may release over hours H: its annual energy, shared by its profile (or evenly)."""
    e=num(g.get('energy_mwh_year'),0.)
    p=g.get('profile')
    if isinstance(p,str) and p and p in case.profiles.columns:
        shape=case.profiles[p].values.astype(float); tot=shape.sum()
        return float(e*shape[H].sum()/tot) if tot>0 else 0.
    return float(e*len(H)/8760)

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

def _committed(cfg, g):
    if not cfg.get('unit_commitment'): return False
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
    return dict(on=on,start=st,stop=sd,start_usd=start,initial_on=was_on,initial_elapsed=elapsed)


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
    lp=model['lp']; uc=model.get('uc_cfg') or {}
    kw={}
    if lp.integer:
        if time_limit is None: time_limit=uc.get('time_limit')
        kw['mip_gap']=uc.get('mip_gap',0.01)
    st,x,dual=lp.solve(method,tol=tol,threads=threads,time_limit=time_limit,accept_gap=accept_gap,**kw)
    model.update(status=st,x=x,dual=dual,report=model['lp'].report); return model

def terminal_storage(m):
    """MWh in each tank at the last hour. This is the level the next block starts from."""
    x=m['x']
    return {s['name']:float(x[s['soc'][-1]]) for s in m.get('stores') or []}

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
        congested_h=float(((x[l[4]]+x[l[5]])>=0.999*l[2]).sum()) if l[2]>0 else 0.) for l in m['lines']])
    if not len(fl): fl=pd.DataFrame(columns=['frm','to','MVA','name','fwd_MWh','rev_MWh','congested_h'])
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
    if m.get('dump') is not None: gen_hourly['spilled']=x[m['dump']].sum(0)
    gen_hourly['load']=m['L'].sum(0)
    out=dict(price=price,gen=gen,use=use,flows=fl,gen_hourly=gen_hourly)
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
