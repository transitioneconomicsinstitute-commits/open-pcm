"""Convert TEI OPEN-PCM-PRO input folders into OPEN-PCM cases.

PRO inputs differ by region, so the converter reads column aliases and
reports what it assumed in `conversion_notes.md` inside the new case:

- buses: node; peak from peak_MW or peak_<year>_MW; zone from zone, country or system; lat/lon kept.
- load: one hourly shape per bus. load_shape_8760*.csv (one `shape` column, or one column per zone)
  or a month x hour x daytype table (Pakistan) expanded to 8,760 hours. Missing shapes fall back to flat.
- plants: hydro_res, hydro_cas, ror and hydro become `hydro` with an annual budget from hydro_monthly.csv
  (monthly capacity factor x hours); `bess` becomes storage (4 h unless storage_mwh is given); fuel prices
  come from fuel_usd_mmbtu or fuels.csv; plants with a cod after the year, or retired by it, are dropped.
- lines: rating from MVA or MW; reactance from X or x_pu; out-of-service and future lines dropped.
"""
import json, math, os, re
from pathlib import Path
import numpy as np, pandas as pd

MONTH_HOURS=np.array([31,28,31,30,31,30,31,31,30,31,30,31])*24
MONTH_OF_HOUR=np.repeat(np.arange(12),MONTH_HOURS)

def _read(d, f):
    p=Path(d)/f
    return pd.read_csv(p, comment='#', low_memory=False) if p.is_file() else None

def _first(df, *names):
    for n in names:
        if n in df.columns: return df[n]
    return None

def _num(v, default=0.0):
    try:
        x=float(v)
        return default if math.isnan(x) else x
    except (TypeError, ValueError):
        return default

def _params(d):
    p=_read(d,'params.csv'); out={}
    if p is None: return out
    k=p.columns[0]; v=p.columns[1]
    for a,b in zip(p[k],p[v]): out[str(a)]=b
    return out

def _hourly_from_monthly(values):
    """12 monthly values -> 8,760 hourly values."""
    return np.asarray(values,float)[MONTH_OF_HOUR]

def _month_hour_daytype(tab, col):
    """Pakistan-style month x hour x daytype table -> 8,760 hours (2001 calendar, Mon=0)."""
    cal=pd.date_range('2001-01-01',periods=8760,freq='h')
    t=tab.copy(); t['daytype']=t['daytype'].astype(str).str.lower()
    weekend=cal.dayofweek>=5
    out=np.zeros(8760)
    key={}
    for r in t.itertuples(index=False):
        key[(int(r.month),int(r.hour),str(r.daytype))]=getattr(r,col)
    dts=sorted(t['daytype'].unique())
    we=next((d for d in dts if d.startswith('week') and 'end' in d), None) or next((d for d in dts if 'sat' in d or 'sun' in d or 'hol' in d), dts[-1])
    wd=next((d for d in dts if d!=we), dts[0])
    for i,ts in enumerate(cal):
        out[i]=_num(key.get((ts.month,ts.hour,we if weekend[i] else wd), key.get((ts.month,ts.hour,wd), np.nan)), np.nan)
    if np.isnan(out).any(): out=pd.Series(out).interpolate(limit_direction='both').to_numpy()
    return out

def _norm(v):
    v=np.asarray(v,float); m=np.nanmax(v) if len(v) else 0
    return v/m if m>0 else np.ones_like(v)

def _vre_table(d):
    v=_read(d,'vre_8760.csv')
    if v is None: return pd.DataFrame(index=range(8760))
    v=v.iloc[:8760].reset_index(drop=True)
    keep=[c for c in v.columns if not re.match(r'^(time|hour|datetime|date)',str(c),re.I)]
    return v[keep].apply(pd.to_numeric, errors='coerce').fillna(0).clip(0,1)

def from_pro(src, dest, year=2027, title=None, region=None, description='', source='', ref_node=None,
             fuel_default_usd_mmbtu=8.0, hydro_default_cf=0.45, storage_hours=4.0, zone_by=None, pool=None):
    """Write an OPEN-PCM case in `dest` from a PRO inputs folder `src`. Returns a dict of counts and notes."""
    src=Path(src); dest=Path(dest); dest.mkdir(parents=True, exist_ok=True)
    notes=[]; prm=_params(src)
    base_year=int(_num(prm.get('base_year'), 2026))
    nodes=_read(src,'nodes.csv')
    peak=_first(nodes,'peak_MW',f'peak_{base_year}_MW','peak_2026_MW','peak_2025_MW','peak_mw')
    if peak is None:
        pc=[c for c in nodes.columns if re.match(r'peak.*mw',c,re.I)]
        peak=nodes[pc[0]] if pc else pd.Series(0.,index=nodes.index)
        notes.append(f'peak load read from {pc[0] if pc else "nothing (all zero)"}')
    zone=None
    for c in ([zone_by] if zone_by else [])+['country','zone','system','disco']:
        if c and c in nodes.columns: zone=nodes[c].astype(str); zcol=c; break
    ids=nodes['node']
    numeric=pd.to_numeric(ids,errors='coerce')
    if numeric.isna().any() or numeric.duplicated().any():
        idmap={str(v):i+1 for i,v in enumerate(ids)}
        notes.append('bus ids are not all integers: renumbered 1..N, original id kept in bus_id')
    else:
        idmap={str(v):int(float(v)) for v in ids}
    def nid(v):
        k=str(v)
        if k in idmap: return idmap[k]
        try: return idmap.get(str(int(float(v))), -1)
        except (TypeError,ValueError): return -1
    out_nodes=pd.DataFrame(dict(node=[idmap[str(v)] for v in ids], name=_first(nodes,'name') if 'name' in nodes.columns else nodes['node'],
                                peak_MW=pd.to_numeric(peak,errors='coerce').fillna(0).clip(lower=0)))
    if zone is not None: out_nodes['zone']=zone.values; notes.append(f'zones are the `{zcol}` column')
    if any(str(v)!=str(idmap[str(v)]) for v in ids): out_nodes['bus_id']=ids.values
    for c in ('country','lat','lon','kV','kv'):
        if c in nodes.columns: out_nodes[c.lower() if c!='kV' else 'kV']=nodes[c].values
    vre=_vre_table(src)
    prof=pd.DataFrame(dict(hour=np.arange(8760)))

    # ---- load shapes
    ls=None
    for f in sorted(os.listdir(src)):
        if re.match(r'load_shape.*\.csv$',f) and (str(year) in f or ls is None): ls=f
    load_cols={}
    if ls:
        t=_read(src,ls)
        if {'month','hour','daytype'}<=set(t.columns):
            for c in t.columns:
                if c in ('month','hour','daytype'): continue
                load_cols[c]=_norm(_month_hour_daytype(t,c))
            notes.append(f'load shapes: month x hour x daytype from {ls}, expanded to 8,760 hours')
        else:
            t=t.iloc[:8760]
            for c in t.columns:
                if c in ('hour','time','time_utc'): continue
                load_cols[c]=_norm(pd.to_numeric(t[c],errors='coerce').fillna(0).to_numpy())
            notes.append(f'load shapes from {ls}')
    elif _read(src,'load_caps_month_hour.csv') is not None:
        t=_read(src,'load_caps_month_hour.csv'); t=t[t.year==t.year.min()] if 'year' in t.columns else t
        cal=pd.date_range('2001-01-01',periods=8760,freq='h'); we=cal.dayofweek>=5
        mcol=next(c for c in t.columns if c.lower()=='month'); hcol=next(c for c in t.columns if c.lower()=='hour')
        tt=t.set_index([mcol,hcol])
        hmin=int(t[hcol].min())
        for c in t.columns:
            if not c.endswith('_weekday'): continue
            z=c[:-len('_weekday')]; wcol=f'{z}_weekend' if f'{z}_weekend' in t.columns else c
            key=list(zip(cal.month, cal.hour+hmin))
            wd=tt[c].reindex(key).to_numpy(float); wk=tt[wcol].reindex(key).to_numpy(float)
            v=pd.Series(np.where(we,wk,wd)).interpolate(limit_direction='both').to_numpy()
            load_cols[z.replace(' ','_')]=_norm(v)
        notes.append('load shapes: month x hour x weekday/weekend from load_caps_month_hour.csv, by country')
    elif _read(src,'load_8760_2019.csv') is not None:
        t=_read(src,'load_8760_2019.csv').iloc[:8760]
        for c in t.columns[1:]: load_cols[c]=_norm(pd.to_numeric(t[c],errors='coerce').fillna(0).to_numpy())
        notes.append('load shapes from load_8760_2019.csv')
    if not load_cols:
        load_cols['load']=np.full(8760,0.75); notes.append('no load shape found: flat 75% of peak')
    if 'shape' in load_cols and len(load_cols)==1: load_cols={'load':load_cols['shape']}
    for c,v in load_cols.items(): prof['load' if c=='load' else f'load_{c}']=v
    if 'load' not in prof.columns:
        prof['load']=np.mean([prof[f'load_{c}'] for c in load_cols],axis=0)
    # bus -> shape column
    lp=[]
    lcol=_first(nodes,'load_col','load_rule')
    for i,r in nodes.iterrows():
        cands=[str(lcol.iloc[i]) if lcol is not None and pd.notna(lcol.iloc[i]) else None]
        for c in ('disco','zone','country','system'):
            if c in nodes.columns: cands.append(str(r[c]))
        pick=next((f'load_{c}' for c in cands if c and f'load_{c}' in prof.columns), '')
        lp.append(pick)
    if any(lp): out_nodes['load_profile']=lp

    # ---- plants
    g=_read(src,'generators.csv')
    fuels=_read(src,'fuels.csv'); fuel_price={}
    if fuels is not None:
        pcol=next((c for c in ('usd_mmbtu','usd_mmbtu_fca','price_usd_mmbtu') if c in fuels.columns), None)
        if pcol: fuel_price={str(a):_num(b) for a,b in zip(fuels[fuels.columns[0]], fuels[pcol])}
    hm=_read(src,'hydro_monthly.csv')
    hin=_read(src,'hydro_inflow_monthly.csv')
    rows=[]; stores=[]; dropped=0; known=set(out_nodes.node)
    gnode=_first(g,'node','bus')
    for i,r in g.iterrows():
        n=nid(gnode.iloc[i])
        if n not in known: dropped+=1; continue
        cod=_num(r.get('cod'),0); ret=_num(r.get('retire'),0)
        if cod and cod>year: dropped+=1; continue
        if ret and ret<=year: dropped+=1; continue
        if str(r.get('in_dispatch','True')).lower() in ('false','0','no'): dropped+=1; continue
        if str(r.get('status','')).lower() in ('candidate','planned','retired','cancelled'): dropped+=1; continue
        t=str(r['type']).lower(); mw=_num(r.get('mw'))
        if mw<=0: continue
        name=str(r.get('name', f'G{i}'))
        country=str(r.get('country', '') or '')
        rec=dict(name=name, node=n, mw=round(mw,3), vom=_num(r.get('vom'), 0))
        if t in ('bess','battery','storage'):
            stores.append(dict(name=name, node=n, mw=mw, mwh=_num(r.get('storage_mwh'), mw*storage_hours) or mw*storage_hours,
                               efficiency=_num(prm.get('rte') or prm.get('bess_rte'), 0.85) or 0.85, initial_mwh=0, vom=rec['vom']))
            continue
        if t in ('thermal','nuclear','gas','coal','oil','biomass'):
            hr=_num(r.get('hr'),0)
            fp=r.get('fuel_usd_mmbtu')
            fp=_num(fp,np.nan)
            if math.isnan(fp): fp=fuel_price.get(str(r.get('fuel')), fuel_price.get(str(r.get('fuel_class')), fuel_default_usd_mmbtu))
            rec.update(type='thermal', heat_rate=hr, fuel_usd_mmbtu=fp, min_mw=round(_num(r.get('min_frac'))*mw,3))
            su=_num(r.get('start_usd_mw'),np.nan)
            if su==su: rec['start_usd_mw']=su
        elif t.startswith('hydro') or t in ('ror','hydro_ror'):
            col=str(r.get('hydro_col','') or '')
            shape=None
            for tab in (hm, hin):
                if tab is not None and col in tab.columns:
                    shape=pd.to_numeric(tab.sort_values(tab.columns[0])[col],errors='coerce').fillna(0).to_numpy()[:12]; break
            if shape is None and hm is not None and country in hm.columns:
                shape=pd.to_numeric(hm[country],errors='coerce').fillna(0).to_numpy()[:12]
            if shape is None:
                shape=np.full(12,hydro_default_cf); notes.append(f'{name}: no monthly hydro data for {col or country!r}; {hydro_default_cf:.0%} capacity factor')
            if np.nanmax(shape)>1.5: shape=shape/np.nanmax(shape)*hydro_default_cf  # volumes, not factors
            hourly=_hourly_from_monthly(np.clip(shape,0,1))
            pcol=f'hydro_{re.sub(r"[^A-Za-z0-9_]","_",col or country or name)}'
            prof[pcol]=hourly
            rec.update(type='hydro', energy_mwh_year=round(float(mw*hourly.sum()),1), profile=pcol)
            if t in ('ror','hydro_ror'):
                rec['min_mw']=round(float(mw*hourly.min())*0.9,3)
        elif t in ('solar','pv','wind','wind_onshore','wind_offshore'):
            kind='wind' if 'wind' in t else 'solar'
            cands=[r.get('profile'), r.get('vre_col'), r.get('hydro_col'), f'{country}_{"pv" if kind=="solar" else "wind"}']
            pc=next((str(c) for c in cands if isinstance(c,str) and c in vre.columns), None)
            if pc is None:
                pref=('pv','PV','sol') if kind=='solar' else ('wind','WD','wd')
                pc=next((c for c in vre.columns if any(p in c for p in pref)), None)
                notes.append(f'{name}: no own {kind} profile; used {pc or "flat 20%"}')
            if pc is None: pc=f'flat_{kind}'; vre[pc]=0.2
            prof[pc]=vre[pc].to_numpy()[:8760]
            rec.update(type=kind, profile=pc)
        else:
            dropped+=1; notes.append(f'{name}: type {t!r} not modelled'); continue
        rows.append(rec)
    gens=pd.DataFrame(rows)
    cols=['name','node','type','mw','heat_rate','fuel_usd_mmbtu','vom','profile','min_mw','energy_mwh_year']
    gens=gens.reindex(columns=[c for c in cols if c in gens.columns])
    gens['name']=_unique(gens['name'])

    # ---- lines
    b=_read(src,'branches.csv'); br=[]
    unenforced=_num(prm.get('generic_110kv_unenforced_mva'),0) if str(prm.get('generic_110kv_limits','1')).strip() in ('0','0.0') else 0
    if unenforced: notes.append(f'generic 110 kV limits not enforced, as in the source model (generic_110kv_limits = 0): {unenforced:g} MVA')
    lines=_read(src,'lines.csv'); trafos=_read(src,'transformers.csv')
    if lines is not None and (b is None or len(lines)>len(b)):
        # The nodal network is lines.csv plus transformers.csv; branches.csv is then the reduced backbone.
        parts=[lines.assign(name=[f'L{i}' for i in range(len(lines))]) ]
        if trafos is not None: parts.append(trafos.assign(name=[f'T{i}' for i in range(len(trafos))], status='existing'))
        b=pd.concat(parts, ignore_index=True)
        notes.append('network built from lines.csv and transformers.csv')
    mva=_first(b,'MVA','MW','mva'); x=_first(b,'X','x_pu','x')
    for i,r in b.iterrows():
        a,c=nid(r['from']),nid(r['to'])
        if a not in known or c not in known or a==c: continue
        if _num(r.get('cod'),0)>year: continue
        if str(r.get('status','existing')).lower() in ('planned','candidate','retired','cancelled','proposed','future','decommissioned'): continue
        m=_num(mva.iloc[i] if mva is not None else 0); xv=_num(x.iloc[i] if x is not None else 0)
        if unenforced and _num(r.get('kV') or r.get('kv'),999)<=132 and ('generic' in str(r.get('rating_basis','')).lower() or str(r.get('mva_src','')).upper().startswith('GENERIC')):
            m=unenforced
        if m<=0: continue
        xv=max(xv,1e-3)  # tiny reactances make the LP ill-conditioned (see the SAPP nodal notes)
        br.append(dict(name=str(r.get('name') if 'name' in b.columns and pd.notna(r.get('name')) else f'{a}-{c}-{int(_num(r.get("ckt"),1))}'),
                       **{'from':a,'to':c}, MVA=round(m,2), x_pu=round(xv,6), loss_pct=round(_num(r.get('loss_pct'),1.5),3)))
    branches=pd.DataFrame(br,columns=['name','from','to','MVA','x_pu','loss_pct'])
    branches['name']=_unique(branches['name'])

    # ---- exports modelled as load in the source (CASA-1000 to Pakistan)
    inter=[]
    pexp=_num(prm.get('pak_export_value_usd_mwh'),0)
    if pexp>0 and 'country' in out_nodes.columns:
        m=(out_nodes.country.astype(str)=='PAK')&(out_nodes.peak_MW>0)
        for r in out_nodes[m].to_dict('records'):
            inter.append(dict(name=f'Export to Pakistan at {r["name"]}', node=r['node'], import_mw=0, export_mw=r['peak_MW'], price_usd_mwh=pexp))
        if m.any():
            notes.append(f'Pakistan buses ({int(m.sum())}) are an export point valued at {pexp:g} $/MWh (pak_export_value_usd_mwh), not local load')
            out_nodes.loc[m,'peak_MW']=0.
    # ---- settings
    res=_read(src,'reserves.csv'); reserve_mw=0.
    if res is not None and 'product' in res.columns:
        for p,v in zip(res['product'],res['value']):
            if str(p).lower() in ('spin_total_mw','spinning_mw','fcr_mw','spin_mw'): reserve_mw=_num(v)
    growth=_read(src,'growth.csv'); g_rate=0.0
    if growth is not None and 'year' in growth.columns:
        gy=growth.set_index('year')
        if base_year in gy.index and year in gy.index and year>base_year:
            ratio=(gy.loc[year]/gy.loc[base_year]).replace([np.inf,-np.inf],np.nan).dropna()
            if len(ratio): g_rate=float(ratio.mean()**(1/(year-base_year))-1)
    ref=ref_node or (nid(prm.get('ref_node')) if prm.get('ref_node') is not None else 0) or int(out_nodes.node.iloc[0])
    if ref not in known: ref=int(out_nodes.node.iloc[0])
    cfg=dict(title=title or src.parent.name, region=region or 'Other', description=description, source=source,
             base_year=base_year, discount_rate=_num(prm.get('discount_rate') or prm.get('disc_rate'),0.08),
             voll_usd_mwh=_num(prm.get('voll_usd_mwh'),1500), ref_node=ref, demand_growth=round(g_rate,4),
             converted_for_year=year)
    if reserve_mw>0: cfg['reserve_up_mw']=reserve_mw
    # Unit commitment inputs are carried but commitment stays off until the user turns it on.
    for k,dst in (('uc_min_up_h_thermal','uc_min_up_h'),('uc_min_down_h_thermal','uc_min_down_h'),('uc_start_usd_mw_thermal','uc_start_usd_mw')):
        if prm.get(k) is not None: cfg[dst]=_num(prm.get(k))
    cfg['unit_commitment']=False
    # ---- regions and wheeling
    wh=_read(src,'wheeling.csv')
    if wh is not None and 'usd_mwh' in wh.columns and len(wh):
        wh=wh[['a','b','usd_mwh']].dropna(subset=['a','b'])
        if len(wh):
            wh.to_csv(dest/'wheeling.csv',index=False); notes.append(f'wheeling charges for {len(wh)} borders from wheeling.csv')
    region_top=pool or region
    if zone is not None and region_top:
        rows=[]
        if 'country' in out_nodes.columns and zcol!='country':
            pairs=dict(zip(out_nodes['zone'].astype(str),out_nodes['country'].astype(str)))
            rows+=[dict(region=z,parent=c) for z,c in sorted(pairs.items()) if z!=c]
            rows+=[dict(region=c,parent=region_top) for c in sorted(set(pairs.values()))]
        else:
            rows+=[dict(region=z,parent=region_top) for z in sorted(set(out_nodes['zone'].astype(str)))]
        pd.DataFrame(rows,columns=['region','parent','max_export_mw','max_import_mw']).to_csv(dest/'regions.csv',index=False)
        notes.append(f'regions.csv: each zone rolls up to {"its country, then " if "country" in out_nodes.columns and zcol!="country" else ""}{region_top}')
    # ---- write
    (dest/'case.json').write_text(json.dumps(cfg,indent=1)+'\n')
    out_nodes.to_csv(dest/'nodes.csv',index=False)
    gens.to_csv(dest/'generators.csv',index=False)
    branches.to_csv(dest/'branches.csv',index=False)
    prof=prof.loc[:,~prof.columns.duplicated()]
    prof.round(4).to_csv(dest/'profiles.csv',index=False)
    if stores: pd.DataFrame(stores).to_csv(dest/'storage.csv',index=False)
    if inter: pd.DataFrame(inter).to_csv(dest/'interchange.csv',index=False)
    summary=dict(nodes=len(out_nodes), generators=len(gens), storage=len(stores), branches=len(branches),
                 dropped_plants=dropped, peak_MW=round(float(out_nodes.peak_MW.sum()),1),
                 capacity_MW=round(float(gens.mw.sum()),1) if len(gens) else 0.0)
    text=[f'# Conversion notes: {cfg["title"]}', '', f'Converted from `{src}` for {year}.', '',
          '| item | value |','|---|---|']+[f'| {k} | {v} |' for k,v in summary.items()]+['', '## Assumptions', '']+[f'- {n}' for n in dict.fromkeys(notes)]
    (dest/'conversion_notes.md').write_text('\n'.join(text)+'\n')
    return dict(summary, notes=notes)

def _unique(s):
    seen={}; out=[]
    for v in s.astype(str):
        if v in seen: seen[v]+=1; out.append(f'{v} ({seen[v]})')
        else: seen[v]=1; out.append(v)
    return out

def _write_case(dest, cfg, nodes, gens, branches, prof, storage=None, notes=()):
    dest=Path(dest); dest.mkdir(parents=True, exist_ok=True)
    (dest/'case.json').write_text(json.dumps(cfg,indent=1)+'\n')
    nodes.to_csv(dest/'nodes.csv',index=False); gens.to_csv(dest/'generators.csv',index=False)
    branches.to_csv(dest/'branches.csv',index=False); prof.round(4).to_csv(dest/'profiles.csv',index=False)
    if storage is not None and len(storage): storage.to_csv(dest/'storage.csv',index=False)
    summary=dict(nodes=len(nodes), generators=len(gens), storage=0 if storage is None else len(storage), branches=len(branches),
                 peak_MW=round(float(nodes.peak_MW.sum()),1), capacity_MW=round(float(gens.mw.sum()),1))
    text=[f'# Conversion notes: {cfg["title"]}','','| item | value |','|---|---|']+[f'| {k} | {v} |' for k,v in summary.items()]+['','## Assumptions','']+[f'- {n}' for n in dict.fromkeys(notes)]
    (dest/'conversion_notes.md').write_text('\n'.join(text)+'\n')
    return summary

def from_timeslice_nodal(src, dest, year=None, title=None, region=None, description='', source=''):
    """liberia-model style nodal data (buses, hourly demand by zone, generators by tech, profiles by q/d/t)."""
    src=Path(src); notes=[]
    buses=_read(src,'buses.csv'); dem=_read(src,'demand.csv'); gen=_read(src,'generators.csv')
    br=_read(src,'branches.csv'); pr=_read(src,'profiles.csv'); st=_read(src,'storage.csv')
    fp=_read(src,'fuel_prices.csv'); res=_read(src,'country_reserves.csv')
    year=year or int(dem.year.max())
    idmap={str(b):i+1 for i,b in enumerate(buses.bus)}
    prof=pd.DataFrame(dict(hour=np.arange(8760)))
    peaks=[]; lps=[]
    for b,z in zip(buses.bus,buses.zone):
        d=dem[(dem.zone==z)&(dem.year==dem.year.max())].sort_values(['q','d','t']).mw.to_numpy(float)[:8760]
        if len(d)<8760: d=np.resize(d,8760)
        pk=float(d.max()) if len(d) else 0.
        peaks.append(pk); prof[f'load_{b}']=d/pk if pk>0 else 0.; lps.append(f'load_{b}')
    prof['load']=prof[lps].mean(axis=1) if lps else 0.
    nodes=pd.DataFrame(dict(node=[idmap[str(b)] for b in buses.bus], name=buses.bus, peak_MW=np.round(peaks,3),
                            zone=buses.zone, load_profile=lps, bus_id=buses.bus))
    for p in pr.profile.unique():
        v=pr[pr.profile==p].sort_values(['q','d','t']).cf.to_numpy(float)[:8760]
        prof[p]=np.clip(np.resize(v,8760),0,1)
    price={str(f):float(v) for f,v in zip(fp.fuel,fp.price)} if fp is not None else {}
    rows=[]
    for r in gen.to_dict('records'):
        if str(r.get('status','existing'))!='existing' or _num(r.get('capacity_mw'))<=0: continue
        k=str(r.get('kind','')).lower(); n=idmap.get(str(r.get('bus') or r.get('zone')))
        if n is None: continue
        rec=dict(name=str(r['gen']), node=n, mw=_num(r['capacity_mw']), vom=_num(r.get('vom_usd_per_mwh')))
        p=r.get('profile') if isinstance(r.get('profile'),str) and r.get('profile') in prof.columns else None
        if k.startswith('hydro'):
            shape=prof[p].to_numpy() if p else np.full(8760,0.45)
            rec.update(type='hydro', energy_mwh_year=round(float(rec['mw']*shape.sum()),1), profile=p or '')
            if p is None: notes.append(f'{rec["name"]}: no inflow profile, 45% capacity factor')
        elif k in ('solar','pv','wind') or 'solar' in k or 'wind' in k:
            rec.update(type='wind' if 'wind' in k else 'solar', profile=p or '')
        elif 'import' in k:
            rec.update(type='thermal', heat_rate=0, fuel_usd_mmbtu=0, profile=p or '')
            rec['vom']=_num(r.get('vom_usd_per_mwh'), 0) or 150.0
            notes.append(f'{rec["name"]}: import modelled as a plant priced at {rec["vom"]:g} $/MWh, limited by its licence profile')
        else:
            rec.update(type='thermal', heat_rate=_num(r.get('heat_rate')), fuel_usd_mmbtu=price.get(str(r.get('fuel')), 0.))
        rows.append(rec)
    gens=pd.DataFrame(rows)
    gens['name']=_unique(gens['name'])
    branches=pd.DataFrame([dict(name=str(r['branch']), **{'from':idmap[str(r['from_bus'])],'to':idmap[str(r['to_bus'])]},
                                MVA=_num(r['rate_mw']), x_pu=max(_num(r['x_pu']),1e-3), loss_pct=round(100*_num(r.get('loss_factor')),3))
                           for r in br.to_dict('records') if not _num(r.get('candidate'))])
    storage=None
    if st is not None and len(st):
        storage=pd.DataFrame([dict(name=str(r[st.columns[0]]), node=idmap.get(str(r.get('bus') or r.get('zone')),1),
                                   mw=_num(r.get('power_mw') or r.get('p_mw') or r.get('capacity_mw')),
                                   mwh=_num(r.get('energy_mwh') or r.get('e_mwh')), efficiency=_num(r.get('eff') or r.get('efficiency'),0.85))
                              for r in st.to_dict('records')])
        storage=storage[(storage.mw>0)&(storage.mwh>0)]
    cfg=dict(title=title, region=region, description=description, source=source, base_year=int(year), voll_usd_mwh=1500,
             ref_node=1, demand_growth=0.0, converted_for_year=int(year))
    if res is not None and len(res): cfg['reserve_up_mw']=float(res.spin_req_mw.iloc[0])
    return _write_case(dest, cfg, nodes, gens, branches, prof, storage, notes)

def from_sapp_zonal(src, dest, title=None, region=None, description='', source='', zar_per_usd=18.0):
    """sapp-model zonal inputs (zones, links, generators with ZAR costs, timeseries_2024.csv)."""
    src=Path(src); notes=[f'generator costs converted from ZAR/MWh at {zar_per_usd:g} ZAR per USD']
    z=_read(src,'zones.csv'); g=_read(src,'generators.csv'); l=_read(src,'links.csv'); st=_read(src,'storage.csv')
    ts=_read(src,'timeseries_2024.csv')
    ts=ts[~((pd.to_datetime(ts.time).dt.month==2)&(pd.to_datetime(ts.time).dt.day==29))].iloc[:8760].reset_index(drop=True)
    notes.append('2024 time series with 29 February removed')
    idmap={zz:i+1 for i,zz in enumerate(z.zone)}
    prof=pd.DataFrame(dict(hour=np.arange(8760)))
    za=ts.za_demand.to_numpy(float)-ts.other_re_mw.to_numpy(float)
    prof['load_ZA']=za/za.max(); prof['load']=ts['shape'].to_numpy(float)/ts['shape'].max()
    peaks=[]; lps=[]
    for r in z.to_dict('records'):
        if r['country']=='ZA': peaks.append(float(za.max())*float(r['load_share'] or 0)); lps.append('load_ZA')
        else: peaks.append(_num(r.get('peak_mw'))); lps.append('load')
    nodes=pd.DataFrame(dict(node=[idmap[x] for x in z.zone], name=z.zone, peak_MW=np.round(peaks,1), zone=z.country,
                            country=z.country, lat=z.lat, lon=z.lon, load_profile=lps))
    notes.append('South African zones follow the 2024 national demand less embedded renewables, split by load_share; other countries follow the shared shape at their peak')
    for c in ('cf_wind','cf_pv','cf_csp','coal_avail','nuc_avail'):
        if c in ts.columns: prof[c]=ts[c].clip(0,1).to_numpy()
    rows=[]
    for r in g.to_dict('records'):
        tech=str(r['tech']).lower(); mw=_num(r['p_mw']); n=idmap.get(r['zone'])
        if n is None or mw<=0: continue
        rec=dict(name=str(r['name']), node=n, mw=mw)
        av=r.get('avail') if isinstance(r.get('avail'),str) and r.get('avail') in prof.columns else ''
        if 'hydro' in tech:
            cf=_num(r.get('hydro_cf'),0.45) or 0.45
            rec.update(type='hydro', energy_mwh_year=round(mw*cf*8760,1), vom=round(_num(r['cost'])/zar_per_usd,2))
        elif tech in ('wind','pv','solar','csp'):
            rec.update(type='wind' if tech=='wind' else 'solar', profile={'wind':'cf_wind','pv':'cf_pv','solar':'cf_pv','csp':'cf_csp'}[tech], vom=0.)
        else:
            rec.update(type='thermal', heat_rate=0., fuel_usd_mmbtu=0., vom=round(_num(r['cost'])/zar_per_usd,2), profile=av)
        rows.append(rec)
    gens=pd.DataFrame(rows); gens['name']=_unique(gens['name'])
    branches=pd.DataFrame([dict(name=f'{r["a"]}-{r["b"]}', **{'from':idmap[r['a']],'to':idmap[r['b']]}, MVA=_num(r['cap_mw']), x_pu=0.05, loss_pct=1.0)
                           for r in l.to_dict('records') if r['a'] in idmap and r['b'] in idmap])
    notes.append('links are transfer limits; reactance 0.05 pu on every link (run zonal mode for a transport model)')
    storage=pd.DataFrame([dict(name=r['name'], node=idmap[r['zone']], mw=r['p_mw'], mwh=r['e_mwh'], efficiency=r['eff'], initial_mwh=0.5*r['e_mwh'])
                          for r in st.to_dict('records') if r['zone'] in idmap]) if st is not None else None
    cfg=dict(title=title, region=region, description=description, source=source, base_year=2024, voll_usd_mwh=1500,
             ref_node=idmap.get('ZA_GP',1), demand_growth=0.0, mode='zonal',
             zones={str(idmap[x]):x for x in z.zone})
    nodes=nodes.drop(columns=['zone']); nodes['zone']=z.zone.values
    return _write_case(dest, cfg, nodes, gens, branches, prof, storage, notes)

THERMAL_EU=('gas_ccgt','gas_ocgt','gas_other','hard_coal','lignite','oil','nuclear','biomass','biogas','waste','geothermal','other')

def from_europe_zonal(src, dest, title=None, region=None, description='', source='', usd_per_eur=1.12):
    """europe-validation inputs_zonal (TYNDP-style zones, NTC links, 2019 load and VRE, EUR costs)."""
    src=Path(src); notes=[f'costs converted from EUR at {usd_per_eur:g} USD per EUR; fuel and carbon at 2019 annual means']
    n=_read(src,'nodes.csv'); g=_read(src,'generators.csv'); b=_read(src,'branches.csv')
    ld=_read(src,'load_8760_2019.csv').iloc[:8760]; vre=_vre_table(src); hm=_read(src,'hydro_monthly.csv')
    sites=_read(src,'vre_sites.csv'); fuel=_read(src,'fuel_prices.csv'); carbon=_read(src,'carbon.csv')
    fp=fuel.groupby('fuel').eur_mwh_th.mean().to_dict(); co2=float(carbon.eur_t.iloc[0]) if carbon is not None and len(carbon) else 0.
    idmap={str(x):i+1 for i,x in enumerate(n.node)}
    xy=sites.groupby('node')[['lat','lon']].mean() if sites is not None else pd.DataFrame()
    prof=pd.DataFrame(dict(hour=np.arange(8760))); peaks=[]; lps=[]
    for x,pk in zip(n.node,n.peak_MW):
        if x in ld.columns:
            v=pd.to_numeric(ld[x],errors='coerce').fillna(0).to_numpy(float); m=v.max()
            prof[f'load_{x}']=v/m if m>0 else 0.; peaks.append(float(m)); lps.append(f'load_{x}')
        else:
            peaks.append(0.); lps.append('')
    prof['load']=0.7
    nodes=pd.DataFrame(dict(node=[idmap[str(x)] for x in n.node], name=n.name, peak_MW=np.round(peaks,1), zone=n.country,
                            country=n.country, load_profile=lps, bus_id=n.node,
                            lat=[xy.lat.get(x, np.nan) if len(xy) else np.nan for x in n.node],
                            lon=[xy.lon.get(x, np.nan) if len(xy) else np.nan for x in n.node]))
    notes.append('zone peaks are the 2019 hourly maxima from load_8760_2019.csv; bus coordinates are the mean of each zone\'s VRE sites')
    rows=[]; stores=[]
    for r in g.to_dict('records'):
        nd=idmap.get(str(r['node'])); t=str(r['type']); mw=_num(r['mw'])
        if nd is None or mw<=0: continue
        name=str(r['name'])
        if t in ('bess','phs'):
            stores.append(dict(name=name, node=nd, mw=mw, mwh=_num(r.get('storage_mwh'), mw*(4 if t=='bess' else 8)) or mw*4,
                               efficiency=0.88 if t=='bess' else 0.75, initial_mwh=0, vom=0)); continue
        if t in ('solar','wind_onshore','wind_offshore'):
            pc=f'{r["node"]}_{t}'
            if pc not in vre.columns: notes.append(f'{name}: no profile {pc}'); continue
            prof[pc]=vre[pc].to_numpy(); rows.append(dict(name=name,node=nd,type='solar' if t=='solar' else 'wind',mw=mw,profile=pc,vom=0.)); continue
        if t in ('hydro_res','ror'):
            c=str(r.get('hydro_col') or r.get('country'))
            sh=pd.to_numeric(hm[c],errors='coerce').fillna(0.4).to_numpy()[:12] if hm is not None and c in hm.columns else np.full(12,0.4)
            hourly=_hourly_from_monthly(np.clip(sh,0,1)); pc=f'hydro_{c}'; prof[pc]=hourly
            rec=dict(name=name,node=nd,type='hydro',mw=mw,energy_mwh_year=round(float(mw*hourly.sum()),1),profile=pc,vom=_num(r.get('vom_eur_mwh'))*usd_per_eur)
            if t=='ror': rec['min_mw']=round(float(mw*hourly.min())*0.9,2)
            rows.append(rec); continue
        eff=_num(r.get('efficiency'),0.4) or 0.4
        cost=(fp.get(str(r.get('fuel')),0.)/eff + _num(r.get('co2_t_mwhth'))*co2/eff + _num(r.get('vom_eur_mwh')))*usd_per_eur
        rows.append(dict(name=name,node=nd,type='thermal',mw=mw,heat_rate=0.,fuel_usd_mmbtu=0.,vom=round(cost,2),
                         min_mw=round(_num(r.get('min_frac'))*mw,1)))
    gens=pd.DataFrame(rows); gens['name']=_unique(gens['name'])
    notes.append('thermal cost = (fuel / efficiency + CO2 x carbon price / efficiency + VOM) in the vom column')
    br=[]
    for i,r in enumerate(b.to_dict('records')):
        a,c=idmap.get(str(r['from'])),idmap.get(str(r['to']))
        if a is None or c is None: continue
        if str(r.get('status','')).lower() in ('planned','candidate'): continue
        m=(_num(r.get('ntc_fwd_MW'))+_num(r.get('ntc_bwd_MW')))/2
        if m>0: br.append(dict(name=f'{r["from"]}-{r["to"]}',**{'from':a,'to':c},MVA=round(m,1),x_pu=0.05,loss_pct=_num(r.get('loss_pct'))))
    notes.append('borders are NTCs: the mean of the two directions, as a transfer limit (run in zonal mode)')
    branches=pd.DataFrame(br); branches['name']=_unique(branches['name'])
    cfg=dict(title=title, region=region, description=description, source=source, base_year=2019, voll_usd_mwh=3000,
             ref_node=idmap.get('DE00_DE1',1), demand_growth=0.0, mode='zonal')
    nodes=nodes.drop(columns=['zone']); nodes['zone']=n.node.astype(str).values
    s=_write_case(dest, cfg, nodes, gens, branches, prof, pd.DataFrame(stores), notes)
    obs=_read(src,'observed_da_prices_2019.csv')
    if obs is not None: obs.iloc[:8760].to_csv(Path(dest)/'observed_prices_2019_eur.csv', index=False)
    return s

# Illustrative US costs by EIA-860 technology: (open-pcm type, heat rate MMBtu/MWh, fuel $/MMBtu, VOM $/MWh)
US_TECH={
    'Conventional Steam Coal':('thermal',10.4,2.2,4.5), 'Coal Integrated Gasification Combined Cycle':('thermal',9.5,2.2,7),
    'Natural Gas Fired Combined Cycle':('thermal',6.9,3.2,2.5), 'Natural Gas Fired Combustion Turbine':('thermal',10.8,3.2,5),
    'Natural Gas Internal Combustion Engine':('thermal',8.9,3.2,6), 'Natural Gas Steam Turbine':('thermal',10.6,3.2,4),
    'Natural Gas with Compressed Air Storage':('thermal',10.8,3.2,5), 'Other Natural Gas':('thermal',10.8,3.2,5),
    'Petroleum Liquids':('thermal',11.0,16.0,6), 'Petroleum Coke':('thermal',10.5,3.0,5), 'Nuclear':('thermal',10.4,0.7,2.5),
    'Landfill Gas':('thermal',11.5,1.0,6), 'Wood/Wood Waste Biomass':('thermal',13.0,2.5,5), 'Other Waste Biomass':('thermal',13.0,1.0,5),
    'Municipal Solid Waste':('thermal',16.0,0.5,8), 'Geothermal':('thermal',0,0,3), 'All Other':('thermal',11.0,4.0,5),
    'Other Gases':('thermal',10.8,3.2,5), 'Coal Integrated Gasification':('thermal',9.5,2.2,7),
    'Conventional Hydroelectric':('hydro',0,0,1.5), 'Hydroelectric Pumped Storage':('storage',0,0,0),
    'Batteries':('storage',0,0,0.5), 'Flywheels':('storage',0,0,0.5),
    'Solar Photovoltaic':('solar',0,0,0), 'Solar Thermal with Energy Storage':('solar',0,0,0), 'Solar Thermal without Energy Storage':('solar',0,0,0),
    'Onshore Wind Turbine':('wind',0,0,0), 'Offshore Wind Turbine':('wind',0,0,0),
}

def _solar_shape(lat, tz_offset=-6):
    """Clear-sky-style hourly solar capacity factor at a latitude, local standard time, 2001 calendar."""
    h=np.arange(8760); doy=h//24; hr=h%24+0.5
    decl=23.44*np.sin(np.radians(360*(284+doy)/365))
    ha=15*(hr-12)
    el=np.degrees(np.arcsin(np.sin(np.radians(lat))*np.sin(np.radians(decl))+np.cos(np.radians(lat))*np.cos(np.radians(decl))*np.cos(np.radians(ha))))
    cf=np.clip(np.sin(np.radians(np.clip(el,0,90))),0,1)**1.2*0.85
    return cf

def _wind_shape(seed=1):
    """Synthetic wind capacity factor: seasonal and diurnal cycle plus persistent weather noise. Mean about 0.36."""
    rng=np.random.default_rng(seed); h=np.arange(8760)
    noise=np.convolve(rng.normal(0,1,8760+48),np.ones(48)/48,mode='valid')[:8760]*3.0
    cf=0.36+0.08*np.cos(2*np.pi*(h/8760-0.1))+0.06*np.cos(2*np.pi*((h%24)-3)/24)+0.18*noise
    return np.clip(cf,0,0.95)

def from_iso_atlas(network_json, dest, title=None, region='United States', description='', source='', utc_offset=-6):
    """A WattView ISO network atlas extract (network.json) as an illustrative nodal case.

    The atlas has the network, plant units and county-allocated load but no costs or hourly series, so this
    adds stated assumptions: costs by technology (US_TECH), a load shape built from the atlas' seasonal
    snapshots, a clear-sky solar shape and a synthetic wind shape. It is a teaching and screening model,
    not a validated ISO model.
    """
    net=json.loads(Path(network_json).read_text())
    notes=['public-data network (HIFLD lines, EIA-860 units, county load); not an ISO operational model',
           'plant costs are generic by technology (see US_TECH in open_pcm/convert.py), not market offers',
           'hourly load shape built from the atlas seasonal snapshots at 02, 08, 14 and 20 h; solar is a clear-sky shape; wind is synthetic']
    nodes=net['nodes']; idmap={x['id']:i+1 for i,x in enumerate(nodes)}
    # load shape: sum of the snapshots by season and hour, interpolated through the day and across seasons
    seasons=['winter','spring','summer','autumn']; snap_h=[2,8,14,20]
    tot=np.zeros((4,4))
    for x in nodes:
        s=x.get('load_snapshots_mw') or {}
        for i,se in enumerate(seasons):
            v=s.get(se)
            if v: tot[i]+=np.asarray(v,float)
    day=np.zeros((4,24))
    for i in range(4):
        day[i]=np.interp(np.arange(24), snap_h+[26], list(tot[i])+[tot[i][0]], period=24)
    centre=np.array([15,105,196,288])  # mid-Jan, mid-Apr, mid-Jul, mid-Oct day of year
    doy=np.arange(365); w=np.zeros((365,4))
    for d in doy:
        dist=np.abs(((d-centre+182)%365)-182); k=np.argsort(dist)[:2]; a,b=dist[k]
        w[d,k[0]]=b/(a+b) if a+b else 1; w[d,k[1]]=a/(a+b) if a+b else 0
    shape=(w@day).reshape(-1)
    shape=shape/shape.max() if shape.max()>0 else np.full(8760,0.7)
    prof=pd.DataFrame(dict(hour=np.arange(8760), load=np.round(shape,4)))
    mean_shape=float(shape.mean())
    # Boundary buses shared with a neighbouring ISO are context in the atlas. Their load belongs here only if
    # their county also has plants in this ISO; otherwise (Houston in the MISO extract, say) it is dropped.
    gen_counties={str(g.get('county_fips')) for g in net['generators'] if g.get('status')=='OP'}
    dropped_load=0.
    def node_load(x):
        nonlocal dropped_load
        v=float(x.get('load_mean_mw') or 0)
        if len(x.get('iso_memberships') or [])>1 and str(x.get('county_fips')) not in gen_counties:
            dropped_load+=v; return 0.
        return v
    rows=[]
    for x in nodes:
        rows.append(dict(node=idmap[x['id']], name=str(x.get('name') or x['id'])[:60], peak_MW=round(node_load(x)/mean_shape,3),
                         zone=str(x.get('state') or ''), county=str(x.get('county_fips') or ''), lat=x.get('lat'), lon=x.get('lon'), bus_id=x['id']))
    nd=pd.DataFrame(rows)
    if dropped_load: notes.append(f'{dropped_load:,.0f} MW of mean load on boundary buses shared with another ISO, in counties with no plants here, was left out')
    notes.append('bus peak = atlas mean load / mean of the shape, so energy matches the atlas; bus peaks are not coincident')
    # lines
    br=[]; skipped=0
    for l in net['lines']:
        p=l.get('parameters') or {}
        a,b=idmap.get(l.get('from')),idmap.get(l.get('to'))
        if a is None or b is None or a==b or l.get('same_node') or not p.get('x_pu') or not p.get('thermal_mw_proxy'):
            skipped+=1; continue
        if str(l.get('status','')).upper() not in ('IN SERVICE','NOT AVAILABLE',''): skipped+=1; continue
        br.append(dict(name=l['id'].replace('hifld-line:','L'), **{'from':a,'to':b}, MVA=round(float(p['thermal_mw_proxy']),1),
                       x_pu=max(round(float(p['x_pu']),6),1e-3), loss_pct=round(min(3.0,0.5+0.01*float(l.get('length_km') or 0)),3)))
    notes.append(f'{skipped} line records without parameters, endpoints or in-service status were left out')
    branches=pd.DataFrame(br)
    # Islands: the atlas does not bridge gaps in the line data, so every bus outside the largest island is tied
    # to its nearest bus on the main grid by an unconstrained link. Otherwise their load could never be served.
    xy=nd.set_index('node')[['lat','lon']].astype(float)
    parent={int(n):int(n) for n in nd.node}
    def find(a):
        while parent[a]!=a: parent[a]=parent[parent[a]]; a=parent[a]
        return a
    for r in br: parent[find(r['from'])]=find(r['to'])
    comp=pd.Series({n:find(n) for n in parent})
    main=comp.value_counts().idxmax(); main_nodes=comp[comp==main].index
    cx=xy.loc[main_nodes]
    ties=0
    for root,members in comp[comp!=main].groupby(comp[comp!=main]):
        mem=members.index
        if nd.set_index('node').loc[mem,'peak_MW'].sum()<=0: continue
        best=None
        for n in mem:
            r=xy.loc[n]
            if np.isnan(r.lat): continue
            d=((cx.lat-r.lat)**2+((cx.lon-r.lon)*np.cos(np.radians(r.lat)))**2)
            k=d.idxmin()
            if best is None or d[k]<best[0]: best=(d[k],int(n),int(k))
        if best:
            ties+=1; br.append(dict(name=f'tie{best[1]}', **{'from':best[1],'to':best[2]}, MVA=9999., x_pu=0.01, loss_pct=1.0))
    if ties: notes.append(f'{ties} islands with load tied to the nearest bus on the main grid by an unconstrained link')
    branches=pd.DataFrame(br); branches['name']=_unique(branches['name'])
    # plants
    gens=[]; stores=[]; lat0=float(np.nanmedian(nd.lat.astype(float)))
    prof['solar']=np.round(_solar_shape(lat0),4); prof['wind']=np.round(_wind_shape(),4)
    for g in net['generators']:
        if g.get('status')!='OP': continue
        tech=g.get('technology'); spec=US_TECH.get(tech)
        if spec is None: notes.append(f'technology {tech!r} not modelled'); continue
        n=idmap.get(g.get('suggested_bus'))
        if n is None:
            if g.get('lat') is None: continue
            d=((xy.lat-g['lat'])**2+((xy.lon-g['lon'])*np.cos(np.radians(g['lat'])))**2); n=int(d.idxmin())
        mw=float(g.get('summer_mw') or g.get('capacity_mw') or 0)
        if mw<=0: continue
        name=f'{g.get("name")} {g.get("generator_id")}'
        t,hr,fuel,vom=spec
        if t=='storage':
            stores.append(dict(name=name,node=n,mw=mw,mwh=mw*(2 if tech!='Hydroelectric Pumped Storage' else 10),efficiency=0.85 if tech=='Batteries' else 0.78,initial_mwh=0,vom=vom)); continue
        rec=dict(name=name,node=n,type=t,mw=round(mw,2),vom=vom)
        if t=='thermal': rec.update(heat_rate=hr,fuel_usd_mmbtu=fuel)
        elif t=='hydro': rec.update(energy_mwh_year=round(mw*0.38*8760,1))
        else: rec.update(profile=t)
        gens.append(rec)
    notes.append('batteries are 2 h and pumped hydro 10 h; hydro has a 38% annual capacity factor')
    gens=pd.DataFrame(gens); gens['name']=_unique(gens['name'])
    st=pd.DataFrame(stores)
    if len(st): st['name']=_unique(st['name'])
    connected=list(main_nodes)
    biggest=nd[nd.node.isin(connected)].sort_values('peak_MW').node.iloc[-1]
    cfg=dict(title=title, region=region, description=description, source=source, base_year=2025, voll_usd_mwh=5000,
             ref_node=int(biggest), demand_growth=0.02, spill_usd_mwh=0)
    return _write_case(dest, cfg, nd, gens, branches, prof, st, notes)

def reduce_case(src, dest, column, title=None, note=None, min_import=None):
    """Merge the buses of a case folder by `column` of nodes.csv (for example a county code).

    Lines inside a group are dropped. Lines between two groups are merged: ratings add, reactances combine
    in parallel, losses are rating-weighted. Coordinates are load-weighted means.
    """
    src=Path(src); dest=Path(dest); dest.mkdir(parents=True, exist_ok=True)
    n=pd.read_csv(src/'nodes.csv'); g=pd.read_csv(src/'generators.csv'); b=pd.read_csv(src/'branches.csv')
    grp=n[column].astype(str).where(n[column].notna() & (n[column].astype(str)!='nan'), 'bus'+n.node.astype(str))
    keys=sorted(grp.unique()); gid={k:i+1 for i,k in enumerate(keys)}
    to=dict(zip(n.node, [gid[k] for k in grp]))
    rows=[]
    for k in keys:
        m=n[grp==k]; w=m.peak_MW.clip(lower=0)+1e-6
        rec=dict(node=gid[k], name=k, peak_MW=round(float(m.peak_MW.sum()),3))
        for c in ('lat','lon'):
            if c in m.columns: rec[c]=round(float(np.average(m[c].astype(float),weights=w)),5)
        for c in ('zone','country','state'):
            if c in m.columns: rec[c]=m[c].mode().iloc[0] if len(m[c].mode()) else ''
        if 'load_profile' in m.columns: rec['load_profile']=m.load_profile.mode().iloc[0]
        rows.append(rec)
    nodes=pd.DataFrame(rows)
    g['node']=g.node.map(to)
    agg={}
    for r in b.to_dict('records'):
        a,c=to.get(r['from']),to.get(r['to'])
        if a is None or c is None or a==c: continue
        k=(min(a,c),max(a,c)); e=agg.setdefault(k,[0.,0.,0.])
        e[0]+=float(r['MVA']); e[1]+=1/max(float(r['x_pu']),1e-6); e[2]+=float(r['MVA'])*float(r.get('loss_pct',1.0))
    raised=0
    if min_import:
        # Public line data miss circuits (underground, unparameterised), which can leave a city unable to import its
        # load. Scale a group's ties up until they carry min_import x (peak - local capacity).
        cap=g.groupby('node').mw.sum()
        for k in keys:
            i=gid[k]; need=min_import*(float(nodes.loc[nodes.node==i,'peak_MW'].iloc[0])-float(cap.get(i,0.)))
            ties=[e for e in agg if i in e]; have=sum(agg[e][0] for e in ties)
            if need>0 and ties and have<need:
                f=need/have; raised+=1
                for e in ties: agg[e][0]*=f; agg[e][2]*=f
    branches=pd.DataFrame([dict(name=f'{keys[a-1]}-{keys[c-1]}', **{'from':a,'to':c}, MVA=round(v[0],1), x_pu=max(round(1/v[1],6),1e-3),
                                loss_pct=round(v[2]/v[0],3) if v[0] else 1.0) for (a,c),v in agg.items()])
    cfg=json.loads((src/'case.json').read_text())
    if title: cfg['title']=title
    cfg['ref_node']=int(to.get(cfg.get('ref_node'), 1))
    (dest/'case.json').write_text(json.dumps(cfg,indent=1)+'\n')
    nodes.to_csv(dest/'nodes.csv',index=False); g.to_csv(dest/'generators.csv',index=False); branches.to_csv(dest/'branches.csv',index=False)
    for f in ('profiles.csv',):
        (dest/f).write_bytes((src/f).read_bytes())
    for f in ('storage.csv','interchange.csv'):
        if (src/f).exists():
            t=pd.read_csv(src/f)
            if len(t): t['node']=t.node.map(to)
            t.to_csv(dest/f,index=False)
    notes=(src/'conversion_notes.md').read_text() if (src/'conversion_notes.md').exists() else ''
    notes+=f'\n- buses merged by `{column}`: {len(n)} buses became {len(nodes)}; {len(b)} lines became {len(branches)} (parallel lines combined)\n'
    if note: notes+=f'- {note}\n'
    if raised: notes+=f'- {raised} groups had their ties scaled up to import {min_import:g} x (peak load - local capacity), because the public line data under-represent their supply\n'
    (dest/'conversion_notes.md').write_text(notes)
    return dict(nodes=len(nodes), branches=len(branches))
