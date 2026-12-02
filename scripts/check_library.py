"""Solve one day of every packaged library model and print a sanity table.

    python scripts/check_library.py [--hours N]
"""
import argparse, sys, time
from pathlib import Path
import numpy as np
ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT))
import open_pcm as P
from open_pcm import library

a = argparse.ArgumentParser(); a.add_argument('--hours', type=int, default=24); A = a.parse_args()
print(f'{"model":38s} {"buses":>6s} {"sec":>6s} {"unserved%":>9s} {"mean $":>8s} {"max $":>8s} {"VOLL":>6s}')
for m in library.list_models():
    c = P.Case(m['path']); t = time.time()
    blocks = 24 if len(c.nodes) + len(c.branches) > 400 and A.hours > 24 else None
    r = P.dispatch(c, int(c.cfg['base_year']) + 1, range(A.hours), blocks=blocks, log=lambda _s: None)
    u = r['use']; pr = r['price'].drop(columns='hour').to_numpy(float)
    print(f'{m["name"][:38]:38s} {len(c.nodes):6d} {time.time()-t:6.1f} {100*u.unserved_MWh.sum()/max(u.load_MWh.sum(),1):9.2f} '
          f'{pr.mean():8.1f} {pr.max():8.1f} {c.cfg["voll_usd_mwh"]:6.0f}', flush=True)
