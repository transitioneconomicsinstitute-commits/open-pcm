# Conversion notes: SAPP zonal (Southern Africa)

| item | value |
|---|---|
| nodes | 20 |
| generators | 65 |
| storage | 3 |
| branches | 29 |
| peak_MW | 46143.7 |
| capacity_MW | 72201.6 |

## Assumptions

- generator costs converted from ZAR/MWh at 18 ZAR per USD
- 2024 time series with 29 February removed
- South African zones follow the 2024 national demand less embedded renewables, split by load_share; other countries follow the shared shape at their peak
- links are transfer limits; reactance 0.05 pu on every link (run zonal mode for a transport model)
