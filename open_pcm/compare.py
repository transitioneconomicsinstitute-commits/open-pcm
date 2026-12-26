"""Compare two runs side by side: load, unserved energy, mean price, production cost, curtailment, line losses."""
import json, os

# key in the summary dict, label, unit, whether a lower value is better (None: neither is better)
METRICS=(('load_MWh','Load','MWh',None),
         ('unserved_MWh','Unserved energy','MWh',True),
         ('price_mean_usd_mwh','Mean price','$/MWh',True),
         ('production_cost_usd','Production cost','$',True),
         ('curtailment_MWh','Curtailment','MWh',True),
         ('line_losses_MWh','Line losses','MWh',True))

def _data(x):
    """A summary dict from a RunResult, a summary dict, or a run output folder."""
    if hasattr(x,'summary_data'): return x.summary_data
    if isinstance(x,dict): return x
    p=os.fspath(x)
    if os.path.isdir(p):
        names=sorted(n for n in os.listdir(p) if n.startswith('summary_') and n.endswith('.json'))
        if not names: raise FileNotFoundError(f'no summary_YEAR.json in {p} (was the run made with --no-report?)')
        p=os.path.join(p,names[0])
    with open(p, encoding='utf-8') as f: return json.load(f)

def _value(d,key):
    if key=='curtailment_MWh': return (d.get('curtailment') or {}).get('curtailed_MWh')
    return d.get(key)

class Comparison:
    """rows: one dict per metric with label, unit, a, b, diff (b - a), pct and better ('a', 'b', or None)."""
    def __init__(s, rows, name_a='A', name_b='B'): s.rows=rows; s.name_a=name_a; s.name_b=name_b
    def __iter__(s): return iter(s.rows)
    def __str__(s):
        out=[f"{'Metric':<24}{s.name_a:>16}{s.name_b:>16}{'B - A':>16}{'%':>9}"]
        for r in s.rows:
            f=lambda v:'n/a' if v is None else f'{v:,.2f}'
            d='n/a' if r['diff'] is None else f"{r['diff']:+,.2f}"
            pct='' if r['pct'] is None else f"{r['pct']:+.1f}%"
            tag='' if r['better'] is None else ('  (B better)' if r['better']=='b' else '  (A better)')
            out.append(f"{r['label']+' ('+r['unit']+')':<24}{f(r['a']):>16}{f(r['b']):>16}{d:>16}{pct:>9}{tag}")
        return '\n'.join(out)
    __repr__=__str__
    def to_csv(s, path):
        """Write the table to a CSV file: one row per metric, with the run names as column headers."""
        import csv
        with open(path,'w',newline='', encoding='utf-8') as f:
            w=csv.writer(f); w.writerow(['metric','unit',s.name_a,s.name_b,'diff_b_minus_a','pct','better'])
            for r in s.rows: w.writerow([r['label'],r['unit']]+['' if r[k] is None else r[k] for k in ('a','b','diff','pct')]+[{'a':s.name_a,'b':s.name_b}.get(r['better'],'')])

def compare(result_a, result_b):
    """Compare two runs. Each is a RunResult, a summary dict, or a run output folder. Differences are B minus A."""
    da,db=_data(result_a),_data(result_b); rows=[]
    for key,label,unit,lower in METRICS:
        a,b=_value(da,key),_value(db,key)
        diff=None if a is None or b is None else b-a
        pct=None if diff is None or not a else 100*diff/abs(a)
        better=None if diff is None or lower is None or abs(diff)<1e-9 else ('b' if diff<0 else 'a')
        rows.append(dict(key=key,label=label,unit=unit,a=a,b=b,diff=diff,pct=pct,better=better))
    return Comparison(rows)
