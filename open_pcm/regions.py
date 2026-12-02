"""Region hierarchy and wheeling charges.

Each bus belongs to a base region: its `region` column on nodes.csv, else its `zone`, else its `country`.
regions.csv (optional) gives every region a parent, so regions nest to any depth
(for example zone -> country -> power pool). It can also limit a region's net export and import in MW.

wheeling.csv (optional) charges $/MWh for power crossing between two regions: columns a, b, usd_mwh,
applying in both directions. A line is charged at the lowest level of the hierarchy where its two ends
are in different regions and that pair has a charge.
"""
import numpy as np, pandas as pd
from .case import num

REGION_COLUMNS=['region','parent','max_export_mw','max_import_mw']
WHEELING_COLUMNS=['a','b','usd_mwh']

def _s(v):
    if v is None or (isinstance(v,float) and v!=v): return None
    v=str(v).strip()
    return v or None

def base_column(nodes):
    for c in ('region','zone','country'):
        if c in nodes.columns: return c
    return None

def base_regions(case):
    """Base region name of each bus, in nodes.csv order (None where a bus has none)."""
    col=base_column(case.nodes)
    if col is None: return [None]*len(case.nodes)
    return [_s(v) for v in case.nodes[col]]

def parent_map(case):
    rg=getattr(case,'regions',None)
    if rg is None or not len(rg) or 'region' not in rg.columns: return {}
    out={}
    for r in rg.to_dict('records'):
        k=_s(r.get('region'))
        if k: out[k]=_s(r.get('parent'))
    return out

def chain(region, parents):
    """[region, parent, grandparent, ...]. Stops on a loop."""
    out=[]
    while region and region not in out:
        out.append(region); region=parents.get(region)
    return out

def active(case):
    rg=getattr(case,'regions',None); wh=getattr(case,'wheeling',None)
    return (rg is not None and len(rg)>0) or (wh is not None and len(wh)>0)

def wheeling_table(case):
    wh=getattr(case,'wheeling',None)
    if wh is None or not len(wh): return {}
    out={}
    for r in wh.to_dict('records'):
        a,b=_s(r.get('a')),_s(r.get('b'))
        if a and b and a!=b:
            out[frozenset((a,b))]=num(r.get('usd_mwh'),0.)
    return out

def line_charge(ra, rb, parents, table):
    """($/MWh, 'A-B') for a line between base regions ra and rb, or (0, None)."""
    if not table or ra==rb: return 0.,None
    ca,cb=chain(ra,parents),chain(rb,parents)
    for k in range(max(len(ca),len(cb))):
        x=ca[k] if k<len(ca) else None; y=cb[k] if k<len(cb) else None
        if x and y and x!=y and frozenset((x,y)) in table:
            return table[frozenset((x,y))],'-'.join(sorted((x,y)))
    return 0.,None

def ancestors_by_bus(case):
    """Per bus, the set of regions it belongs to at any level."""
    parents=parent_map(case)
    return [set(chain(r,parents)) for r in base_regions(case)]

def limits(case):
    """region -> (max_export_mw, max_import_mw); inf where unset."""
    rg=getattr(case,'regions',None)
    if rg is None or not len(rg): return {}
    out={}
    for r in rg.to_dict('records'):
        k=_s(r.get('region'))
        ex=num(r.get('max_export_mw'),np.inf); im=num(r.get('max_import_mw'),np.inf)
        if k and (np.isfinite(ex) or np.isfinite(im)): out[k]=(ex,im)
    return out

def rollup(case, result):
    """Totals by region at every level: load, unserved, generation, net position and load-weighted price."""
    if base_column(case.nodes) is None: return None
    parents=parent_map(case)
    use=result['use']; gen=result['gen']; price=result['price']
    if 'zone' in use.columns:
        # Zonal results: each zone takes the base region of its first bus.
        zb={}
        for z,r in zip(case.nodes['zone'].astype(str) if 'zone' in case.nodes.columns else [],base_regions(case)):
            zb.setdefault(z,r)
        key_use=[zb.get(str(z),str(z)) for z in use['zone']]
        key_gen=[zb.get(str(z),str(z)) for z in gen['zone']] if 'zone' in gen.columns else [None]*len(gen)
        pcols={str(z):zb.get(str(z),str(z)) for z in use.zone}
        loads=dict(zip(use.zone.astype(str),use.load_MWh))
    else:
        b={int(n):r for n,r in zip(case.nodes.node,base_regions(case))}
        key_use=[b.get(int(n)) for n in use.node]; key_gen=[b.get(int(n)) for n in gen.node]
        pcols={n:b.get(int(n)) for n in use.node}
        loads=dict(zip(use.node,use.load_MWh))
    agg={}
    def add(reg,k,v):
        for r in chain(reg,parents):
            d=agg.setdefault(r,dict(load_MWh=0.,unserved_MWh=0.,generation_MWh=0.,_pw=0.,_w=0.))
            d[k]+=v
    for r,l,u in zip(key_use,use.load_MWh,use.unserved_MWh):
        add(r,'load_MWh',float(l)); add(r,'unserved_MWh',float(u))
    for r,m in zip(key_gen,gen.MWh): add(r,'generation_MWh',float(m))
    cols=[c for c in price.columns if c!='hour']
    for c in cols:
        node=c if c in pcols else (int(c) if str(c).lstrip('-').isdigit() and int(c) in pcols else None)
        if node is None: continue
        w=float(loads.get(node,0.))
        if w>0: add(pcols[node],'_pw',float(price[c].mean())*w); add(pcols[node],'_w',w)
    depth={r:len(chain(r,parents))-1 for r in agg}
    top=max(depth.values()) if depth else 0
    rows=[]
    for r,d in agg.items():
        rows.append(dict(region=r,parent=parents.get(r),level=top-depth[r],load_MWh=round(d['load_MWh'],3),
            unserved_MWh=round(d['unserved_MWh'],3),generation_MWh=round(d['generation_MWh'],3),
            net_position_MWh=round(d['generation_MWh']-d['load_MWh']+d['unserved_MWh'],3),
            price_mean_usd_mwh=round(d['_pw']/d['_w'],3) if d['_w']>0 else None))
    # Tree order: each parent, then its children.
    rows.sort(key=lambda d: tuple(reversed(chain(d['region'],parents))))
    return pd.DataFrame(rows)

def check(case):
    """Problems with regions.csv and wheeling.csv."""
    out=[]; parents=parent_map(case)
    known=set(r for r in base_regions(case) if r)|set(parents)|set(v for v in parents.values() if v)
    for r in parents:
        c=chain(r,parents); last=c[-1]
        if parents.get(last) in c: out.append(f'regions.csv: {r} is its own ancestor (loop through {last})')
    rg=getattr(case,'regions',None)
    if rg is not None and len(rg):
        if 'region' not in rg.columns: out.append('regions.csv: needs a region column')
        for i,r in enumerate(rg.to_dict('records')):
            for k in ('max_export_mw','max_import_mw'):
                v=r.get(k)
                if v is not None and v==v and str(v).strip()!='' and num(v,-1)<0: out.append(f'regions.csv row {i+2}: {k} must be a number >= 0')
    wh=getattr(case,'wheeling',None)
    if wh is not None and len(wh):
        for c in WHEELING_COLUMNS:
            if c not in wh.columns: out.append(f'wheeling.csv: missing column {c}')
        if not out:
            for i,r in enumerate(wh.to_dict('records')):
                for k in ('a','b'):
                    if _s(r.get(k)) not in known: out.append(f'wheeling.csv row {i+2}: {k}={r.get(k)!r} is not a region of any bus or in regions.csv')
                if num(r.get('usd_mwh'),-1)<0: out.append(f'wheeling.csv row {i+2}: usd_mwh must be a number >= 0')
    return out
