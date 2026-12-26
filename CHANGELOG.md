# Changelog

All notable changes to this project are listed here. The format follows Keep a Changelog.

## [Unreleased]

Changes merged since 0.9.1.

### Added

- `open-pcm demo` runs the bundled example in one command.
- Python API: `open_pcm.demo` and `run_case` return a result object.
- `compare` (Python, CLI and GUI) shows two runs side by side.
- Nodal price map in the run report and GUI, with bus price and line loading.
- GUI: Load example button.
- GUI: New case form creates and checks a case in `~/open_pcm_cases`.
- GUI: runs happen in the background with progress and elapsed time, one at a time.
- Export saved results to one Excel workbook (CLI, function and GUI download).
- Sensitivity sweep (Python and CLI) that writes `sweep.csv`.
- GUI: Sensitivity card runs a sweep and charts mean price, with a CSV download.
- Optional `--year`, which defaults to the base year.
- Library smoke tests: every packaged model loads, opens in the GUI and passes `check_case`.
- Manual install smoke workflow (`pip install .` then `open-pcm demo`).
- `open-pcm version` prints the installed version.
- `open-pcm check CASE --json` prints problems as JSON rows.
- `open-pcm compare A B --csv OUT` also writes the comparison table to a CSV file.
- GUI: Compare saved runs card compares two saved runs (B minus A).
- Failed runs show a plain-language hint: a "Hint:" line in the CLI and a short explanation in the GUI, with the raw error kept in a collapsible section (`open_pcm/errors.py`).
- GUI: the run panel shows hours solved and a rough time left.
- GUI accessibility: form labels, live status regions, table header scopes and a visible focus outline.

### Changed

- `open-pcm check` gives fix hints, grouped by file, with a count.
- Check messages name the spreadsheet row and column, and the GUI shows them in a table.
- The bundled synthetic example has enough capacity, so the demo has no unserved energy.
- README leads with install, demo and GUI, with a five-minute path to a first result.
- Tests fail if they change the packaged example data.

### Fixed

- Next steps quote paths for the current platform (double quotes on Windows).
- GUI responses write NaN and infinity as null, so the JSON is valid.
- Sweep casts columns to float before scaling, so integer `peak_MW` no longer fails.

### Also in this release

- The bundled synthetic 4-node example now has enough capacity: `open-pcm demo` shows no unserved energy and a mean price of about 69 $/MWh (before: 10,835 MWh unserved and a mean price pinned at VOLL, 1,500 $/MWh). Gas CC A is 750 MW, Gas peaker B 400 MW and Oil engines C 250 MW.
- Conversion notes name the source folder only, not its full path on the computer that ran the converter. A test now fails if a packaged file contains a local path.

## 0.9.1 (2026-12-22)
**`min_mw` no longer makes a plant must-run by itself.** With unit commitment off, a plant with `min_mw` can go down to zero unless it is marked `must_run` (new true/false column on generators.csv, default false). Before, every such plant was forced to run at its minimum, because a linear dispatch cannot represent a plant that is off. A run prints how many minimums were relaxed. Mark plants that really have to run, or turn unit commitment on. With commitment on, minimums work as before, and a `must_run` plant is never shut down.

Default results change for every case with `min_mw` or line losses.
- In the library, only nuclear plants with a minimum output are marked `must_run`: 6 units in Pakistan and 30 zonal fleets in Europe. West Africa and Central Asia have minimums but no evidence of must-run plants, so none is marked.
- Line losses are now carried in demand by default, so power can no longer flow both ways on a branch in the same hour or burn energy that way. Branches are lossless; each branch's own loss percentage is applied to its net flow, hour by hour, and added to demand at its two ends, half each. The network is solved again until the losses in demand match those of the flows. Library cases took from less time than before to about five times as long, and MISO about six times. Cases without line losses are solved once, as before.
- Prices no longer include marginal losses, so they are usually a little lower and more even across buses. Load and unserved energy include losses.
- `"line_losses": "branch"` keeps the earlier lossy-branch model, with its two-way flow warning. `losses_in_demand_pct` still sets a flat percentage instead.
- `flows` gains `net_MWh`. Pool tables show losses in demand as `internal_losses_MW`, apart from load.
- Must-take surplus is limited to output the model cannot avoid: fixed injections, the minimum of plants that have to run, and output forced by a committed plant's starting state. A committed plant that the model can shut down, or chose to start, can no longer discard energy.
- The default `spill_usd_mwh`, the price of must-take surplus, is 50 $/MWh (it was 0.1). Prices at buses with surplus are minus this value. A value set in case.json is still used.
- A blank `loss_pct` cell uses `line_loss_frac`. `flow_cost_usd_mwh` must not be negative.

## 0.9.0 (2026-12-22)
Results change for any case that has `min_mw` plants or sets `spill_usd_mwh`.
- Fix: energy can no longer be disposed of at every bus. Earlier versions added an unlimited, usually free, spill variable at all buses when a plant had `min_mw` or `spill_usd_mwh` was set. On a meshed network the solver used it at buses with no plant to relieve overloaded lines, which understated unserved energy and congestion. Surplus is now allowed only for must-take output (minimum output, only while on for a committed plant, and fixed injections), at its own bus and up to that output in each hour. This applies to every solve mode, N-1 and blocks.
- `spill_usd_mwh` now means the price of must-take surplus. The default is 0.1 $/MWh (it was 0). A value of 0 used to allow free disposal everywhere; it now uses the default and warns. Negative values are rejected. The setting no longer adds a spill variable to a case without must-take output. The seven US library cases no longer set it.
- Prices: a bus with must-take surplus is priced at minus `spill_usd_mwh`. Free disposal no longer holds prices at or above zero, so congestion can give negative prices at other buses.
- Curtailment is reported for wind and solar by plant and hour (`curtailment`, `curtailment_by_plant`). Hydro reports its unused water budget (`hydro_budget`), and must-take surplus has its own table (`must_take_surplus`) and columns in `unserved_YEAR.csv`. The hourly column `spilled` is renamed `must_take_surplus`. The summary, HTML report and app show the totals.
- Two-way flow: `flows` gains `loss_MWh`, `two_way_MWh` and `two_way_loss_MWh`, and a run warns when a branch carries forward and reverse flow at once and burns energy as false losses.
- New option `losses_in_demand_pct` (off by default): branches are lossless and demand is raised by this percentage, so two-way flow burns nothing.
- Storage that would charge and discharge at once at negative prices is first settled by fixing its direction and solving again, kept only if proven within `uc_mip_gap` of the optimum. The mixed-integer solve remains the fallback. Large cases that would have hit the time limit now solve.
- `feas_penalty` slacks must have a positive price. Negative bus load is treated as a fixed injection.

## 0.8.2 (2026-12-19)
- Full N-1 option (`contingencies: "all"` or `"full"`) and lean N-1 naming (`"auto"` or `"lean"`), with a vectorised violation check.

## 0.8.1 (2026-12-18)
- Optional N-1 security constraints (`"n1": {"mode": "preventive" | "corrective"}`): auto or named contingencies and monitored branches, emergency rating, iterative constraint generation across windows, corrective post-fault storage injection, `n1` and `n1_binding` outputs, nodal only and off by default.

## 0.8.0 (2026-12-11)
- Optional economic load shedding (`shed_usd_mwh`, `shed_frac`, or a per-bus `shed_usd_mwh` column on nodes.csv): load can be shed below VOLL, with shed energy reported separately in `unserved_YEAR.csv` and the hourly generation table. Off by default. The GUI has an "Economic load shedding" toggle in Settings and shows shed energy and hours with shedding on the results dashboard.
- Keep normal ramp-down limits when a derate is above actual plant output; permit a forced drop only to the new available capacity.
- Chronological commitment and storage: initial conditions, first-hour startup accounting, minimum-time and ramp carryover, retained-boundary checkpoints, configurable additional look-ahead, and a relaxed distant integer tail.
- Storage: exclusive near-term charge/discharge, asymmetric ratings and efficiencies, availability and standing losses, throughput cost, terminal targets/values and sustained upward reserve from available energy.
- Connected physical re-clear in combined zonal–nodal mode, with feasible storage/commitment and schedule-adjustment exports; imbalance outputs now describe final physical shortfall.
- Configurable commercial area pools, balances and dashboard summaries, retaining physical limits and wheeling in nodal/combined modes.
- Flag accepted time-limited MIP results correctly after the fixed-integer price solve.
- Fix chronological runs: non-consecutive hours are solved as asked, hydro minimums fit each period's budget, and outages or derates after a block join no longer make a case infeasible. Storage without commitment is solved as an exact LP unless it would charge and discharge at once.

## 0.7.0 (2026-12-02)
- Unit commitment (`"unit_commitment": true`): on/off decisions for thermal plants with start costs, minimum output while on, and minimum up and down times, solved as a MIP; prices come from the dispatch with commitment fixed. Results add starts, start cost and hours on.
- Region hierarchy (`regions.csv`): regions nest to any depth, results roll up by region at every level, and regions can have net export and import limits.
- Wheeling charges (`wheeling.csv`) on power crossing between regions at any level, reported by border.
- The converter carries source wheeling charges, a zone → country → pool hierarchy and unit commitment defaults; WAPP, Pakistan and CASA in the library now include them (commitment off by default).
- The app edits regions and wheeling tables and shows region totals, wheeling by border and plant starts.

## 0.6.0 (2026-12-01)
- The app (`open-pcm gui`): model library by region, a file explorer to open case folders and workbooks, a grid editor for every table and the settings, save-a-copy into a workspace, runs by period, mode and block, and a results dashboard (generation mix, prices by location, price duration, network map, line loading, energy by source, reserve, plants). It opens in the browser on start.
- A packaged model library (`open_pcm/library`): WAPP nodal, Liberia nodal, SAPP zonal, Pakistan nodal, Central Asia nodal, Europe zonal, and ERCOT, CAISO, PJM, MISO, SPP, NYISO and ISO-NE at county level, built by `scripts/build_library.py`.
- `open_pcm.convert`: converters from TEI PRO input folders, liberia-model, sapp-model, europe-validation and the WattView ISO network atlas, plus `reduce_case` to merge buses by a column.
- Per-bus load shapes (`load_profile` on nodes.csv); zonal runs weight them by peak.
- Thermal plants may take an availability `profile`.
- A node spill variable when plants have `min_mw` (or `spill_usd_mwh` is set), so must-run surplus no longer makes a case infeasible.
- One reference bus per electrical island, so cases with islands solve with valid prices.
- Interior-point solves now run crossover by default (`crossover=False` on `LP.solve` skips it). Without it HiGHS could report Optimal with prices that were not dual feasible, far above VOLL.
- Blocks with no storage between them are solved in parallel; the app offers 6-hour, daily, weekly and monthly blocks and picks daily blocks for large models.
- Results carry hourly generation by type (`generation_hourly_by_type_YEAR.csv`) and hours at each line's limit (`congested_h`).
- `profiles.csv.gz` is read when `profiles.csv` is absent.

## 0.5.0 (2026-12-01)
Standalone release: everything needed to run a study on your own data ships in the package.
- Hydro plants (`type` `hydro`) with an annual energy budget shared by an inflow profile.
- `min_mw` minimum output for thermal and hydro plants.
- Upward reserve requirement co-optimised with energy (`reserve_up_frac`, `reserve_up_mw`, `reserve_penalty_usd_mwh`), with per-plant `reserve_mw` and storage participation. Adds `reserve_YEAR.csv` and `reserve_MWh`.
- Interchange points (`interchange.csv`) that import or export at a fixed or hourly price. Adds `interchange_YEAR.csv`.
- Every run writes `summary_YEAR.json` and a self-contained `report_YEAR.html`; `--no-report` skips them.
- Commands: `open-pcm new`, `check`, `to-xlsx`, `from-xlsx`, `gui`, `run`, and `--version`. The old `open-pcm CASE OUT --year Y` form still works.
- A case can be one `.xlsx` workbook (extra `excel`, openpyxl). `Case('book.xlsx')` reads it directly.
- The GUI opens your own case folder or workbook by absolute path when bound to loopback.
- The example moved into the package (`open_pcm/examples`), so a pip install includes it. Package metadata uses an SPDX licence string.
- User guide in `docs/USER_GUIDE.md`.
- The GUI chart can show the hourly price at one node (or zone in zonal mode) as well as the mean. The axis now drops below zero when prices go negative.

## 0.4.2 (2026-11-17)
- A local web UI, started with `python -m open_pcm.gui` or `open-pcm-gui`, loads a packaged example, runs a solve, and shows a summary plus an hourly price chart. It uses only the Python standard library for the server. Only cases under `examples/` can be opened.

## 0.4.1 (2026-11-04)
- Cases are checked when loaded. Unknown node ids, missing columns, non-numeric or negative values, zero `x_pu`, unknown generator types, profile names that are not in `profiles.csv`, capacity factors outside 0-1, and a bad `ref_node` now raise `CaseError` listing every problem with its file and row, instead of a bare `KeyError` or a divide-by-zero deep in the LP build.
- `check_case(case)` returns the same list without raising. `Case(path, validate=False)` skips the check.

## 0.4.0 (2026-11-03)
- A horizon can be solved as consecutive blocks (`blocks` on `dispatch`, or `--blocks`). Storage levels cross each join, and the tables are stitched into one result.
- Optional `storage.csv`: power, energy, charge efficiency and the initial level. Cases without it are unchanged. Zonal-nodal does not schedule storage.
- `time_limit` on `LP.solve` and `dispatch`. A solve that hits the limit is kept when `accept_gap` is set and the relative gap or primal-dual objective error is within it. `meta['flagged']` is then true.

## 0.3.0 (2026-10-29)
- Solve mode `nodal` (default), `zonal`, or `zonal-nodal`, set in `case.json` or with `--mode`.
- Zonal mode groups buses by a `zone` column or a `zones` map. Inter-zone transfer limits are the summed tie-line ratings.
- Zonal-nodal runs the zonal market, then a nodal solve in each zone with the border flows fixed, then a border balancing step that reports slack and penalty cost.

## 0.2.0 (2026-10-23)
- `LP.solve` accepts `method='hipo'` (HiGHS's parallel interior-point solver; install the optional extra `open-pcm[hipo]`, i.e. `highspy-extras`), plus `tol` (IPM optimality tolerance) and `threads`. Interior-point methods (`ipm`, `ipx`, `hipo`) run without crossover and retry with crossover if the solve is not optimal.
- Demand growth from `base_year` is applied to node load peaks.
- `crf` handles a zero discount rate and validates its inputs.
- Dispatch rejects empty or out-of-range hour ranges.
- Project renamed to OPEN-PCM (package `open_pcm`, CLI `open-pcm`).

## 0.1.0 (2026-10-15)
- First release: hourly nodal production cost model with DC power flow, losses, thermal fuel costs and wind/solar profiles, solved as one sparse LP with HiGHS.
