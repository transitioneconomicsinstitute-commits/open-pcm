# Conversion notes: Europe zonal (ENTSO-E, 2019)

| item | value |
|---|---|
| nodes | 90 |
| generators | 760 |
| storage | 122 |
| branches | 196 |
| peak_MW | 551013.1 |
| capacity_MW | 1061313.5 |

## Assumptions

- costs converted from EUR at 1.12 USD per EUR; fuel and carbon at 2019 annual means
- zone peaks are the 2019 hourly maxima from load_8760_2019.csv; bus coordinates are the mean of each zone's VRE sites
- thermal cost = (fuel / efficiency + CO2 x carbon price / efficiency + VOM) in the vom column
- borders are NTCs: the mean of the two directions, as a transfer limit (run in zonal mode)
