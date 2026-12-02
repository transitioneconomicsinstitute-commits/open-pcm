# Conversion notes: SPP (illustrative, county level)

| item | value |
|---|---|
| nodes | 10747 |
| generators | 1585 |
| storage | 27 |
| branches | 10076 |
| peak_MW | 39204.1 |
| capacity_MW | 101913.4 |

## Assumptions

- public-data network (HIFLD lines, EIA-860 units, county load); not an ISO operational model
- plant costs are generic by technology (see US_TECH in open_pcm/convert.py), not market offers
- hourly load shape built from the atlas seasonal snapshots at 02, 08, 14 and 20 h; solar is a clear-sky shape; wind is synthetic
- 5,346 MW of mean load on boundary buses shared with another ISO, in counties with no plants here, was left out
- bus peak = atlas mean load / mean of the shape, so energy matches the atlas; bus peaks are not coincident
- 2579 line records without parameters, endpoints or in-service status were left out
- 143 islands with load tied to the nearest bus on the main grid by an unconstrained link
- batteries are 2 h and pumped hydro 10 h; hydro has a 38% annual capacity factor

- buses merged by `county`: 10747 buses became 720; 10076 lines became 1308 (parallel lines combined)
- inter-county transmission limits kept; limits inside a county dropped
