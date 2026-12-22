"""Contiguous-hour dispatch.

blocks splits the horizon into consecutive solves. The level in each storage tank
and plant commitment state at a retained boundary are the starting state of the next.
Optional look-ahead guides decisions without double-counting future results. Results are stitched back into
one set of tables, the same shape as a single solve.
"""
import warnings
import numpy as np, pandas as pd
from . import model as M
from . import zonal
from . import n1_sens, n1_lp
from .lp import check_status, gap_limit

MODES=('nodal','zonal','zonal-nodal')

def resolve_mode(case, mode):
    """An explicit mode wins. Otherwise case.json, otherwise nodal."""
    if mode is None: mode=case.cfg.get('mode', 'nodal')
    mode=str(mode).strip().lower()
    if mode not in MODES:
        raise ValueError(f'mode must be one of {", ".join(MODES)}; got {mode!r}')
    return mode

def block_sizes(n, blocks):
    """None leaves the horizon as one solve. An int repeats; the tail may be shorter.
    A sequence of lengths must be positive and sum to n."""
    if blocks is None: return None
    if isinstance(blocks, (int, np.integer)):
        step=int(blocks)
        if step<=0: raise ValueError('blocks must be positive')
        out=[]; left=int(n)
        while left>0:
            out.append(min(step, left)); left-=out[-1]
        return out
    try:
        raw=list(blocks)
        if any(isinstance(b,bool) or int(b)!=b for b in raw): raise ValueError('block lengths must be integers')
        sizes=[int(b) for b in raw]
    except TypeError:
        raise ValueError('blocks must be a length or a sequence of lengths')
    if not sizes or any(s<=0 for s in sizes) or sum(sizes)!=int(n):
        raise ValueError(f'block lengths must be positive and sum to the {int(n)} hours')
    return sizes

def _sum_aligned(frames, cols):
    """Add value columns. Identity columns have to match, in the same order, in every block."""
    out=frames[0].copy()
    if len(out)==0: return out
    ids=[c for c in out.columns if c not in cols]
    for f in frames[1:]:
        same=len(f)==len(out) and out[ids].reset_index(drop=True).equals(f[ids].reset_index(drop=True))
        if not same: raise RuntimeError('block results do not line up')
        for c in cols:
            out[c]=out[c].to_numpy(dtype=float)+f[c].to_numpy(dtype=float)
    return out

def _tuples(frame, keys):
    if len(keys)==1: return [(v,) for v in frame[keys[0]].tolist()]
    return list(zip(*[frame[c].tolist() for c in keys]))

def _stack(frames, keys):
    """Stack block rows, then order them as one solve does: each key, then hour."""
    out=pd.concat(frames, ignore_index=True)
    if not len(out): return out
    rank={}
    for rec in _tuples(frames[0], keys):
        if rec not in rank: rank[rec]=len(rank)
    for f in frames[1:]:
        if set(_tuples(f, keys))!=set(rank): raise RuntimeError('block results do not line up')
    out=out.copy()
    out['_o']=[rank[rec] for rec in _tuples(out, keys)]
    out=out.sort_values(['_o','hour'], kind='mergesort').drop(columns='_o')
    return out.reset_index(drop=True)

def stitch(parts):
    """Join block results into the tables a single solve would have returned."""
    out=dict(mode=parts[0]['mode'])
    out['price']=pd.concat([p['price'] for p in parts], ignore_index=True)
    out['gen']=_sum_aligned([p['gen'] for p in parts], [c for c in ('MWh','reserve_MWh','starts','start_cost_usd','hours_on') if c in parts[0]['gen'].columns])
    if 'reserve' in parts[0]:
        out['reserve']=pd.concat([p['reserve'] for p in parts], ignore_index=True)
    if 'interchange' in parts[0]:
        out['interchange']=_sum_aligned([p['interchange'] for p in parts], ['import_MWh','export_MWh','net_cost_usd'])
    if 'wheeling' in parts[0] and all('wheeling' in p for p in parts):
        w=pd.concat([p['wheeling'] for p in parts]).groupby('border',as_index=False)[['MWh','usd']].sum()
        out['wheeling']=w
    if 'region_limits' in parts[0]:
        rl=_sum_aligned([p['region_limits'].drop(columns='mean_shadow_usd_mwh') for p in parts], ['hours_binding'])
        out['region_limits']=rl
    out['use']=_sum_aligned([p['use'] for p in parts], [c for c in ('unserved_MWh','shed_MWh','load_MWh','must_take_MWh','must_take_surplus_MWh','losses_in_demand_MWh') if c in parts[0]['use'].columns])
    out['flows']=_sum_aligned([p['flows'] for p in parts], [c for c in ('fwd_MWh','rev_MWh','congested_h','net_MWh','loss_MWh','two_way_MWh','two_way_loss_MWh') if c in parts[0]['flows'].columns])
    if 'gen_hourly' in parts[0]:
        out['gen_hourly']=pd.concat([p['gen_hourly'] for p in parts], ignore_index=True).fillna(0.)
    for key in ('curtailment','must_take_surplus'):
        if key in parts[0]: out[key]=pd.concat([p[key] for p in parts], ignore_index=True).fillna(0.)
    for key,cols in [('curtailment_by_plant',['available_MWh','generated_MWh','curtailed_MWh']),
                     ('hydro_budget',['budget_MWh','generated_MWh','unused_budget_MWh'])]:
        if key in parts[0]: out[key]=_sum_aligned([p[key] for p in parts], cols)
    if 'storage' in parts[0]:
        out['storage']=_stack([p['storage'] for p in parts], ['name'])
    for key in ('zones','transfers'):
        if key in parts[0]: out[key]=parts[0][key]
    for key,group in [('pool_positions','pool'),('schedule_adjustments','zone')]:
        if key in parts[0]: out[key]=_stack([p[key] for p in parts],[group])
    if 'net_position' in parts[0]:
        out['net_position']=_stack([p['net_position'] for p in parts], ['zone'])
    if 'imbalance' in parts[0]:
        out['imbalance']=_stack([p['imbalance'] for p in parts], ['zone'])
    if 'balancing_flows' in parts[0]:
        out['balancing_flows']=_stack([p['balancing_flows'] for p in parts], ['name'])
    if 'zonal' in parts[0]:
        out['zonal']=stitch([p['zonal'] for p in parts])
    return out

def combine_meta(flags):
    """One metadata dict for every accepted solve in the run. flagged if any part was."""
    def worst(key):
        vals=[f[key] for f in flags if f.get(key) is not None]
        return max(vals) if vals else None
    flagged=any(f['flagged'] for f in flags)
    return dict(status='Time limit reached' if flagged else 'Optimal', flagged=flagged,
                gap=worst('gap'), objective_error=worst('objective_error'))

def _n1_violations(fl, mon, ctg, L, bidx, cidx, lims, emerg, tol):
    """Outage/monitored pairs violating post-outage limits, computed in vectorised chunks."""
    viol=[]; maxv=0.0
    if not mon or not ctg: return viol, maxv
    Fk=np.stack([fl[k] for k in ctg]) if ctg else np.zeros((0,0))
    ccols=[cidx[k] for k in ctg]
    for s in range(0,len(mon),64):
        chunk=mon[s:s+64]
        Fm=np.stack([fl[m] for m in chunk])
        Lmk=L[[bidx[m] for m in chunk]][:,ccols]
        G=Fm[:,None,:]+Lmk[:,:,None]*Fk[None,:,:]
        lim=(emerg*np.array([lims[m] for m in chunk]))[:,None,None]
        V=np.maximum(np.maximum(G-lim,-G-lim),0.0).max(axis=-1)
        if chunk and ctg:
            same=np.array([[m_==k_ for k_ in ctg] for m_ in chunk])
            V=np.where(same,-np.inf,V)
        hit=V>tol
        if hit.any():
            for i,j in np.argwhere(hit):
                viol.append((chunk[i],ctg[j]))
            maxv=max(maxv,float(V[hit].max()))
    return viol, maxv


def _solve_n1(case, hours, year, kw, method, time_limit, accept_gap, state=None, keep=None):
    """Solve nodal dispatch with iterative preventive or corrective N-1 security."""
    state=state if state is not None else {}
    keep=len(hours) if keep is None else keep
    cfg=case.cfg.get('n1') or {}
    nmode=cfg.get('mode','off')
    if nmode not in ('preventive','corrective'):
        raise ValueError(f"n1 mode must be preventive or corrective; got {nmode!r}")
    emerg=float(cfg.get('emergency_rating',1.0)); max_rounds=int(cfg.get('max_rounds',6))
    tol=float(cfg.get('tol_mw',1.0))
    branches=[]; lims={}
    for r in case.branches.to_dict('records'):
        a_,b_=int(r['from']),int(r['to']); name=r.get('name',f'{a_}-{b_}')
        branches.append((name,a_,b_,float(r['x_pu']))); lims[name]=float(r['MVA'])
    nodes=[int(v) for v in case.nodes.node]
    bridges=n1_sens.bridges(nodes,branches)
    losses=None  # each round starts from the losses of the last
    def solve_round(n1=None):
        nonlocal losses
        built=M.build(case,hours,year=year,n1=n1,**kw); built['loss_start']=losses
        m=M.solve(built,method,time_limit=time_limit,accept_gap=accept_gap)
        losses=m.get('loss_added')
        return built,m,[check_status(m['status'],m['report'],accept_gap,'dispatch')]
    built,m,flags=solve_round(None)
    flows0=n1_lp.branch_flows(m['x'],{ln[3]:('lv',ln[4],ln[5]) for ln in built['lines']},keep)
    ctg_cfg=cfg.get('contingencies','auto')
    if isinstance(ctg_cfg,str):
        ctg_cfg={'lean':'auto','full':'all'}.get(ctg_cfg,ctg_cfg)
    if ctg_cfg=='auto':
        ctg=[]
        for bus in nodes:
            best=None; bestv=-1.0
            for name,a_,b_,_x in branches:
                if name in bridges or bus not in (a_,b_): continue
                v=float(np.max(np.abs(flows0[name])))/lims[name]
                if v>bestv: bestv=v; best=name
            if best is not None and best not in ctg: ctg.append(best)
    elif ctg_cfg=='all':
        ctg=[name for name,_a,_b,_x in branches if name not in bridges]
    else:
        ctg=[k for k in ctg_cfg if k not in bridges]
    mon_cfg=cfg.get('monitored','all')
    mon=list(lims) if mon_cfg=='all' else [x for x in mon_cfg if x in lims]
    P,bidx,nidx=n1_sens.ptdf(nodes,branches,int(case.cfg['ref_node']))
    L=n1_sens.lodf(P,bidx,branches,ctg,nidx) if ctg else np.zeros((len(branches),0))
    cidx={k:j for j,k in enumerate(ctg)}
    flows_desc={ln[3]:('lv',ln[4],ln[5]) for ln in built['lines']}
    pairs=set()
    for p in state.get('n1_pairs') or []:
        if len(p)==2:
            m_,k_=p
            if m_ in mon and k_ in cidx and m_!=k_: pairs.add((m_,k_))
    if pairs:  # warm start: pairs found binding in earlier windows of this run
        built,m,flags=solve_round(dict(mode=nmode,mon=mon,ctg=ctg,pairs=sorted(pairs),emerg=emerg))
        flows_desc={ln[3]:('lv',ln[4],ln[5]) for ln in built['lines']}
    active=set(pairs)
    rows=[]; rounds_done=0
    for rnd in range(1,max_rounds+1):
        fl=n1_lp.branch_flows(m['x'],flows_desc,keep)
        viol,maxv=_n1_violations(fl,mon,ctg,L,bidx,cidx,lims,emerg,tol)
        rounds_done=rnd
        if not viol:
            rows.append(dict(round=rnd,pairs=len(pairs),violations=0,max_violation_MW=0.0))
            break
        pairs.update(viol)
        rows.append(dict(round=rnd,pairs=len(pairs),violations=len(viol),max_violation_MW=maxv))
        active=set(pairs)
        n1=dict(mode=nmode,mon=mon,ctg=ctg,pairs=sorted(pairs),emerg=emerg)
        built,m,flags=solve_round(n1)
        flows_desc={ln[3]:('lv',ln[4],ln[5]) for ln in built['lines']}
    state['n1_pairs']=sorted(pairs)
    retained=M.retained_model(m,keep)
    out=M.extract(retained)
    out['n1']=pd.DataFrame(rows,columns=['round','pairs','violations','max_violation_MW'])
    out['n1_binding']=pd.DataFrame(sorted(active),columns=['monitored','outage'])
    return m,out,flags


def _run(case, year, hours, log, mode, method, workers, time_limit, accept_gap, state,
         keep=None, detail_hours=None, terminal_policy="free"):
    state=state or {}; keep=len(hours) if keep is None else keep
    n1cfg=case.cfg.get('n1') or {}
    n1mode=n1cfg.get('mode','off')
    if n1mode!='off' and mode!='nodal':
        raise ValueError("n1 security needs mode=nodal")
    kw=dict(storage_state=state.get('storage'),commitment_state=state.get('commitment'),
            detail_hours=detail_hours,terminal_policy=terminal_policy,budget_hours=keep)
    if mode=='zonal-nodal':
        # A market schedule followed by a connected physical re-clear. Unlike independent
        # zone redispatch + slack trading, the final result is feasible for the full network.
        view,meta=zonal.aggregate(case)
        schedule=M.solve(M.build(view,hours,year=year,transport=True,**kw),method,
                         time_limit=time_limit,accept_gap=accept_gap)
        sf=check_status(schedule['status'],schedule['report'],accept_gap,'market schedule')
        market=zonal._zonal_tables(M.retained_model(schedule,keep),case,meta); market['mode']='zonal'
        m=M.solve(M.build(case,hours,year=year,**kw),method,time_limit=time_limit,accept_gap=accept_gap)
        solved=check_status(m['status'],m['report'],accept_gap,'connected physical re-clear')
        retained=M.retained_model(m,keep); out=M.extract(retained); out['mode']=mode
        out.update(zonal=market,zones=market['zones'],transfers=market['transfers'])
        out['gen']['zone']=out['gen'].node.astype(int).map(meta['zmap'])
        out['use']['zone']=out['use'].node.astype(int).map(meta['zmap'])
        physical=pool_positions(retained,meta['zmap']).rename(columns={'pool':'zone'})
        out['net_position']=physical
        adjust=physical[['hour','zone','net_export_MW']].merge(
            market['net_position'][['hour','zone','net_export_MW']],on=['hour','zone'],suffixes=('_physical','_scheduled'))
        adjust['adjustment_MW']=adjust.net_export_MW_physical-adjust.net_export_MW_scheduled
        out['schedule_adjustments']=adjust
        # Compatibility tables now describe the feasible physical re-clear, rather than
        # hypothetical slack trades that do not redispatch the plants which supply them.
        imbalance=adjust[['hour','zone']].copy()
        imbalance['short_MW']=physical.unserved_MW.to_numpy()
        imbalance['spill_MW']=physical.spill_MW.to_numpy()
        imbalance['balancing_up_MW']=np.maximum(adjust.adjustment_MW,0)
        imbalance['balancing_down_MW']=np.maximum(-adjust.adjustment_MW,0)
        imbalance['penalty_usd']=imbalance.short_MW*float(case.cfg['voll_usd_mwh'])+imbalance.spill_MW*M.must_take_price(case)
        out['imbalance']=imbalance
        receipts=zonal.tie_receipts(M.retained_model(schedule,keep),meta)
        cleared=[]
        for tie in meta['ties']:
            forward=np.zeros(keep); reverse=np.zeros(keep)
            for line in retained['lines']:
                a,b=meta['zmap'][line[0]],meta['zmap'][line[1]]
                if (a,b)==(tie['za'],tie['zb']): forward+=retained['x'][line[4]]; reverse+=retained['x'][line[5]]
                elif (b,a)==(tie['za'],tie['zb']): forward+=retained['x'][line[5]]; reverse+=retained['x'][line[4]]
            cleared.append((tie,forward,reverse))
        out['balancing_flows']=zonal._balancing_flows(retained['hours'],receipts,cleared)
        flags=[sf,solved]
    elif mode in ('nodal','zonal'):
        if mode=='nodal' and n1mode!='off':
            m,out,flags=_solve_n1(case,hours,year,kw,method,time_limit,accept_gap,state=state,keep=keep)
            retained=M.retained_model(m,keep)
            out['mode']=mode
        else:
            view,meta=zonal.aggregate(case) if mode=='zonal' else (case,None)
            m=M.solve(M.build(view,hours,year=year,transport=mode=='zonal',**kw),method,
                      time_limit=time_limit,accept_gap=accept_gap)
            flags=[check_status(m['status'],m['report'],accept_gap,'dispatch')]
            retained=M.retained_model(m,keep)
            out=zonal._zonal_tables(retained,case,meta) if meta is not None else M.extract(retained)
            out['mode']=mode
    next_state=dict(storage={st['name']:float(m['x'][st['soc'][keep-1]]) for st in m.get('stores',[])},
                    commitment=M.terminal_commitment(m,keep),next_hour=int(hours[keep-1])+1,year=int(year))
    if n1cfg.get('mode','off')!='off': next_state['n1_pairs']=state.get('n1_pairs')
    if mode!='zonal':
        pools=pool_mapping(case)
        if pools: out['pool_positions']=pool_positions(retained,pools)
    log(f'dispatch {year} retained {int(hours[0])}-{int(hours[keep-1])}, solved through {int(hours[-1])} mode {mode}')
    return out,next_state,flags


def pool_mapping(case):
    """Commercial grouping never removes physical lines, losses, or tariffs."""
    raw=case.cfg.get('market_pools') or {}
    if not raw: return {}
    if not isinstance(raw,dict) or any(not isinstance(v,str) or not v.strip() for v in raw.values()):
        raise ValueError('market_pools must map area names to nonempty pool names')
    column=case.cfg.get('pool_area_column','zone')
    if column not in case.nodes: raise ValueError(f'pool area column {column!r} is absent from nodes.csv')
    areas=case.nodes[column].fillna('').astype(str)
    unknown=set(raw)-set(areas)
    if unknown: raise ValueError('unknown pool areas: '+', '.join(sorted(unknown)))
    if (areas=='').any(): raise ValueError('each bus needs a pool area')
    return {int(n):raw.get(area,area).strip() for n,area in zip(case.nodes.node,areas)}


def pool_positions(m,mapping):
    """Hourly physical balances by user-defined pool, including storage and external interchange."""
    x=m['x']; H=m['hours']; gen=zonal._hourly_gen(m)
    ids={int(n):i for i,n in enumerate(m['nid'])}; rows=[]
    for pool in sorted(set(mapping.values())):
        buses={n for n,p in mapping.items() if p==pool}; inds=[ids[n] for n in sorted(buses)]
        supply=gen[inds].sum(0); charge=np.zeros(len(H)); discharge=np.zeros(len(H)); external=np.zeros(len(H))
        for st in m.get('stores',[]):
            if st['bus'] in buses: charge+=x[st['charge']]; discharge+=x[st['discharge']]
        for ic in m.get('interchange',[]):
            if ic['bus'] in buses: external+=x[ic['imp']]-x[ic['exp']]
        load=m['net_load'][inds].sum(0); unserved=x[m['use']][inds].sum(0)
        shed=x[m['shed']][inds].sum(0) if m.get('shed') is not None else None
        if shed is not None: unserved=unserved+shed
        spill=x[m['dump']][inds].sum(0) if m.get('dump') is not None else np.zeros(len(H))
        internal_loss=(m['L']-m['net_load'])[inds].sum(0)  # losses carried in demand at the pool's buses
        for line in m['lines']:
            if line[0] in buses and line[1] in buses:
                # Loss fraction is retained explicitly on model lines.
                internal_loss+=(x[line[4]]+x[line[5]])*line[8]
        net=supply+discharge-charge+external+unserved-load-spill-internal_loss
        for t,h in enumerate(H):
            row=dict(hour=int(h),pool=pool,load_MW=float(load[t]),gen_MW=float(supply[t]),
                     charge_MW=float(charge[t]),discharge_MW=float(discharge[t]),
                     external_import_MW=float(external[t]),unserved_MW=float(unserved[t]),
                     spill_MW=float(spill[t]),internal_losses_MW=float(internal_loss[t]),net_export_MW=float(net[t]))
            if shed is not None: row['shed_MW']=float(shed[t])
            rows.append(row)
    return pd.DataFrame(rows)


def dispatch(case, year, hours=None, log=print, mode=None, method='ipm', workers=None,
             blocks=None, time_limit=None, accept_gap=None, lookahead=None, detail_hours=None,
             terminal_policy=None, initial_state=None):
    """Solve `hours` (default: the first 168). Returns the result tables.

    mode is nodal, zonal or zonal-nodal. None reads case.json `mode`, which
    defaults to nodal. method is passed to HiGHS. workers controls independent
    unlinked block solves; chronological windows and connected re-clearing
    remain sequential.

    blocks splits those hours into consecutive solves. An int is a block length,
    and the last block is shorter when it does not divide. A sequence of lengths
    must sum to the number of hours. Storage levels cross each join. Leave blocks
    unset for one solve, which is the default. lookahead adds future hours to
    each solve, but only the retained block contributes to outputs. detail_hours
    retains exact integer decisions near-term and relaxes only the distant tail.
    terminal_policy controls the ending storage target/value. initial_state
    resumes the prior retained-boundary checkpoint.

    time_limit is seconds. accept_gap keeps a solve that hit the limit when its
    relative gap or primal-dual objective error is within the tolerance and HiGHS
    has a feasible primal solution. That result has meta['flagged'] true.
    """
    H=np.arange(168) if hours is None else np.asarray(hours,dtype=int)
    if H.size==0: raise ValueError('dispatch: hours is empty (is START greater than END?)')
    if H.min()<0 or H.max()>8759: raise ValueError('dispatch: hours must lie in 0..8759')
    mode=resolve_mode(case, mode)
    accept_gap=gap_limit(accept_gap)
    if time_limit is not None and float(time_limit)<0: raise ValueError('time_limit must be >= 0')
    lookahead=case.cfg.get('lookahead_hours',0) if lookahead is None else lookahead
    if isinstance(lookahead,bool) or not isinstance(lookahead,(int,np.integer)) or lookahead<0:
        raise ValueError('lookahead must be a nonnegative integer')
    if blocks is None and lookahead: blocks=case.cfg.get('decision_hours',24)
    sizes=block_sizes(len(H), blocks)
    if detail_hours is None: detail_hours=case.cfg.get('detail_hours')
    if detail_hours is not None:
        if isinstance(detail_hours,bool) or not isinstance(detail_hours,(int,np.integer)) or detail_hours<=0:
            raise ValueError('detail_hours must be a positive integer')
        if detail_hours<max(sizes or [len(H)]): raise ValueError('detail_hours must cover every retained decision block')
    terminal_policy=terminal_policy or case.cfg.get('storage_terminal_policy', 'initial' if lookahead else 'free')
    if terminal_policy not in ('free','initial','target','value'): raise ValueError('unknown terminal storage policy')
    pool_mapping(case)  # fail before any solve on invalid grouping
    M.lossy_branches(case)
    relaxed,relaxed_mw=M.relaxed_minimums(case)
    if relaxed: log(f'unit commitment is off: the minimum output of {relaxed} plant(s) ({relaxed_mw:,.0f} MW) is relaxed to zero. '
                    'Turn unit_commitment on if minimums matter, or mark plants that must run with must_run on generators.csv.')
    if M.num(case.cfg.get('spill_usd_mwh'),1.)==0:
        warnings.warn('spill_usd_mwh is 0. Energy can no longer be disposed of for free: only must-take surplus is allowed, '
                      f'at its own bus, priced at the default {M.MUST_TAKE_USD_MWH:g} $/MWh.', RuntimeWarning, stacklevel=2)
    linked=M.has_storage(case) or case.cfg.get('unit_commitment') or lookahead
    if linked and len(H)>1 and np.any(np.diff(H)!=1): raise ValueError('chronological dispatch needs contiguous hours')
    explicit=sizes is not None
    if sizes is None: sizes=[len(H)]
    parts=[]; flags=[]; state=initial_state; i=0
    if state is not None:
        if not isinstance(state,dict): raise ValueError('initial_state must be a chronological checkpoint object')
        for key,known in [('storage',set(case.storage.name.astype(str))),('commitment',set(case.generators.name.astype(str)))]:
            values=state.get(key,{})
            if not isinstance(values,dict) or set(values)-known: raise ValueError(f'initial_state has unknown {key} assets')
        if 'next_hour' in state and state['next_hour']!=int(H[0]): raise ValueError('checkpoint next_hour does not match the requested start')
        if 'year' in state and state['year']!=year: raise ValueError('checkpoint year does not match the requested year')
    chunks=[]
    for n in sizes:
        chunks.append(H[i:i+n]); i+=n
    if len(chunks)>1 and not linked and mode!='zonal-nodal':
        # Nothing links the blocks, so they are solved side by side.
        from concurrent.futures import ThreadPoolExecutor
        import os
        w=max(1,min(len(chunks), int(workers) if workers else (os.cpu_count() or 2)//2 or 1))
        with ThreadPoolExecutor(max_workers=w) as ex:
            results=list(ex.map(lambda ch: _run(case, year, ch, log, mode, method, workers, time_limit, accept_gap, None), chunks))
        for part,_state,part_flags in results:
            parts.append(part); flags.extend(part_flags)
    else:
        for chunk in chunks:
            n=len(chunk)
            # Look-ahead extends beyond the requested reporting end when source-year hours exist.
            stop=min(8760,int(chunk[-1])+1+lookahead)
            # Without look-ahead the solve is exactly the hours asked for, which need not be consecutive.
            window=np.arange(int(chunk[0]),stop) if lookahead else chunk
            part,state,part_flags=_run(case,year,window,log,mode,method,workers,time_limit,
                                       accept_gap,state,keep=n,detail_hours=detail_hours,
                                       terminal_policy=terminal_policy)
            parts.append(part); flags.extend(part_flags)
    out=parts[0] if len(parts)==1 else stitch(parts)
    if explicit or time_limit is not None or accept_gap is not None or linked or initial_state is not None:
        out['meta']=combine_meta(flags)
        if explicit: out['meta']['blocks']=[int(s) for s in sizes]
        out['meta'].update(lookahead_hours=int(lookahead),detail_hours=detail_hours,
                           storage_terminal_policy=terminal_policy,
                           tail_method='relaxed commitment' if detail_hours else 'full commitment',
                           final_state=state,market_pools=case.cfg.get('market_pools') or {},
                           pool_area_column=case.cfg.get('pool_area_column','zone'),
                           clearing='connected physical re-clear' if mode=='zonal-nodal' else 'coupled')
    if M.lossy_branches(case) and out['use'].must_take_MWh.sum()>0:
        worst=max([M.branch_loss(case,r) for r in case.branches.to_dict('records')],default=0.)
        if M.must_take_price(case)*worst>float(case.cfg['flow_cost_usd_mwh']):
            warnings.warn(f'line_losses is "branch" and must-take surplus costs {M.must_take_price(case):g} $/MWh. Burning energy as '
                          'two-way flow is cheaper than that on some lines, so surplus may be hidden as line losses.',RuntimeWarning,stacklevel=2)
    for where,part in (('',out),('market schedule: ',out.get('zonal') or {})):
        note=M.two_way_note(part)
        if note: warnings.warn(where+note, RuntimeWarning, stacklevel=2)
    return out
