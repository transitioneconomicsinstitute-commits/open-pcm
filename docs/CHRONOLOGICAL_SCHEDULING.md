# Chronological commitment, storage and market pools

The app defaults to a 24-hour decision period, 24 additional hours of look-ahead,
and 48 hours of exact near-term decisions. Existing Python/CLI calls keep their
single-window defaults unless a look-ahead or decision block is requested.

## Choosing a window

```
# Daily decisions, one additional day of foresight
open-pcm run my_case out --year 2030 --hours 0 8759 --blocks 24 --lookahead 24 --detail-hours 48

# Daily decisions, one additional week, with a simplified distant tail
open-pcm run my_case out --year 2030 --hours 0 8759 --blocks 24 --lookahead 168 --detail-hours 48

# Weekly decisions, another full week ahead, with exact integer decisions throughout
open-pcm run my_case out --year 2030 --hours 0 8759 --blocks 168 --lookahead 168
```

A 24-hour decision period plus 168-hour look-ahead solves 192 hours. Only the
first 24 enter reports, costs and exports. The next solve starts with the plant
and storage state at hour 24, not hour 192. Look-ahead can extend past the requested
reporting period, but stops at the end of the available 8,760-hour source year;
it never silently wraps weather back to January. Hydro is an allocated energy-budget model: retained hours have their own budget cap, so overlapping look-ahead cannot repeatedly spend a future week’s allocation. Seasonal reservoir borrowing remains outside this formulation.

`detail_hours` must cover the longest retained decision block. It keeps binary
plant status and battery charge/discharge direction for that many near-term
hours. More distant decisions are continuous relaxations, while hourly load,
energy balances, storage capacity, transmission, losses, wheeling and reserve
constraints remain. Omit it for exact integer decisions throughout the window.
The simplified tail is an approximation: compare it with full-detail solves on
representative periods before relying on it. It is not temporal aggregation.

Case settings: `decision_hours`, `lookahead_hours`, `detail_hours`,
`storage_terminal_policy`. Python arguments override the corresponding settings.
`blocks` remains the retained decision period, with its existing sequence form
supported. Windows carrying storage or unit commitment are sequential, not
independent parallel days.

## Plant state and ramps

Thermal generator fields in `generators.csv`:

- `initial_on`: 0 or 1; default off.
- `initial_state_hours`: consecutive hours already on/off before the run. If
  omitted, no outstanding minimum-time obligation is assumed.
- `initial_mw`: previous output; default minimum output when initially on, zero
  when off.
- `ramp_up_mw`, `ramp_down_mw`: optional hourly output change limits while
  operating. Startup/shutdown can move up to rated capacity; multi-hour startup
  trajectories and temperature-dependent startup costs are not modeled.
- Existing `min_up_h`, `min_down_h`, `start_usd` / `start_usd_mw`, and `min_mw`
  continue to apply. `commit=0` excludes a plant from binary commitment.

Every retained boundary carries on/off status, consecutive hours in that state
and previous MW output. Remaining minimum-up/down obligations cross boundaries.
The first hour has a real transition from the initial state, so starting an
initially off plant incurs a startup cost.

`result['meta']['final_state']` is a JSON-compatible checkpoint. Resume the same
case and year with `dispatch(..., initial_state=checkpoint)`, or pass a saved
`meta.json` to `--initial-state FILE`. The requested first hour must match the
checkpoint's `next_hour`; asset names must match the case. Retain the same
operating assumptions when resuming. Checkpoints do not bridge a source-year
boundary automatically.

## Storage

Basic `mw`, `mwh`, `initial_mwh`, `efficiency` and `vom` remain supported.
`efficiency` retains its previous convention: the fraction of charging energy
stored, with discharge efficiency one. Optional fields:

| Field | Meaning |
|---|---|
| `charge_mw`, `discharge_mw` | Separate power ratings, default `mw` |
| `charge_efficiency`, `discharge_efficiency` | Separate efficiencies; override the legacy convention |
| `min_mwh` | Minimum stored energy, default zero |
| `availability_profile` | Column in profiles.csv, values 0–1, limiting both power ratings |
| `standing_loss_per_h` | Fraction of stored energy lost each hour, default zero |
| `cycle_cost_usd_mwh` | Cost per MWh of equivalent throughput: half the charge-plus-discharge MWh |
| `terminal_mwh` | Target for the end of each planning window |
| `terminal_value_usd_mwh` | Value of final stored energy in the planning objective |

Near-term charging and discharging are mutually exclusive, including at
negative prices. State of charge, standing losses and operating costs carry
through actual retained hours. Physical aging/capacity fade is not inferred
from throughput cost; update the asset inputs for different study years.

Storage terminal policies:

- `initial` (rolling default): end each planning window with at least
  `terminal_mwh`, falling back to the asset's original `initial_mwh`.
- `target`: the same lower-bound target, explicitly selected.
- `value`: assign the supplied final stored-energy value. The value is a
  planning signal, not revenue reported as earned in retained hours.
- `free`: no ending target/value. Appropriate only when ending-energy depletion
  is intentional. This is the backward-compatible non-rolling default.

The ending target may make a genuinely impossible replenishment schedule
infeasible. It is not silently relaxed. For seasonal storage, provide a
longer-term target or energy value; a one-week horizon alone cannot optimize
seasonal operation.

Upward storage reserve accounts for available discharge headroom, charging
reduction, efficiency, the energy available at the start of the hour and
`reserve_duration_h` (default one). It cannot rely on energy that would only be
charged later in the activation hour. Reserve duration assumes the current
baseline power persists for that duration; this is not a stochastic activation
simulation. Reserve remains system-wide.

## Regional pools and trade

Group areas with a `market_pools` object in case.json and choose the source area
column using `pool_area_column` (default `zone`):

```json
{
  "pool_area_column": "balancing_area",
  "market_pools": {
    "Example Northwest A": "Northwest pool",
    "Example Northwest B": "Northwest pool",
    "Example Southwest A": "Southwest pool"
  }
}
```

These are illustrative area names, not a shipped WECC network. Use actual
labels in the loaded case. Unassigned areas remain separate. The app provides
an area-column selector and pool-name inputs. On an editable copy, **Save scheduling and pool setup** persists the grouping and window choices; packaged cases remain read-only. CLI also accepts `--pools FILE`
and `--pool-area-column COLUMN`.

- **Nodal:** clear all connected pools together over the physical network;
  grouping changes reporting, not physical line limits or existing tariffs.
- **Zonal:** use one market bus per configured pool. As with any zonal solve,
  internal lines are aggregated away. This is an explicit modeling choice.
- **Zonal–nodal:** clear the pooled market schedule, then re-clear the entire
  connected nodal network with generation, commitment, storage, reserves,
  interchange, losses, region limits and wheeling active. Final physical
  commitments/storage states are the ones carried forward. Market-stage states
  are advisory and are discarded.

Independent local pool schedules are not locked before trading only their
remaining imbalances. Such a rule can prevent economic redispatch and can trade
slack without identifying feasible generation to supply it. The connected
re-clear can change generation and storage schedules while respecting the
physical network. `wheeling.csv` remains the authority for charges: merely
renaming or combining a pool does not waive them.

`pool_positions_YEAR.csv` contains hourly pool balances, including charge,
discharge, external interchange, unserved energy, internal losses and net
exports. Positive net exports leave the pool. Losses are carried in demand, half
at each end of a line, and are shown as internal losses of the pool they fall in. Summary/dashboard pool tables aggregate retained hours.

Combined-mode outputs retain scheduled zonal prices/flows and add
`schedule_adjustments_YEAR.csv`. `net_position` contains final physical net
positions; `balancing_flows` compares scheduled ties with physically cleared
ties. The compatibility `imbalance` table now describes actual final shortfall
and must-take surplus (`spill_MW`), with up/down net-position adjustments. Its penalty is actual
unserved/surplus cost, not an artificial penalty for departing from a physically
impossible market schedule. This changes the old combined-mode slack semantics.

## Validation and performance

Run `python -m pytest -q`. Boundary tests cover minimum times, first-hour startup
cost, ramps, checkpoints, storage look-ahead, ending targets, negative prices,
reserve energy, efficiencies/losses, availability, retained-cost accounting,
custom pools, wheeling and connected market re-clearing.

`scripts/benchmark_chronology.py CASE --hours 168 --battery-mw 10` compares
short and weekly look-ahead with full or simplified distant commitment. The
optional benchmark battery is explicitly synthetic. Timings depend on hardware,
case size, operating assumptions and solver tolerances. These comparisons test
scheduling sensitivity; they do not measure forecast accuracy or validate the
underlying regional datasets.
