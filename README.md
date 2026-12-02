# OPEN-PCM

OPEN-PCM is a small production cost model for power systems, written in Python. It solves hourly dispatch with DC power flow, line losses, thermal plant fuel costs, wind and solar profiles, storage, hydro energy budgets, minimum plant output, an upward reserve requirement co-optimised with energy, and import/export points, using the open-source HiGHS solver. The default is one nodal linear programme. The same case can also be cleared as a zonal market, or as a zonal market followed by a nodal solve inside each zone.

It is a standalone tool: install it, start a case with `open-pcm new`, fill in CSV files or one Excel workbook, check it, solve it, and read the HTML report, from the command line or a local web page. **[docs/USER_GUIDE.md](docs/USER_GUIDE.md)** walks through a study from start to finish.

The core solves a contiguous block of hours as one linear programme. The same hours can be solved as consecutive blocks, with storage levels carried across the joins. Unit commitment (on/off decisions) and capacity expansion are outside this core.

## Install

```
pip install "open-pcm[excel] @ git+https://github.com/transitioneconomicsinstitute-commits/open-pcm"
```

or, from a checkout, `pip install -e ".[test]"`. The `excel` extra (openpyxl) is only needed for `.xlsx` workbooks.

Requires Python 3.9 or later, numpy, pandas, scipy and highspy.

For large cases, HiGHS's parallel interior-point solver HiPO needs `pip install highspy-extras` (or `pip install open-pcm[hipo]`); pass `method='hipo'` to `LP.solve`, optionally with `tol=1e-6` and `threads=N`. Interior-point solves run without crossover. HiPO currently runs on x86-64; on some ARM servers the extras build stops with an illegal-instruction error, so use `method='ipm'` there.

## Quick start

```
open-pcm new my_case                 # a copy of the synthetic example, to replace with your data
open-pcm check my_case               # every problem, with file and row
open-pcm my_case out --year 2027     # solve; writes CSV tables, summary_2027.json and report_2027.html
open-pcm gui                         # the same in a local web page
```

The commands below run the packaged example directly.

```
python -m open_pcm open_pcm/examples/synthetic_4node out --year 2027
```

By default this solves the first 168 hours of the year as a nodal model and writes hourly prices, generation by unit, unserved energy and line flows. Pass `--hours 0 47` for a shorter block, `--blocks 48 48 72` to solve that week as three blocks, or `--mode zonal` to clear the example's two zones (NE and SW) instead.

From Python:

```python
import open_pcm as gd
case = gd.Case('open_pcm/examples/synthetic_4node')
res = gd.dispatch(case, 2027)          # dict of DataFrames: price, gen, use, flows
res = gd.dispatch(case, 2027, range(48))
res = gd.dispatch(case, 2027, range(48), mode='zonal')
res = gd.dispatch(case, 2027, blocks=(48, 48, 72))
```

## Blocks

`blocks` solves the horizon as consecutive blocks instead of one LP. An integer is a block length; the last block is shorter when the length does not divide the horizon. A sequence of lengths has to add up to the number of hours. The storage level at the end of a block is the starting level of the next, and the tables come back in the same shape as a single solve: hourly prices, with generation, unserved energy and flows totalled over the whole horizon.

Unit commitment status is not carried between blocks: each block may start a plant on or off. Leave `blocks` unset and the run is still one LP. Blocks work in every solve mode. Storage is scheduled in a nodal or a zonal solve, not in zonal-nodal.

```python
res = gd.dispatch(case, 2027, blocks=(48, 48, 72))
res = gd.dispatch(case, 2027, range(168), blocks=48)
```

```
python -m open_pcm open_pcm/examples/synthetic_4node out --year 2027 --blocks 48 48 72
```

`storage.csv` is optional. `mw` is the charge and discharge rating, `mwh` the tank, `efficiency` the share of each charged MWh that is stored (default 1), `initial_mwh` the level at the first hour (default 0), and `vom` a cost on charge and discharge.

## Time limit

`time_limit` is seconds, passed through to HiGHS. A solve that stops on the limit is a failure, as is any status other than optimal, unless `accept_gap` is set. It is then kept when HiGHS has a feasible primal solution and the relative gap, or the primal-dual objective error, is at most that tolerance. `meta['flagged']` is true on that result and `meta['status']` is `Time limit reached`. An optimal solve is not flagged. With `blocks`, `meta['flagged']` is true if any block was kept this way.

```python
res = gd.dispatch(case, 2027, time_limit=60, accept_gap=1e-4)
```

```
python -m open_pcm open_pcm/examples/synthetic_4node out --year 2027 --time-limit 60 --accept-gap 1e-4
```

## Example data

`open_pcm/examples/synthetic_4node` is a **synthetic** four-node system made by `scripts/make_synthetic_case.py` (seed 42). The numbers are invented for testing and do not describe any real power system.

## Case format

A case is a folder of CSV files:

| File | Columns |
|---|---|
| `case.json` | `base_year`, `discount_rate`, `voll_usd_mwh`, `ref_node`, `demand_growth` (annual fraction applied to `peak_MW` from `base_year`, default 0), optional `line_loss_frac`, `flow_cost_usd_mwh`, `mode` (`nodal`, `zonal`, `zonal-nodal`), `zones` (bus id to zone name), `imbalance_penalty_usd_mwh` |
| `nodes.csv` | `node`, `name`, `peak_MW`, optional `zone` |
| `profiles.csv` | 8760 rows: `load` and any wind or solar capacity-factor columns |
| `generators.csv` | `name`, `node`, `type` (`thermal`, `hydro`, `solar`, `wind`), `mw`, `heat_rate`, `fuel_usd_mmbtu`, `vom`, `profile` (solar/wind capacity factor, or hydro inflow shape), optional `min_mw`, `energy_mwh_year` (hydro), `reserve_mw` |
| `branches.csv` | `name`, `from`, `to`, `MVA`, `x_pu`, `loss_pct` |
| `storage.csv` | optional: `name`, `node`, `mw`, `mwh`, `efficiency`, `initial_mwh`, `vom` |
| `interchange.csv` | optional: `name`, `node`, `import_mw`, `export_mw`, and `price_usd_mwh` or `price_profile` (a $/MWh column in `profiles.csv`) |
| `regions.csv` | optional: `region`, `parent`, and optional `max_export_mw` and `max_import_mw` |
| `wheeling.csv` | optional: `a`, `b`, `usd_mwh`: the charge for power crossing between regions `a` and `b` |

`case.json` also takes `reserve_up_frac`, `reserve_up_mw` and `reserve_penalty_usd_mwh` (see below). A whole case can instead be one `.xlsx` workbook with a sheet per file (`case` holds key/value pairs); `open-pcm to-xlsx` and `open-pcm from-xlsx` convert, and any command that takes a case accepts the workbook path.

### Hydro

A `hydro` plant may produce up to `mw` in any hour and at most its energy budget over the solved hours: `energy_mwh_year` shared out by its `profile` column (an inflow shape, any non-negative numbers), or evenly by hours when it has no profile. Solving a week gives it that week's share. Blocks each get their own share.

### Minimum output

`min_mw` holds a thermal or hydro plant at or above that output in every hour (must-run). For hydro it is cut back if the budget cannot cover it. There is no on/off decision: a plant with `min_mw` is always on.

### Reserves

With `reserve_up_frac` (share of hourly system load) or `reserve_up_mw` (fixed MW) above zero, every hour carries a system-wide upward reserve requirement, cleared together with energy. Thermal and hydro plants can hold reserve up to `reserve_mw` (default: their capacity), solar and wind up to `reserve_mw` (default 0), and storage up to its spare power and stored energy. Energy and reserve share each plant's headroom. A shortfall costs `reserve_penalty_usd_mwh` (default half of VOLL). The run adds `reserve_YEAR.csv` (requirement, held, shortfall and price each hour) and `reserve_MWh` per plant. In zonal-nodal, the requirement is met in the zonal stage only.

### Interchange

Each row of `interchange.csv` is a point where the system can buy (import) or sell (export) energy at a bus, up to `import_mw` and `export_mw`, at a fixed price or an hourly `price_profile`. The run adds `interchange_YEAR.csv` with import and export MWh and the net cost.

### Regions

Each bus belongs to a base region: its `region` column on nodes.csv, else its `zone`, else its `country`. `regions.csv` gives each region a `parent`, so regions nest to any depth (for example zone → country → power pool). Every run then reports load, unserved energy, generation, net position and load-weighted price for each region at every level (`regions` in the summary, a table in the report and the app).

`max_export_mw` and `max_import_mw` on a region limit its net exchange in each hour: flows leaving it minus flows arriving, measured at the sending end, across every line that crosses its boundary. The run adds `region_limits_YEAR.csv` with the hours each limit binds.

### Wheeling

Each row of `wheeling.csv` is a $/MWh charge for power crossing between regions `a` and `b`, in either direction. A line is charged at the lowest level of the hierarchy where its two ends are in different regions and that pair has a charge, so a charge between two countries applies to every line between their zones. Charges are part of the dispatch cost, so they reduce trade that is worth less than the charge. The run adds `wheeling_YEAR.csv` (MWh and $ by border), and the summary gives the total.

### Unit commitment

With `"unit_commitment": true` in case.json, each thermal plant gets an hourly on/off decision and the run becomes a mixed-integer programme. While on, a plant runs between `min_mw` and its available capacity; while off, it produces nothing. Per plant, `start_usd` (or `start_usd_mw` × capacity) is the cost of a start and `min_up_h` and `min_down_h` the minimum hours on and off; the defaults are `uc_start_usd_mw`, `uc_min_up_h` and `uc_min_down_h` in case.json. A plant with `commit` set to 0 is left out and keeps `min_mw` as must-run. Plants may start the period on or off at no cost, and status is not carried between blocks.

Prices are the duals of the dispatch with the commitment fixed. Each solve stops at `uc_mip_gap` (default 1%) or after `uc_time_limit_s` seconds (default 300) and keeps the best commitment found. Generation gains `starts`, `start_cost_usd` and `hours_on`, and start costs are included in the production cost. Commitment is much slower than the LP: on large grids use daily blocks.

### Outputs

Besides the hourly price, generation, unserved energy and flow tables, every run writes `summary_YEAR.json` (load, unserved energy, generation by type, production cost including net interchange, price statistics by location, hours at VOLL, mean line loading) and `report_YEAR.html`, a self-contained page with the same figures and a price chart. Pass `--no-report` to skip them.

### Input checks

`Case(path)` checks the files as it loads them and raises `CaseError` with every problem it finds, each naming the file and CSV row, e.g.

```
invalid case:
  - generators.csv row 4 (Wind C): profile 'wnd' is not a column in profiles.csv
  - branches.csv row 3 (L23): x_pu must be > 0, got 0
```

Use `open_pcm.check_case(case)` to get the list without an exception, or `Case(path, validate=False)` to skip the checks.

## Solve modes

Set `"mode"` in `case.json`, or pass `--mode`. The flag wins over the file. The default is `nodal`, and a nodal run matches a run that never sets a mode.

### nodal

One DC power-flow model over every bus and branch. Use this when congestion inside the network matters and the whole case still fits in one LP.

### zonal

Buses are grouped into zones, and the market clears on one bus per zone.

Put a `zone` column on `nodes.csv`, or a `zones` object in `case.json` such as `{"1": "NE", "2": "NE", "3": "SW"}`. A non-empty `zone` cell wins. The map fills buses left blank. Every bus needs a zone.

Branches inside a zone are dropped. Branches that join two zones become one transfer: the rating is the sum of the tie-line MVAs, and the loss percent is the average weighted by those ratings. The zonal LP has no DC angles, only these transfer limits, with the same plants, load and unserved energy as the nodal model.

Use zonal for a bidding-zone study, or for a fast look at inter-zone limits when prices inside a zone are not needed.

The price table has one column per zone, and generation rows carry a `zone` column. `net_position_<year>.csv` is hourly load, generation, unserved energy and net export (positive means the zone generates more than it consumes). `transfers.csv` lists the summed tie ratings.

### zonal-nodal

Three stages.

1. **Stage A** is the zonal solve. It fixes each zone's net position and the flow on each inter-zone transfer.
2. **Stage B** solves the nodal DC model of each zone on its own. Zones run in parallel. Tie flows from stage A are fixed injections at the border buses, split across the physical ties in proportion to rating. Plants are redispatched inside the zone, subject to internal line limits. Shortage and spill slacks exist so an impossible schedule still solves; they are priced above the value of lost load, so the model serves load and holds the border whenever it can.
3. **Stage C** balances what stage B could not. It moves the inter-zone flows, still within the summed ratings, to cover each zone's residual. Energy that still does not match is slack, priced at `imbalance_penalty_usd_mwh` (default: `voll_usd_mwh`). The run reports the stage B shortfall and spill, the stage C slack, and the penalty cost.

Use zonal-nodal when the day-ahead result is zonal but internal limits still have to be checked, and the zones are easier to solve separately than as one nodal LP of the whole system.

The main price, generation, unserved and flow files are the stage B nodal results. Stage A is also written as `zonal_prices_<year>.csv` and `zonal_flows_<year>.csv`. Border balancing is `imbalance_<year>.csv` and `balancing_flows_<year>.csv`.

## The app

```
open-pcm gui
```

opens OPEN-PCM in your browser (http://127.0.0.1:8760/). From there you can:

- **Pick a model** from the library on the left, grouped by region. The packaged library holds the synthetic example plus models of West Africa (WAPP nodal, Liberia), Southern Africa (SAPP zonal), Pakistan, Central Asia (CASA), Europe (90 zones) and seven US ISOs (ERCOT, CAISO, PJM, MISO, SPP, NYISO, ISO-NE, at county level). Each model's Overview tab says where its data came from and what was assumed (`conversion_notes.md` in its folder).
- **Open your own case** with *Open folder or workbook…*, a file explorer for this computer. Folders with `nodes.csv` and `.xlsx` workbooks open directly.
- **Edit** any table in a grid (filter, add and delete rows) and the `case.json` settings. Packaged models are read-only: *Save a copy to edit* copies one into your workspace, `~/OPEN-PCM/models` (or `$OPEN_PCM_HOME/models`), where it appears under the library. Every save is checked and problems are listed.
- **Run** a week, a month, a quarter, the whole year or any hours, in nodal, zonal or zonal-nodal mode, optionally in daily, weekly or monthly blocks.
- **Read the dashboard**: headline figures, hourly generation by source against load, prices (mean or any bus or zone), the price duration curve, a network map coloured by price with line loading, energy by source, the most loaded lines, prices by location, reserve and plants. With *Save results* on, the CSV tables and the HTML report are written to `~/OPEN-PCM/results/<model>/<time>`.

Extra library folders can be listed in `$OPEN_PCM_LIBRARY`. The server binds to 127.0.0.1 by default. Bound to any other address (`--host`), it serves the packaged models read-only and does not browse, edit or save.

### Library models

The models are converted from TEI's regional model data by `scripts/build_library.py` using `open_pcm/convert.py`. They are starting points for studies, not calibrated or validated models. In particular the US ISO models are built from public data only (HIFLD lines, EIA-860 plants, county load estimates) with generic costs and synthetic wind and solar shapes, and the SAPP model is zonal because the nodal SAPP network is still under review. Large models (Europe, the CASA and Pakistan nodal grids, MISO and PJM) take minutes per simulated week; use blocks for a year.

## Tests

```
python -m pytest -q
```

## Licence

MIT. Copyright (c) 2026 Transition Economics Institute. See `LICENSE`. Please cite using `CITATION.cff`.
