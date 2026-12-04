# Chronological scheduling validation — 3 December 2026

Built on Open PCM PR #5 head `afbeaba4e89cdf3dd2124019f84a7edf14048bf9`.

## Regression checks

119 tests pass locally, including:

- Minimum on/off obligations and ramps across daily boundaries; startup cost at
  the first actual transition; zero-commit plant handling.
- Exact retained-boundary checkpoints and a two-process CLI resume round-trip.
- Storage look-ahead in nodal, zonal and combined modes; target ending charge;
  asymmetric efficiencies/power, standing losses and availability.
- No retained simultaneous charging/discharging under negative prices; reserve
  duration and initial-energy availability (no credit for energy not yet charged).
- No extra generation, congestion hours or wheeling charges from discarded
  look-ahead; no repeated use of future hydro allocations.
- Pool grouping with physical congestion, loss-adjusted exchange and wheeling;
  high tariffs suppress uneconomic trade. Combined clearing redispatches actual
  generation instead of treating residual slack trades as feasible supply.
- Saved pool/window settings, full-detail overrides, and truthful time-limit
  status after the fixed-integer price solve.

Python and browser JavaScript syntax checks and diff checks pass.

## Browser workflow

The local app completed a 24-hour combined zonal–nodal run with weekly
look-ahead, commitment enabled, two source areas assigned to one custom pool,
and saving disabled. The result displayed the pool totals and nodal price
choices. No browser console errors were recorded. The deliberately capacity-
short synthetic example retained its actual unserved energy; this was not
converted to a fictitious trade.

## Small-model timing check

macOS ARM64, Python 3.14, HiGHS 1.16.0. Command:

```
python scripts/benchmark_chronology.py open_pcm/library/west_africa/liberia_nodal --battery-mw 10 --hours 168
```

All designs retain the same 168 hours, advance daily, use commitment, and include
an explicitly synthetic 10 MW / 40 MWh battery.

| Design | Additional look-ahead | Integer detail | Seconds | Retained production cost | Unserved MWh |
|---|---:|---:|---:|---:|---:|
| Daily | 24 h | 48 h | 1.815 | $407,280.72 | 0 |
| Weekly full | 168 h | Full window | 11.118 | $407,280.72 | 0 |
| Weekly fast | 168 h | First 48 h | 7.772 | $407,280.72 | 0 |

The fast weekly option was about 1.43 times faster on this small case; daily
look-ahead was fastest. This is not a large-network performance guarantee.
The battery remained idle in this particular source case; active storage
behavior is covered by the synthetic regression cases. Plant start counts
varied because the source case has zero startup costs and several equally
priced schedules. This benchmark is not calibration of operational starts or
forecast accuracy. The simplified distant integer tail remains optional.

## Boundaries of the implementation

The model keeps the existing 8,760-hour source year. It does not silently roll
look-ahead into a different year. Hydro uses allocated energy budgets per
decision period, not seasonal reservoir optimization. Commercial pooling does
not merge separate case files or supply a missing WECC dataset: it groups the
area labels present in the loaded physical network. The combined-mode
imbalance table now reports final physical shortfall, rather than the old
independent-zone slack penalty; consumers should review the documented schema
semantics. See CHRONOLOGICAL_SCHEDULING.md for configuration and limits.
