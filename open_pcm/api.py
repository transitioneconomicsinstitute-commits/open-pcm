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
    with open(os.path.join(out, f'summary_{year}.json')) as f: data=json.load(f)
    return RunResult(data, out, os.path.join(out, f'report_{year}.html'), year)

def demo(out=None):
    """Solve the bundled synthetic 4-node example (2027, first 48 hours), as `open-pcm demo` does."""
    case=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'examples', 'synthetic_4node')
    return run_case(case, 2027, out, hours=(0, 47))
