"""Compare chronological window designs on the same retained period.

Run from a checkout: python scripts/benchmark_chronology.py CASE --battery-mw 10
The optional battery is a synthetic benchmark asset, not a claim about the case fleet.
Results measure runtime and scheduling sensitivity, not forecast accuracy.
"""
import argparse,json,sys,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import pandas as pd
import open_pcm as P


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('case');ap.add_argument('--hours',type=int,default=24)
    ap.add_argument('--battery-mw',type=float,default=0)
    ap.add_argument('--time-limit',type=float,default=60)
    ap.add_argument('--accept-gap',type=float,default=.02)
    args=ap.parse_args()
    rows=[]
    for name,lookahead,detail in [('daily','24',48),('weekly_full','168',None),('weekly_fast','168',48)]:
        case=P.Case(args.case);case.cfg['unit_commitment']=True
        if args.battery_mw:
            bus=int(case.nodes.loc[case.nodes.peak_MW.idxmax(),'node'])
            battery=dict(name='Benchmark battery (synthetic)',node=bus,mw=args.battery_mw,
                         mwh=4*args.battery_mw,efficiency=.9,initial_mwh=0,vom=.1)
            case.storage=pd.concat([case.storage,pd.DataFrame([battery])],ignore_index=True)
        row=dict(design=name,lookahead_hours=int(lookahead),detail_hours=detail)
        start=time.perf_counter()
        try:
            result=P.dispatch(case,case.cfg['base_year'],range(args.hours),blocks=24,
                              lookahead=int(lookahead),detail_hours=detail,terminal_policy='initial',
                              time_limit=args.time_limit,accept_gap=args.accept_gap,log=lambda *a:None)
            summary=P.summary(case,result,case.cfg['base_year'])
            row.update(status=result['meta']['status'],flagged=result['meta']['flagged'],
                       production_cost_usd=summary['production_cost_usd'],unserved_MWh=summary['unserved_MWh'],
                       starts=summary.get('commitment',{}).get('starts',0),
                       storage=summary.get('storage'),final_state=result['meta']['final_state'])
        except RuntimeError as e:
            row.update(status='failed',error=str(e))
        row['seconds']=round(time.perf_counter()-start,3);rows.append(row)
        print(json.dumps(row),flush=True)
    return 1 if any(r['status']=='failed' for r in rows) else 0

if __name__=='__main__': sys.exit(main())
