# OPEN-PCM

See the [changelog](CHANGELOG.md) for what has changed.

OPEN-PCM is a small production cost model for power systems, written in Python. It solves hourly dispatch with DC power flow, line losses, thermal plant fuel costs, wind and solar profiles, storage, hydro energy budgets, minimum plant output, an upward reserve requirement co-optimised with energy, and import/export points, using the open-source HiGHS solver. The default is one nodal linear programme. The same case can also be cleared as a zonal market, or as a zonal market followed by a nodal solve inside each zone.

It is a standalone tool: install it, start a case with `open-pcm new`, fill in CSV files or one Excel workbook, check it, solve it, and read the HTML report, from the command line or a local web page. **[docs/USER_GUIDE.md](docs/USER_GUIDE.md)** walks through a study from start to finish.

The core solves a contiguous block of hours as one linear programme. The same hours can be solved as consecutive blocks, with storage levels carried across the joins. Optional mixed-integer unit commitment includes initial conditions, minimum operating times, startup costs and hourly ramp limits. Capacity expansion is outside this package.

## Install

```
pip install "open-pcm[excel] @ git+https://github.com/transitioneconomicsinstitute-commits/open-pcm"
```

or, from a checkout, `pip install -e ".[excel]"` (add the `test` extra to run the tests). The `excel` extra (openpyxl) is needed for `.xlsx` workbooks and for `export-results`.

Requires Python 3.9 or later, numpy, pandas, scipy and highspy.

For large cases, HiGHS's parallel interior-point solver HiPO needs `pip install highspy-extras` (or `pip install open-pcm[hipo]`); pass `method='hipo'` to `LP.solve`, optionally with `tol=1e-6` and `threads=N`. Interior-point solves run with crossover by default for usable dual prices. HiPO currently runs on x86-64; on some ARM servers the extras build stops with an illegal-instruction error, so use `method='ipm'` there.

## Quick start

```
open-pcm demo out
```

This solves the bundled synthetic example (the first 48 hours) and writes the CSV tables, `summary_2027.json` and `report_2027.html` to `out`. The last line printed gives the report path and a one-line summary: load, unserved energy and mean price. Open the report in a browser. `open-pcm demo` with no folder writes to `open_pcm_demo`.

## Your own case

```
open-pcm new my_case                 # a copy of the synthetic example; add --empty for headers only
open-pcm check my_case               # lists every problem with file, row and column, and how to fix it
open-pcm info my_case              # short summary: buses, lines, plants by type, load hours and peak, years (add --json)
open-pcm library                     # list the bundled models (add --json) with the case path to pass to run
open-pcm run my_case out             # solve; the year defaults to base_year in case.json
```

1. `new` creates the folder. Replace the example data with yours. The files and columns are described under [Case format](#case-format).
2. `check` reads the case without solving it. Fix what it lists and run it again until it is clean. The same checks run at the start of every solve.
3. `run` writes the tables and the report to the output folder.

Useful options for `run` (see `open-pcm run --help` for all of them): `--year 2030` for another year, `--hours 0 47` for hours 0 to 47 (the default is 0 to 167), `--mode zonal` to clear zones instead of buses, `--blocks 48 48 72` to solve the horizon as consecutive blocks, `--time-limit` and `--accept-gap` for the solver, and `--no-report` to skip the HTML report. A case can also be a single `.xlsx` workbook (see [Case format](#case-format)).

To compare two runs, `open-pcm compare out_a out_b` prints each headline metric for both folders and the difference (B minus A).

If `open-pcm run` fails, a `Hint:` line after the error says in plain language what to try. The next-step commands printed after a run quote paths for your platform (double quotes on Windows).

Add `--csv OUT` to `open-pcm compare` to also write the table to a CSV file, for example `open-pcm compare out_a out_b --csv diff.csv`. `open-pcm check my_case --json` prints the problems as JSON rows for scripts, and `open-pcm version` prints the installed version. `open-pcm doctor` checks the installation (Python, solver, Excel support, GUI, results folder, bundled example) and prints OK, WARN or FAIL with a fix hint for each.

## The app

```
open-pcm-gui
```

opens OPEN-PCM in your browser at http://127.0.0.1:8760/. Options are `--host`, `--port` and `--no-browser`. Bound to any address other than 127.0.0.1, the server serves the packaged models read-only and does not browse, edit or save.

- **Header.** *Load example* solves the bundled example and shows its report, with no other setup. *New case...* creates a case in your workspace, `~/OPEN-PCM/models` (or `$OPEN_PCM_HOME/models`). *Open folder or workbook...* is a file explorer for this computer; folders with `nodes.csv` and `.xlsx` workbooks open directly.
- **Model library** (left). Models grouped by region: the synthetic example, West Africa (WAPP nodal, Liberia), Southern Africa (SAPP zonal), Pakistan, Central Asia (CASA), Europe (90 zones) and seven US ISOs (ERCOT, CAISO, PJM, MISO, SPP, NYISO, ISO-NE, at county level). Extra library folders can be listed in `$OPEN_PCM_LIBRARY`. Packaged models are read-only; *Save a copy to edit* copies one into your workspace.
- **Run & results.** Choose the year, a period (first week, January, July, first quarter, whole year or custom hours), the mode (nodal, zonal or zonal-nodal), the decision period for blocks, look-ahead, commitment detail, storage ending charge, and whether to commit plants on and off. Market pools can be set under *Group areas into market pools*. A run goes on in the background: the page shows elapsed time, hours solved and a rough time left, and you can keep using it. If a run fails, the page explains the likely cause in plain language and keeps the raw error in a collapsible section. The page has form labels, live status messages and a visible keyboard focus outline for screen reader and keyboard use. The dashboard then shows headline figures, hourly generation by source against load, prices (mean or any bus or zone), the price duration curve, a network map coloured by price with line loading, energy by source, the most loaded lines, prices by location, reserve and plants. A second run of the same model adds a comparison with the previous one. The *Compare saved runs* card appears once two runs are saved: pick two and it shows the same table, with differences as B minus A. With *Save results* on, the CSV tables and the HTML report are written to `~/OPEN-PCM/results/<model>/<time>`.
- **Edit data.** Every table of the case in a grid (filter, add and delete rows) and the `case.json` settings. Every save is checked and problems are listed with their file and row.
- **Overview.** Where the model's data came from and what was assumed (`conversion_notes.md` in its folder), with the case's headline figures.

### Library models

The models are converted from TEI's regional model data by `scripts/build_library.py` using `open_pcm/convert.py`. They are starting points for studies, not calibrated or validated models. In particular the US ISO models are built from public data only (HIFLD lines, EIA-860 plants, county load estimates) with generic costs and synthetic wind and solar shapes, and the SAPP model is zonal because the nodal SAPP network is still under review. Large models (Europe, the CASA and Pakistan nodal grids, MISO and PJM) take minutes per simulated week; use blocks for a year.

## Python API

```python
import open_pcm

r = open_pcm.demo("demo_out")             # bundled example, first 48 hours
print(r.summary())                        # load, unserved energy, mean price, report path
print(r.mean_price, r.unserved_mwh, r.load_mwh, r.report)

a = open_pcm.run_case("my_case", year=2027, out="out_a", hours=(0, 167))
b = open_pcm.run_case("my_case_v2", year=2027, out="out_b", hours=(0, 167))
print(open_pcm.compare(a, b))             # metric table, differences are B minus A
```

`run_case` takes a case folder, and `compare` takes two results, summary dictionaries or output folders. Both use the same code as the command line and write the same outputs. Lower-level functions such as `gd.dispatch` are shown under [Reference](#reference).

## Export to Excel

```
open-pcm export-results out                  # writes out/results.xlsx
open-pcm export-results out --out book.xlsx  # or choose the file
```

`export-results` turns the CSV tables and summary of a finished run into one workbook. It needs the `excel` extra. To move a case itself between folders and workbooks, use `open-pcm to-xlsx` and `open-pcm from-xlsx`.

## Working with open-pcm-expand

[open-pcm-expand](https://github.com/transitioneconomicsinstitute-commits/open-pcm-expand) plans which generators, batteries and lines to build, year by year, on top of an open-pcm case. Its `export-to-pcm` command (or `result.to_pcm(out)` in Python) writes a case folder for a chosen year. Run it with `open-pcm check` and `open-pcm run`, or open it in the app, like any other case. The tools stay separate: open-pcm does not need open-pcm-expand installed.

## Reference

### Blocks

`blocks` solves the horizon as consecutive blocks instead of one LP. An integer is a block length; the last block is shorter when the length does not divide the horizon. A sequence of lengths has to add up to the number of hours. The storage level at the end of a block is the starting level of the next, and the tables come back in the same shape as a single solve: hourly prices, with generation, unserved energy and flows totalled over the whole horizon.

Plant on/off status, remaining minimum-time obligations, previous output and storage charge carry between retained blocks. Optional look-ahead guides the next decision without adding future hours to reported results. Storage works in all solve modes; combined zonal–nodal mode uses a connected physical re-clear. See [chronological scheduling and market pools](docs/CHRONOLOGICAL_SCHEDULING.md).

```python
res = gd.dispatch(case, 2027, blocks=(48, 48, 72))
res = gd.dispatch(case, 2027, range(168), blocks=48)
```

```
python -m open_pcm open_pcm/examples/synthetic_4node out --year 2027 --blocks 48 48 72
```

`storage.csv` is optional. `mw` is the charge and discharge rating, `mwh` the tank, `efficiency` the share of each charged MWh that is stored (default 1), `initial_mwh` the level at the first hour (default 0), and `vom` a cost on charge and discharge.

### Time limit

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
| `case.json` | `base_year`, `discount_rate`, `voll_usd_mwh`, `ref_node`, `demand_growth` (annual fraction applied to `peak_MW` from `base_year`, default 0), optional `line_loss_frac`, `line_losses` (`demand` or `branch`), `losses_in_demand_pct`, `flow_cost_usd_mwh`, `spill_usd_mwh`, `mode` (`nodal`, `zonal`, `zonal-nodal`), `zones` (bus id to zone name), `imbalance_penalty_usd_mwh` |
| `nodes.csv` | `node`, `name`, `peak_MW`, optional `zone` |
| `profiles.csv` | 8760 rows: `load` and any wind or solar capacity-factor columns |
| `generators.csv` | `name`, `node`, `type` (`thermal`, `hydro`, `solar`, `wind`), `mw`, `heat_rate`, `fuel_usd_mmbtu`, `vom`, `profile` (solar/wind capacity factor, or hydro inflow shape), optional `min_mw`, `must_run` (true or false, default false), `energy_mwh_year` (hydro), `reserve_mw` |
| `branches.csv` | `name`, `from`, `to`, `MVA`, `x_pu`, `loss_pct` |
| `storage.csv` | optional: `name`, `node`, `mw`, `mwh`, `efficiency`, `initial_mwh`, `vom` |
| `interchange.csv` | optional: `name`, `node`, `import_mw`, `export_mw`, and `price_usd_mwh` or `price_profile` (a $/MWh column in `profiles.csv`) |
| `regions.csv` | optional: `region`, `parent`, and optional `max_export_mw` and `max_import_mw` |
| `wheeling.csv` | optional: `a`, `b`, `usd_mwh`: the charge for power crossing between regions `a` and `b` |

`case.json` also takes `reserve_up_frac`, `reserve_up_mw` and `reserve_penalty_usd_mwh` (see below). A whole case can instead be one `.xlsx` workbook with a sheet per file (`case` holds key/value pairs); `open-pcm to-xlsx` and `open-pcm from-xlsx` convert, and any command that takes a case accepts the workbook path.

### Hydro

A `hydro` plant may produce up to `mw` in any hour and at most its energy budget over the solved hours: `energy_mwh_year` shared out by its `profile` column (an inflow shape, any non-negative numbers), or evenly by hours when it has no profile. Solving a week gives it that week's share. Blocks each get their own share.

### Minimum output

`min_mw` is the lowest output of a thermal or hydro plant while it runs. What it does depends on the run:

| | Unit commitment on | Unit commitment off (default) |
|---|---|---|
| `must_run` is true | output stays at or above `min_mw` in every hour | the same |
| thermal, unmarked | applies while the plant is on; the model may shut it down | relaxed to zero |
| hydro, unmarked | output stays at or above `min_mw` | relaxed to zero |

A linear dispatch cannot represent a plant that is off, so holding every minimum would force plants to run that could be shut down. The run prints one line with the number of plants relaxed, and the summary reports it as `relaxed_minimums`. Turn on unit commitment when minimums matter. Mark `must_run` only for plants that really have to run, such as nuclear or a contracted minimum. With commitment on, `commit` set to 0 also holds a thermal plant at its minimum. A hydro minimum is cut back if the water budget cannot cover it.

### Must-take surplus and curtailment

No bus can dispose of energy freely. Energy may be surplus only where the model cannot avoid producing it:

- a fixed injection;
- the `min_mw` of a plant that has to run: one marked `must_run` or, with unit commitment on, hydro and thermal with `commit` set to 0;
- a committed plant while its starting state keeps it on: its minimum until the minimum up time is served, or more if it can only ramp down slowly.

A plant the model can shut down, or chose to start, gets no such allowance. The surplus stays at that bus and cannot exceed this output in that hour. It costs `spill_usd_mwh` in case.json (default 50 $/MWh; a blank or 0 uses the default), so it comes after curtailing wind and solar, exporting and storing. The price at a bus with surplus is minus that value, which can make the mean price of a case with much must-run output negative. It is not a floor for the whole system: congestion or a negative import price can push a price lower. A high value can also leave load unserved on a congested grid, where the only other way to relieve a line is to turn must-run output down.

Every run reports three separate things:

- **Curtailment** is wind and solar energy that was available but not generated, by plant and hour (`curtailment_YEAR.csv`, with totals in `curtailment_by_plant_YEAR.csv`).
- **Unused hydro budget** is water a hydro plant was allowed to use over the solved hours and did not (`hydro_budget_YEAR.csv`). It has no hourly value.
- **Must-take surplus** is minimum output or fixed injection that the network could not use (`must_take_surplus_YEAR.csv` by bus and hour, and `must_take_surplus_MWh` in `unserved_YEAR.csv`). The older `spill_MW` columns of the pool and imbalance tables hold the same quantity.

### Line losses

By default a branch itself loses nothing, and its losses are added to demand. The run solves the network, works out each branch's loss (`loss_pct`, or `line_loss_frac`, × net flow) hour by hour, adds half to demand at each end, and solves again until the losses in demand match those of the final flows. The target is one part in a million of losses; the last few solves start from the one before and are quick. With storage or unit commitment, a match within 1% is accepted. The run warns if it cannot get within 1%.

Power therefore never flows both ways on a branch in the same hour. `load_MWh` and unserved energy include losses, `losses_in_demand_MWh` in `unserved_YEAR.csv` shows the added part by bus, and `flows_YEAR.csv` gives each branch's `net_MWh` and `loss_MWh`. The pool tables keep delivered load and `internal_losses_MW` apart. Reserve requirements stay on demand before losses. Prices differ between buses because of congestion and wheeling charges, and no longer because of losses along the way.

- `"losses_in_demand_pct": 5` replaces the calculation with a flat 5% of delivered demand. Branch loss percentages are then ignored.
- `"line_losses": "branch"` brings back the model used before 0.9.1, in which each branch loses a share of its forward and reverse flow and prices include marginal losses. Where prices are negative enough, that model gains by sending energy both ways at once and burning it as losses, which no real line does. `two_way_MWh` and `two_way_loss_MWh` report it and the run warns. A high `spill_usd_mwh` makes it worse, because burning energy is then cheaper than reporting it as surplus; the run warns about that too.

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

With `"unit_commitment": true` in case.json, each thermal plant gets an hourly on/off decision and the run becomes a mixed-integer programme. While on, a plant runs between `min_mw` and its available capacity; while off, it produces nothing. Per plant, `start_usd` (or `start_usd_mw` × capacity) is the cost of a start and `min_up_h` and `min_down_h` the minimum hours on and off; the defaults are `uc_start_usd_mw`, `uc_min_up_h` and `uc_min_down_h` in case.json. A plant with `commit` set to 0 is left out and keeps `min_mw` as must-run. Initial state and output are configurable. Starting an initially off plant incurs its startup cost; status and outstanding minimum-time obligations carry between blocks.

Prices are the duals of the dispatch with the commitment fixed. Each solve stops at `uc_mip_gap` (default 1%) or after `uc_time_limit_s` seconds (default 300) and accepts a time-limited commitment only when an explicit `accept_gap` permits its reported gap. Time-limited accepted results remain flagged after the price solve. Generation gains `starts`, `start_cost_usd` and `hours_on`, and start costs are included in the production cost. Commitment is much slower than the LP: on large grids use daily blocks.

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

First solve the zonal market schedule, then re-clear the connected nodal network
with physical transmission limits, losses, wheeling, commitment, storage and
reserves active. The final solve can redispatch plants and storage instead of
trading only residual slack. Final physical states carry to the next window.
Scheduled zonal prices and flows remain available alongside actual nodal results,
net positions and schedule adjustments. See [chronological scheduling](docs/CHRONOLOGICAL_SCHEDULING.md)
for changed imbalance-table semantics, ending-energy rules and configurable
commercial pools (including user-defined groups of areas within WECC cases).

## Tests

```
python -m pytest -q
```

## Licence

MIT. Copyright (c) 2026 Transition Economics Institute. See `LICENSE`. Please cite using `CITATION.cff`.
