# OPEN-PCM user guide

This guide takes a study from an empty folder to a report. The README is the reference for every column and option.

## 1. Install

You need Python 3.9 or later.

```
python -m venv pcm
source pcm/bin/activate            # Windows: pcm\Scripts\activate
pip install "open-pcm[excel] @ git+https://github.com/transitioneconomicsinstitute-commits/open-pcm"
open-pcm --version
```

Drop `[excel]` if you will not use Excel workbooks. For very large cases, add `[hipo]` for HiGHS's parallel interior-point solver (x86-64 only).

## 2. Start a case

```
open-pcm new my_case
```

This copies the synthetic four-node example into `my_case`, with empty `storage.csv` and `interchange.csv`, so you can see a working case and replace it file by file. `open-pcm new my_case --empty` writes headers only.

If you prefer one spreadsheet: `open-pcm to-xlsx my_case my_case.xlsx`, edit the workbook, and pass the `.xlsx` path wherever a case is asked for. `open-pcm from-xlsx` turns a workbook back into a folder.

## 3. Fill in your system

Work in this order, since later files refer to earlier ones.

1. **`case.json`**: `base_year` (the year the peaks describe), `demand_growth` (per year), `voll_usd_mwh` (cost of unserved energy, which also caps prices), and `ref_node`.
2. **`nodes.csv`**: one row per bus, with an integer `node` id, a `name`, and `peak_MW`, the bus's peak demand in `base_year`. Add a `zone` column if you will run zonal studies.
3. **`profiles.csv`**: 8,760 hourly rows (a non-leap year). `load` is the hourly demand as a share of peak (0–1). Add one column per wind or solar shape (capacity factors 0–1), hydro inflow shapes (any non-negative numbers), and interchange prices ($/MWh).
4. **`generators.csv`**: one row per plant.
   - `thermal`: `heat_rate` (MMBtu/MWh) × `fuel_usd_mmbtu`, plus `vom`, gives its $/MWh cost.
   - `solar` and `wind`: `profile` names the capacity-factor column.
   - `hydro`: `energy_mwh_year` is the energy available in a year, and an optional `profile` gives its seasonal shape.
   - Thermal and hydro plants can have `min_mw`, their lowest output while running. It is enforced with unit commitment on, or for plants marked `must_run`; otherwise it is relaxed to zero. Any plant can have `reserve_mw` (how much reserve it can hold).
5. **`branches.csv`**: lines between buses, with `MVA` rating, reactance `x_pu` (per unit, > 0) and `loss_pct`.
6. **`storage.csv`** (optional): batteries or pumped hydro with power `mw`, energy `mwh` and round-trip `efficiency`.
7. **`interchange.csv`** (optional): imports and exports with a neighbouring system, at a fixed or hourly price.
8. **`regions.csv`** (optional): a parent for each region (for example zone → country → pool), with optional net export and import limits in MW. Results then roll up to every level.
9. **`wheeling.csv`** (optional): a $/MWh charge for power crossing between two regions (`a`, `b`, `usd_mwh`), at any level of the hierarchy.

Then check the case:

```
open-pcm check my_case
```

It lists every problem with the file and row, for example `generators.csv row 4 (Wind C): profile 'wnd' is not a column in profiles.csv`. Fix them until it prints `ok`.

## 4. Solve

```
open-pcm my_case out --year 2030                     # first week (hours 0–167)
open-pcm my_case out --year 2030 --hours 0 8759      # the whole year
open-pcm my_case out --year 2030 --hours 0 8759 --blocks 168    # the year as weekly solves (faster, less memory)
open-pcm my_case out --year 2030 --mode zonal        # one price per zone
```

`--year` grows demand from `base_year` and labels the outputs. A full nodal year of a large system is one big linear programme; use `--blocks` if it is slow or runs out of memory. Storage charge and plant commitment state carry across blocks. Add `--lookahead 24 --detail-hours 48` to daily blocks for the app’s default chronological design. Each planning window still gets its share of the hydro budget; this is not seasonal reservoir optimization.

To add a reserve requirement, put `"reserve_up_frac": 0.1` (10% of load each hour) in `case.json`.

To commit plants on and off, put `"unit_commitment": true` in `case.json`. Thermal plants then have start costs (`start_usd` or `start_usd_mw` on generators.csv) and minimum up and down times (`min_up_h`, `min_down_h`), and `min_mw` applies only while a plant is on. It is a mixed-integer solve and much slower, so use `--blocks 24` on large grids.

## 5. Read the results

`out/report_2030.html` opens in any browser. It shows the headline figures, a price chart, prices by bus, generation by plant, and line loading. The same figures are in `summary_2030.json` for scripts.

The CSV tables:

| File | Contents |
|---|---|
| `prices_hourly_YEAR.csv` | $/MWh at each bus (or zone) each hour |
| `generation_YEAR.csv` | MWh (and reserve MWh) by plant |
| `unserved_YEAR.csv` | load and unserved energy by bus |
| `flows_YEAR.csv` | forward, reverse and net MWh on each line, and its losses |
| `curtailment_YEAR.csv`, `curtailment_by_plant_YEAR.csv` | wind and solar MWh available but not generated, by plant |
| `hydro_budget_YEAR.csv` | water budget each hydro plant had, used and left unused |
| `must_take_surplus_YEAR.csv` | minimum output or fixed injection the network could not use, by bus and hour |
| `storage_YEAR.csv`, `reserve_YEAR.csv`, `interchange_YEAR.csv`, `wheeling_YEAR.csv`, `region_limits_YEAR.csv` | when those features are used |

Things to check first:

- **Unserved energy above zero** means the system cannot meet load in some hours. Prices in those hours sit at VOLL (`hours_at_voll` in the summary). Usually capacity is short, or a line limit cuts off a load.
- **A line with mean loading near 1** is congested much of the time. Look at the price difference across it.
- **Must-take surplus** means plants that must run did so when the network could not use the energy. Prices there are minus `spill_usd_mwh` (50 $/MWh unless set). Check which plants are marked `must_run`.
- **Losses** are added to demand, so load and unserved energy include them (`losses_in_demand_MWh`). To state system losses yourself, set `"losses_in_demand_pct"` in `case.json` as a percentage of demand.
- **A two-way flow warning** can only appear with `"line_losses": "branch"`. Some lines are then burning energy as false losses where prices are negative; the default setting rules it out.
- **Reserve shortfall** means plants cannot hold the reserve and serve load together.

## 6. Use the app instead

```
open-pcm gui
```

Your browser opens on the app. The whole study can be done there:

1. **Choose a model.** The left column lists the library by region. Click one to load it. To use your own data, press *Open folder or workbook…* and browse to a case folder or an `.xlsx` workbook.
2. **Make your own copy.** Library models are read-only. *Save a copy to edit* puts a copy in `~/OPEN-PCM/models`; it then appears in the library as editable.
3. **Edit.** On *Edit data*, pick a table (nodes, generators, branches, storage, interchange, regions, wheeling), change cells, add or delete rows, and press *Save table*. Settings such as `voll_usd_mwh`, `demand_growth` or `reserve_up_frac` are below the table. Each save lists any problems.
4. **Run.** On *Run & results*, pick the year, a period (first week, January, July, first quarter, whole year, or your own hours), the mode and, for long runs, blocks. Press *Run*.
5. **Read the dashboard.** It shows load, unserved energy, mean price, production cost and hours at VOLL; hourly generation by source against load; prices for any bus or zone; the price duration curve; a map of bus prices and line loading (when buses have coordinates); and tables of the most loaded lines, prices by location and plant output. *Save results* writes the CSV tables and the report to `~/OPEN-PCM/results`.

A first week of a small model solves in seconds. Europe, the Pakistan and CASA grids, MISO and PJM take minutes per week: try a week first, then use weekly blocks for a year.

## 7. From Python

```python
import open_pcm as pcm
case = pcm.Case('my_case')                       # or 'my_case.xlsx'
res = pcm.dispatch(case, 2030, range(8760), blocks=168)
res['price'].head()
pcm.summary(case, res, 2030)['production_cost_usd']
```

## Economic load shedding (optional)

By default a bus either serves its load or leaves it unserved at VOLL. Set `"shed_usd_mwh"` in `case.json` to let load be priced out of the market earlier, at that price. `"shed_frac"` (default 0.25) caps the share of each bus-hour load that can be shed this way; the rest can still be unserved at VOLL.

```json
"voll_usd_mwh": 1500,
"shed_usd_mwh": 90,
"shed_frac": 0.2
```

The shedding price must be positive and below `voll_usd_mwh`. To vary it by area, add a `shed_usd_mwh` column to `nodes.csv`: a bus's value overrides the case default, and blank cells keep it. In a zonal run each zone uses the peak-weighted price of its buses.

Use it to represent revealed-preference rationing: a utility sheds load whenever supply costs more than the revenue it actually collects, roughly `tariff × (1 − losses) × recovery`, where recovery is the share of billed revenue it expects to collect. `unserved_YEAR.csv` keeps `unserved_MWh` (now including shed energy) and adds `shed_MWh`; the hourly generation table adds a `shed` column. With the option off, results are unchanged.

**In the GUI:** open *Edit data* and find the **Economic load shedding** block under *Settings (case.json)*. Tick the box, enter the shedding price and the maximum share of load that may be shed (0–1, default 0.25), then press *Save settings*. The values are written to `shed_usd_mwh` and `shed_frac` in `case.json`, and any validation problems are shown when you save. Un-ticking the box saves `shed_usd_mwh` as null, which turns the tier off. While it is on, the results dashboard shows *Shed, MWh* and *Hours with shedding* beside *Hours at VOLL*.

## N-1 security (optional)

N-1 security keeps the network secure after the outage of one branch. It is off by default and works in nodal mode only; a zonal run raises an error.

```json
"n1": {
  "mode": "preventive",
  "contingencies": "auto",
  "monitored": "all",
  "emergency_rating": 1.0,
  "max_rounds": 6,
  "tol_mw": 1.0
}
```

`mode` is `preventive` or `corrective`. `monitored` takes `"all"` or a list of branch names. `contingencies` offers two options, or a list of branch names. Lean N-1 (`"auto"` or `"lean"`) makes the most-loaded non-radial branch at each bus a contingency, using a first solve without N-1. Full N-1 (`"all"` or `"full"`) makes every non-radial branch a contingency; it is more secure and slower, scaling with branches times monitored lines. Radial branches are never contingencies in either option. `emergency_rating` scales the monitored branch MVA limit after an outage, and `tol_mw` is the violation tolerance.

Preventive security redispatches generation ahead of any fault. Corrective security also allows storage to inject after the fault, limited by spare discharge capacity and stored energy.

Constraint generation adds only violated outage and line pairs to the model, rather than every pair at the outset, and carries those pairs across time windows. The convergence trace is returned as `n1` and the binding monitored and outage pairs as `n1_binding`.

## Limits

- Unit commitment covers thermal plants only. Status, minimum-time obligations and previous output carry between windows; optional hourly ramp limits apply. Multi-hour startup trajectories are not modeled.
- Reserves are upward and system-wide only (no zonal reserves or downward reserve).
- No capacity expansion in this package; see `open-pcm-expand`.
- Hours follow a 365-day year.

## Chronological scheduling, storage and pools

See [CHRONOLOGICAL_SCHEDULING.md](CHRONOLOGICAL_SCHEDULING.md) for daily/weekly look-ahead, simplified distant commitment, state checkpoints, ending-energy policies, asymmetric storage ratings, reserve duration and configurable area pooling.
