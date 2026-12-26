"""Run summary: headline numbers as a dict, and a self-contained HTML report."""
import html, json
import numpy as np, pandas as pd
from .case import num

def marginal_cost(rec):
    """$/MWh energy cost of a plant: heat rate x fuel + VOM for thermal, VOM otherwise."""
    if rec.get('type')=='thermal':
        return num(rec.get('heat_rate'),0)*num(rec.get('fuel_usd_mmbtu'),0)+num(rec.get('vom'),0)
    return num(rec.get('vom'),0)

def summary(case, result, year):
    """Headline numbers for one run. Every figure is over the solved hours only."""
    price=result['price']; gen=result['gen']; use=result['use']
    cols=[c for c in price.columns if c!='hour']
    cost={r['name']:marginal_cost(r) for r in case.generators.to_dict('records')}
    load=float(use.load_MWh.sum()); unserved=float(use.unserved_MWh.sum())
    by_type=gen.groupby('type').MWh.sum().round(3).to_dict() if len(gen) else {}
    fuel=float(sum(cost.get(n,0)*m for n,m in zip(gen.name,gen.MWh)))
    out=dict(year=int(year), mode=result.get('mode'), hours=int(len(price)),
             load_MWh=round(load,3), unserved_MWh=round(unserved,3),
             unserved_share=round(unserved/load,6) if load else 0.0,
             generation_MWh=round(float(gen.MWh.sum()),3), generation_by_type_MWh=by_type,
             production_cost_usd=round(fuel,2),
             price_mean_usd_mwh=round(float(price[cols].to_numpy().mean()),3) if cols else None,
             price_min_usd_mwh=round(float(price[cols].to_numpy().min()),3) if cols else None,
             price_max_usd_mwh=round(float(price[cols].to_numpy().max()),3) if cols else None,
             price_by_location=[dict(location=str(c), mean=round(float(price[c].mean()),3),
                                     min=round(float(price[c].min()),3), max=round(float(price[c].max()),3))
                                for c in cols])
    if 'shed_MWh' in use.columns:
        shed=float(use.shed_MWh.sum())
        out['shed_MWh']=round(shed,3)
        out['shed_share']=round(shed/load,6) if load else 0.0
        gh=result.get('gen_hourly')
        if gh is not None and 'shed' in gh.columns:
            out['hours_with_shedding']=int((gh['shed'].to_numpy(float)>1e-6).sum())
    if 'curtailment_by_plant' in result:
        cp=result['curtailment_by_plant']; avail=float(cp.available_MWh.sum()); cut=float(cp.curtailed_MWh.sum())
        out['curtailment']=dict(available_MWh=round(avail,3),curtailed_MWh=round(cut,3),share=round(cut/avail,6) if avail else 0.0,
                                by_type={k:round(float(v),3) for k,v in cp.groupby('type').curtailed_MWh.sum().items()})
    if 'hydro_budget' in result: out['hydro_unused_budget_MWh']=round(float(result['hydro_budget'].unused_budget_MWh.sum()),3)
    if 'must_take_surplus_MWh' in use.columns: out['must_take_surplus_MWh']=round(float(use.must_take_surplus_MWh.sum()),3)
    from .model import relaxed_minimums
    relaxed,relaxed_mw=relaxed_minimums(case)
    if relaxed: out['relaxed_minimums']=dict(plants=relaxed,min_MW=round(relaxed_mw,3))
    if 'losses_in_demand_MWh' in use.columns: out['losses_in_demand_MWh']=round(float(use.losses_in_demand_MWh.sum()),3)
    voll=float(case.cfg['voll_usd_mwh'])
    out['hours_at_voll']=int((price[cols]>=voll-1e-6).any(axis=1).sum()) if cols else 0
    fl=result.get('flows')
    if fl is not None and 'two_way_loss_MWh' in fl.columns:
        from .model import two_way_note
        out['line_losses_MWh']=round(float(fl.loss_MWh.sum()),3)
        out['two_way_flow']=dict(MWh=round(float(fl.two_way_MWh.sum()),3),loss_MWh=round(float(fl.two_way_loss_MWh.sum()),3),
                                 warning=two_way_note(result))
    if fl is not None and len(fl):
        h=max(out['hours'],1)
        out['line_loading']=[dict(name=str(r['name']), MVA=float(r['MVA']),
            mean_loading=round((float(r['fwd_MWh'])+float(r['rev_MWh']))/h/float(r['MVA']),4) if float(r['MVA'])>0 else None)
            for r in fl.to_dict('records')]
    if 'reserve' in result:
        rv=result['reserve']
        out['reserve']=dict(requirement_MWh=round(float(rv.requirement_MW.sum()),3),
                            shortfall_MWh=round(float(rv.shortfall_MW.sum()),3),
                            price_mean_usd_mw=round(float(rv.price_usd_mw.mean()),3))
    if 'interchange' in result:
        ic=result['interchange']
        out['interchange']=dict(import_MWh=round(float(ic.import_MWh.sum()),3), export_MWh=round(float(ic.export_MWh.sum()),3),
                                net_cost_usd=round(float(ic.net_cost_usd.sum()),2))
        out['production_cost_usd']=round(fuel+float(ic.net_cost_usd.sum()),2)
    if 'storage' in result and len(result['storage']):
        st=result['storage']
        cost={str(g['name']):num(g.get('vom'),0.)+num(g.get('cycle_cost_usd_mwh'),0.)/2 for g in case.storage.to_dict('records')}
        operating=sum(cost.get(str(g['name']),0.)*(g['charge_mw']+g['discharge_mw']) for g in st.to_dict('records'))
        out['storage']=dict(charge_MWh=round(float(st.charge_mw.sum()),3), discharge_MWh=round(float(st.discharge_mw.sum()),3),operating_cost_usd=round(float(operating),2))
        out['production_cost_usd']=round(out['production_cost_usd']+operating,2)
    if 'start_cost_usd' in gen.columns:
        sc=float(gen.start_cost_usd.sum())
        out['commitment']=dict(starts=int(round(float(gen.starts.sum()))),start_cost_usd=round(sc,2))
        out['production_cost_usd']=round(out['production_cost_usd']+sc,2)
    if 'wheeling' in result and len(result['wheeling']):
        wh=result['wheeling']
        out['production_cost_usd']=round(out['production_cost_usd']+float(wh.usd.sum()),2)
        out['wheeling']=dict(MWh=round(float(wh.MWh.sum()),3),usd=round(float(wh.usd.sum()),2),
                             by_border=[dict(border=str(r['border']),MWh=round(float(r['MWh']),1),usd=round(float(r['usd']),2)) for r in wh.to_dict('records')])
    from .regions import rollup
    rg=rollup(case,result)
    if rg is not None and len(rg): out['regions']=rg.astype(object).where(pd.notna(rg),None).to_dict('records')
    if 'pool_positions' in result:
        pp=result['pool_positions']
        sums=pp.groupby('pool')[['load_MW','gen_MW','charge_MW','discharge_MW','unserved_MW','net_export_MW','internal_losses_MW']].sum()
        out['pools']=[dict(pool=str(n),**{k.replace('_MW','_MWh'):round(float(v),3) for k,v in row.items()}) for n,row in sums.iterrows()]
    meta=result.get('meta') or {}
    out['status']=meta.get('status','Optimal'); out['flagged']=bool(meta.get('flagged',False))
    return out

def _table(rows, cols):
    head=''.join(f'<th>{html.escape(c)}</th>' for c in cols)
    body=''.join('<tr>'+''.join(f'<td>{html.escape(_fmt(r.get(c)))}</td>' for c in cols)+'</tr>' for r in rows)
    return f'<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'

def _fmt(v):
    if v is None: return '–'
    if isinstance(v,float): return f'{v:,.2f}'
    if isinstance(v,(int,np.integer)): return f'{v:,}'
    return str(v)

def _chart(result):
    """Inline SVG of the mean hourly price."""
    price=result['price']; cols=[c for c in price.columns if c!='hour']
    if not cols or not len(price): return ''
    y=price[cols].mean(axis=1).to_numpy(float); n=len(y); W,Hh=720,220
    lo,hi=min(0.,float(y.min())),float(y.max()) or 1.
    if hi==lo: hi=lo+1
    pts=' '.join(f'{(i/(max(n-1,1)))*W:.1f},{Hh-(v-lo)/(hi-lo)*Hh:.1f}' for i,v in enumerate(y))
    return (f'<svg viewBox="-50 -10 {W+60} {Hh+40}" role="img" aria-label="Mean hourly price">'
            f'<line x1="0" y1="{Hh}" x2="{W}" y2="{Hh}" class="ax"/><line x1="0" y1="0" x2="0" y2="{Hh}" class="ax"/>'
            f'<text x="-6" y="6" text-anchor="end">{hi:,.0f}</text><text x="-6" y="{Hh}" text-anchor="end">{lo:,.0f}</text>'
            f'<text x="{W/2}" y="{Hh+28}" text-anchor="middle">hour ({int(price.hour.iloc[0])}–{int(price.hour.iloc[-1])}), mean price $/MWh</text>'
            f'<polyline points="{pts}" class="ln"/></svg>')

def map_data(case, result):
    """Averages only, for the network map: buses (lat, lon, mean price, unserved MWh) and lines (mean loading).
    Returns None when the run is not nodal or the bus table has no usable lat/lon columns."""
    nodes=case.nodes
    if result.get('mode')!='nodal' or not {'lat','lon'}<=set(nodes.columns): return None
    price=result['price']; use=result['use']
    unserved=use.set_index('node')['unserved_MWh'] if 'node' in use.columns else pd.Series(dtype=float)
    pcol={str(c):c for c in price.columns if c!='hour'}
    buses=[]
    for r in nodes.to_dict('records'):
        try: lat,lon,n=float(r['lat']),float(r['lon']),int(r['node'])
        except (TypeError,ValueError): continue
        if not (np.isfinite(lat) and np.isfinite(lon)): continue
        p=float(price[pcol[str(n)]].mean()) if str(n) in pcol else None
        buses.append(dict(node=n,name=str(r.get('name',n)),lat=lat,lon=lon,
                          price=None if p is None else round(p,2),unserved=round(float(unserved.get(n,0.0)),1)))
    if not buses: return None
    xy={b['node']:(b['lat'],b['lon']) for b in buses}
    h=max(len(price),1); lines=[]
    fl=result.get('flows')
    for r in (fl.to_dict('records') if fl is not None else []):
        try: a,b=xy.get(int(r['frm'])),xy.get(int(r['to'])); mva=float(r['MVA'])
        except (TypeError,ValueError): continue
        if a and b:
            load=(float(r['fwd_MWh'])+float(r['rev_MWh']))/h/mva if mva>0 else 0.
            lines.append(dict(name=str(r['name']),frm=int(r['frm']),to=int(r['to']),MVA=mva,loading=round(load,3),
                              congested_h=int(r.get('congested_h',0) or 0),path=[a,b]))
    return dict(nodes=buses,lines=lines)

def _map_svg(m):
    """Self-contained SVG network map. Click a bus to read its price and unserved energy."""
    if not m: return '<p>No map: the bus table has no lat and lon columns, or the run is not nodal.</p>'
    la=[b['lat'] for b in m['nodes']]; lo=[b['lon'] for b in m['nodes']]
    k=float(np.cos(np.radians((min(la)+max(la))/2))); w=((max(lo)-min(lo))*k) or 1.; hh=(max(la)-min(la)) or 1.
    W=760; H=max(260,min(620,W*hh/w)); sc=min((W-40)/w,(H-40)/hh)
    X=lambda v:20+(v-min(lo))*k*sc; Y=lambda v:H-20-(v-min(la))*sc
    pr=sorted(b['price'] for b in m['nodes'] if b['price'] is not None)
    plo=pr[int(len(pr)*.05)] if pr else 0.; phi=pr[min(int(len(pr)*.95),len(pr)-1)] if pr else 1.
    def col(v):
        if v is None: return '#9aa3b5'
        t=max(0.,min(1.,(v-plo)/((phi-plo) or 1.))); return f'hsl({220-200*t:.0f},70%,48%)'
    g=''
    for l in m['lines']:
        (a0,a1),(b0,b1)=l['path']; t=min(l['loading'],1.)
        g+=(f'<line x1="{X(a1):.1f}" y1="{Y(a0):.1f}" x2="{X(b1):.1f}" y2="{Y(b0):.1f}" stroke="{"#d9534f" if l["congested_h"]>0 else "#9aa3b5"}" '
            f'stroke-opacity="{.25+.6*t:.2f}" stroke-width="{.8+3*t:.1f}"><title>{html.escape(l["name"])}: {l["loading"]*100:.0f}% of limit on average</title></line>')
    for b in m['nodes']:
        info=f'{b["name"]} (bus {b["node"]}): '+('no price' if b['price'] is None else f'{b["price"]:,.1f} $/MWh mean')+f', unserved {b["unserved"]:,.1f} MWh'
        g+=(f'<circle class="bus" cx="{X(b["lon"]):.1f}" cy="{Y(b["lat"]):.1f}" r="{7 if b["unserved"]>0 else 5}" fill="{col(b["price"])}" '
            f'data-info="{html.escape(info)}"><title>{html.escape(info)}</title></circle>')
    legend=(f'<p class="note"><span style="color:{col(plo)}">&#9632;</span> {plo:,.0f} $/MWh to <span style="color:{col(phi)}">&#9632;</span> {phi:,.0f} $/MWh (bus mean price). '
            'Line width and opacity show mean loading as a share of the limit; red lines reached their limit in some hours. Click a bus for details.</p>')
    js=("<script>document.querySelectorAll('.bus').forEach(function(c){c.addEventListener('click',function(){"
        "document.getElementById('busInfo').textContent=c.getAttribute('data-info');});});</script>")
    return (f'<svg viewBox="0 0 {W:.0f} {H:.0f}" role="img" aria-label="Network map">{g}</svg>{legend}'
            f'<p id="busInfo" aria-live="polite">Click a bus.</p>{js}')

def html_report(case_name, s, result, case=None):
    head=[('Mode',s['mode']),('Hours',s['hours']),('Status',s['status']+(' (flagged)' if s['flagged'] else '')),
          ('Load MWh',s['load_MWh']),('Unserved MWh',s['unserved_MWh']),('Generation MWh',s['generation_MWh']),
          ('Production cost $',s['production_cost_usd']),('Mean price $/MWh',s['price_mean_usd_mwh']),
          ('Hours at VOLL',s['hours_at_voll'])]
    if 'shed_MWh' in s: head.append(('Shed MWh',s['shed_MWh']))
    if 'hours_with_shedding' in s: head.append(('Hours with shedding',s['hours_with_shedding']))
    if 'curtailment' in s: head.append(('Wind and solar curtailed MWh',s['curtailment']['curtailed_MWh']))
    for k,label in (('hydro_unused_budget_MWh','Hydro budget unused MWh'),('must_take_surplus_MWh','Must-take surplus MWh'),
                    ('line_losses_MWh','Line losses MWh'),('losses_in_demand_MWh','Losses carried in demand MWh')):
        if k in s: head.append((label,s[k]))
    if 'relaxed_minimums' in s: head.append(('Plants with minimum output relaxed (commitment off)',s['relaxed_minimums']['plants']))
    tw=s.get('two_way_flow') or {}
    if tw.get('warning'): head.append(('Lost to two-way flow MWh',tw['loss_MWh']))
    for k in ('reserve','interchange','storage','commitment','wheeling'):
        for kk,v in (s.get(k) or {}).items():
            if not isinstance(v,list): head.append((f'{k} {kk}',v))
    kv=''.join(f'<tr><th>{html.escape(k)}</th><td>{html.escape(_fmt(v))}</td></tr>' for k,v in head)
    gen=result['gen'].copy()
    gen_rows=gen.to_dict('records')
    gcols=[c for c in ('name','node','zone','type','MWh','reserve_MWh','starts','hours_on') if c in gen.columns]
    warn=f'<p><strong>Warning:</strong> {html.escape(tw["warning"])}</p>' if tw.get('warning') else ''
    parts=[f'<h2>Summary</h2>{warn}<table class="kv">{kv}</table>',
           f'<h2>Prices</h2>{_chart(result)}'+_table(s['price_by_location'],['location','mean','min','max']),
           '<h2>Generation</h2>'+_table(gen_rows,gcols)]
    if 'curtailment_by_plant' in result: parts.append('<h2>Wind and solar curtailment</h2>'+_table(result['curtailment_by_plant'].to_dict('records'),
        ['name','node','type','available_MWh','generated_MWh','curtailed_MWh']))
    if 'hydro_budget' in result: parts.append('<h2>Hydro water budget</h2>'+_table(result['hydro_budget'].to_dict('records'),
        ['name','node','budget_MWh','generated_MWh','unused_budget_MWh']))
    if s.get('regions'): parts.append('<h2>Regions</h2>'+_table(s['regions'],['region','parent','level','load_MWh','unserved_MWh','generation_MWh','net_position_MWh','price_mean_usd_mwh']))
    if s.get('wheeling'): parts.append('<h2>Wheeling</h2>'+_table(s['wheeling']['by_border'],['border','MWh','usd']))
    m=map_data(case,result) if case is not None else None
    if case is not None: parts.insert(2,'<h2>Network map</h2>'+_map_svg(m))
    if s.get('line_loading'): parts.append('<h2>Lines</h2>'+_table(s['line_loading'],['name','MVA','mean_loading']))
    if 'interchange' in result: parts.append('<h2>Interchange</h2>'+_table(result['interchange'].to_dict('records'),
        [c for c in ('name','node','zone','import_MWh','export_MWh','net_cost_usd') if c in result['interchange'].columns]))
    css=('body{font:15px/1.45 system-ui,sans-serif;max-width:900px;margin:24px auto;padding:0 16px;color:#1d2433;background:#fff}'
         'table{border-collapse:collapse;margin:8px 0 20px;width:100%}th,td{border-bottom:1px solid #dde2ea;padding:4px 8px;text-align:left}'
         'td{font-variant-numeric:tabular-nums}.kv th{width:40%;font-weight:500}svg{width:100%;height:auto}'
         'svg text{font-size:12px;fill:#56607a}.bus{cursor:pointer;stroke:#fff;stroke-width:1}.note{color:#56607a;font-size:13px}.ax{stroke:#9aa3b5}.ln{fill:none;stroke:#2c5cc5;stroke-width:1.5}'
         '@media (prefers-color-scheme:dark){body{background:#151922;color:#e4e8f0}th,td{border-color:#323a4a}.ln{stroke:#7ea6ff}svg text{fill:#98a2b6}.note{color:#98a2b6}}')
    title=f'OPEN-PCM run: {case_name} {s["year"]}'
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{html.escape(title)}</title><style>{css}</style></head><body><h1>{html.escape(title)}</h1>'
            + ''.join(parts) + '</body></html>')

def write(case, result, year, out_dir, case_name='case'):
    """Write summary.json and report.html into out_dir. Returns the summary dict."""
    import os
    s=summary(case, result, year)
    with open(os.path.join(out_dir,f'summary_{year}.json'),'w', encoding='utf-8') as f: json.dump(s,f,indent=1); f.write('\n')
    with open(os.path.join(out_dir,f'report_{year}.html'),'w',encoding='utf-8') as f: f.write(html_report(case_name,s,result,case))
    return s
