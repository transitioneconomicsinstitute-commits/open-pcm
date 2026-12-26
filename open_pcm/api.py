"""Python API: the same code path as the command line, returning a small result object."""
import contextlib, io, json, os, tempfile
from .case import Case

class RunResult:
    """Outcome of a run. Fields: mean_price (USD/MWh), unserved_mwh, load_mwh, out (folder), report (HTML path), summary_data (dict)."""
    def __init__(s, data, out, report, year):
        s.summary_data=data; s.out=out; s.report=report; s.year=year
        s.mean_price=data['price_mean_usd_mwh']; s.unserved_mwh=data['unserved_MWh']; s.load_mwh=data['load_MWh']
    def summary(s):
        return (f"load {s.load_mwh:,.0f} MWh, unserved {s.unserved_mwh:,.0f} MWh, mean price {s.mean_price:,.2f} $/MWh. "
                f"Report: {s.report}")
    def __repr__(s): return f'RunResult({s.summary()})'

def run_case(path, year=None, out=None, hours=None):
    """Solve the case folder `path` (default year: the case base_year; default hours: the CLI default). Writes the
    CLI outputs and report into `out` (default: a new temporary folder) and returns a RunResult."""
    from .__main__ import run
    path=os.fspath(path)
    if not os.path.isdir(path): raise FileNotFoundError(f'case folder not found: {path}')
    if year is None: year=Case(path).cfg['base_year']
    out=os.fspath(out) if out is not None else tempfile.mkdtemp(prefix='open_pcm_')
    argv=[path, out, '--year', str(year)]
    if hours is not None: argv+=['--hours', str(hours[0]), str(hours[1])]
    with contextlib.redirect_stdout(io.StringIO()): run(argv)
    with open(os.path.join(out, f'summary_{year}.json'), encoding='utf-8') as f: data=json.load(f)
    return RunResult(data, out, os.path.join(out, f'report_{year}.html'), year)

def demo(out=None):
    """Solve the bundled synthetic 4-node example (2027, first 48 hours), as `open-pcm demo` does."""
    case=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'examples', 'synthetic_4node')
    return run_case(case, 2027, out, hours=(0, 47))

SWEEP_PARAMS={'fuel_price_scale':('generators.csv','fuel_usd_mmbtu','thermal plants with a fuel price: fuel price'),
              'load_scale':('nodes.csv','peak_MW','every node: peak_MW (the load profile is a fraction of it)'),
              'renewable_scale':('generators.csv','mw','plants with a profile: mw')}

def sweep(case, param, values, year=None, hours=(0, 167), out=None):
    """Run `case` once per value with one input scaled: fuel_price_scale (fuel_usd_mmbtu of thermal plants), load_scale
    (peak_MW of every node), renewable_scale (mw of plants with a profile). Each run uses a temporary copy; the case
    folder is never changed. Returns a list of dicts: value, load_mwh, unserved_mwh, mean_price, production_cost_usd.
    Run folders go under `out` (default: a new temporary folder). Also writes `sweep.csv` in `out` (value plus the metrics)."""
    import shutil, pandas as pd
    if param not in SWEEP_PARAMS: raise ValueError(f'param must be one of {", ".join(SWEEP_PARAMS)}, not {param!r}')
    fname, col, _ = SWEEP_PARAMS[param]
    case=os.fspath(case)
    if not os.path.isdir(case): raise FileNotFoundError(f'case folder not found: {case}')
    out=os.fspath(out) if out is not None else tempfile.mkdtemp(prefix='open_pcm_sweep_')
    rows=[]
    for i, v in enumerate(values):
        v=float(v)
        with tempfile.TemporaryDirectory(prefix='open_pcm_case_') as tmp:
            work=os.path.join(tmp, 'case'); shutil.copytree(case, work)
            p=os.path.join(work, fname); df=pd.read_csv(p)
            if param=='fuel_price_scale': m=(df['type']=='thermal')
            elif param=='renewable_scale': m=df['profile'].notna() & (df['profile'].astype(str).str.strip()!='')
            else: m=pd.Series(True, index=df.index)
            df[col]=df[col].astype(float); df.loc[m, col]=df.loc[m, col]*v
            df.to_csv(p, index=False)
            r=run_case(work, year, os.path.join(out, f'{param}_{i}_{v:g}'), hours=hours)
        rows.append(dict(value=v, load_mwh=r.load_mwh, unserved_mwh=r.unserved_mwh, mean_price=r.mean_price,
                         production_cost_usd=r.summary_data.get('production_cost_usd')))
    os.makedirs(out, exist_ok=True)
    pd.DataFrame(rows, columns=['value','load_mwh','unserved_mwh','mean_price','production_cost_usd']).to_csv(os.path.join(out,'sweep.csv'), index=False)
    return rows

def format_sweep(rows, param='value'):
    """Plain-text table of sweep rows."""
    h=f'{param:>16} {"Load MWh":>12} {"Unserved MWh":>13} {"Mean $/MWh":>11} {"Prod cost $":>14}'
    lines=[h]+[f'{r["value"]:>16g} {r["load_mwh"]:>12,.0f} {r["unserved_mwh"]:>13,.1f} {r["mean_price"]:>11,.2f} '
               f'{(r["production_cost_usd"] or 0):>14,.0f}' for r in rows]
    return '\n'.join(lines)
