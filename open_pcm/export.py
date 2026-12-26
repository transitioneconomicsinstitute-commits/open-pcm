"""Take a saved run into Excel: one workbook with a Summary sheet and one sheet per results CSV."""
import json, os
import pandas as pd

MAX_ROWS = 1_048_576  # Excel's row limit, including the header row

def export_results(results_dir, out=None):
    """Write results_dir's summary and CSV tables to one .xlsx and return its path."""
    try:
        import openpyxl  # noqa: F401
    except ImportError:
        raise RuntimeError('Excel export needs openpyxl. Install it with: pip install "open-pcm[excel]"') from None
    d = str(results_dir)
    if not os.path.isdir(d): raise FileNotFoundError(f'no results folder at {d}')
    csvs = sorted(n for n in os.listdir(d) if n.endswith('.csv'))
    sums = sorted(n for n in os.listdir(d) if n.startswith('summary_') and n.endswith('.json'))
    if not csvs and not sums: raise FileNotFoundError(f'no results (CSV or summary files) in {d}')
    out = str(out) if out else os.path.join(d, 'results.xlsx')
    rows, notes = [], []
    if sums:
        with open(os.path.join(d, sums[-1]), encoding='utf-8') as f: s = json.load(f)
        for k, v in s.items():
            rows.append((k, json.dumps(v) if isinstance(v, (dict, list)) else v))
    summary = pd.DataFrame(rows, columns=['figure', 'value'])
    used = set()
    with pd.ExcelWriter(out, engine='openpyxl') as w:
        summary.to_excel(w, sheet_name='Summary', index=False)
        for n in csvs:
            base = n[:-4][:31]; name, i = base, 1
            while name.lower() in used | {'summary'}:
                i += 1; name = base[:31 - len(str(i)) - 1] + '_' + str(i)
            used.add(name.lower())
            df = pd.read_csv(os.path.join(d, n))
            if len(df) > MAX_ROWS - 1:
                notes.append(f'{n}: {len(df)} rows; the sheet {name} holds the first {MAX_ROWS - 1} (Excel row limit). Use the CSV for the rest.')
                df = df.iloc[:MAX_ROWS - 1]
            df.to_excel(w, sheet_name=name, index=False)
        if notes:
            pd.DataFrame({'note': notes}).to_excel(w, sheet_name='Notes', index=False)
    return out
