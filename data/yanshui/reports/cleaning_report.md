# Cleaning report

Made by `clean_datasets.py`. Raw files were only read. Nothing was filled in or deleted:
doubtful values are kept, flagged and left out of the analysis.

## Before and after

| Dataset | Raw files | Rows in raw files | Rows for the basin | Usable values | Missing | Flagged |
|---|---|---|---|---|---|---|
| Rainfall | 1 | 83460 | 9360 | 9360 | 0 | 0 |
| River discharge | 22 | 8035 | 8035 | 7857 | 175 | 3 |
| Temperature | 1 | 83460 | 9360 | 9360 | 0 | 0 |
| River water level | 23 | 8400 | 8400 | 8180 | 220 | 0 |
| Suspended solids | 23 | 666 | 666 | 655 | 0 | 11 |
| Groundwater quality | 1 | 9509 | 485 | 6113 | 222 | 322 |
| Population maps | 10 | 10 | 10 | 10 | 0 | 0 |
| Census 2020 | 1 | 37 | 16 | 16 | 0 | 0 |
| Land use | 5 | 1840 | 80 | 80 | 0 | 0 |
| Flood reports | 1 | 8838 | 627 | 543 | 0 | 0 |

## Every change and check

| Dataset | What was found | Count | What was done | Why |
|---|---|---|---|---|
| Rainfall | Grid points outside the basin | 74100 | Not loaded | Only the points inside the official basin outline describe this river. |
| River discharge | Days marked '*' in the yearbook | 175 | Kept as missing | The gauge was not working. Filling the gap would invent data. |
| River discharge | Days the yearbook's notes call faulty | 3 | Flagged suspect, still used in the averages | The yearbook prints a value and uses it in its own averages. |
| Temperature | Grid points outside the basin | 74100 | Not loaded | Only the 12 points inside the official basin outline describe this river. |
| River water level | Days marked '*' in the yearbook | 220 | Kept as missing | The gauge was not working. Filling the gap would invent data. |
| River water level | Printed 10-day and monthly figures compared | 1047 | All matched our numbers | Proves the PDF tables were read correctly. |
| Suspended solids | Concentration printed as 0.00 | 11 | Flagged suspect | Zero is printed even during large floods, so it means 'not measured', not clean water. |
| Suspended solids | Printed load does not fit discharge x concentration | 0 | Flagged suspect | load = discharge x concentration x 0.0864, so a misfit means a misprint. |
| Groundwater quality | Samples from wells outside the basin | 9024 | Not loaded | The file covers all of Taiwan. |
| Groundwater quality | Missing-value code -999999 | 222 | Changed to missing | The source uses this number to mean 'not measured'. |
| Groundwater quality | Negative concentration | 3 | Flagged impossible | A concentration cannot be below zero. |
| Groundwater quality | Conductivity given in mS/cm instead of uS/cm | 2 | Multiplied by 1,000 | After converting, it agrees with the dissolved salts. |
| Groundwater quality | Conductivity stuck at the meter's limit (20,000) | 19 | Flagged suspect | The real value is higher than the meter could show. |
| Groundwater quality | Sodium and potassium look swapped | 14 | Flagged suspect | Potassium is far above sodium, which natural groundwater does not show. All 7 samples from 2024 look this way. |
| Groundwater quality | Dissolved salts too low for the conductivity | 202 | Flagged suspect | Probably a different unit (meq/L), mostly in 2001. The true unit cannot be proved, so the values are not converted. |
| Groundwater quality | Conductivity too low for the dissolved salts | 13 | Flagged suspect | The salts would conduct at least twice as much electricity. |
| Groundwater quality | Ammonia and nitrate look swapped in 2006 and 2018 | 63 | Flagged suspect | In 2006, 10 of 11 comparable wells match their own other years only if the two columns are exchanged; in 2018, 6 of 12 do. |
| Groundwater quality | Arsenic above 10 mg/L | 8 | Flagged suspect | Other years are near 0.1 mg/L, so these are probably in micrograms. |
| Census 2020 | Wide spaces around or inside district names | 37 | Removed | Otherwise 東區, 南區 and 北區 would not match the other files. |
| Land use | Class names changed between surveys | 5 | Grouped into 9 main classes | Only the main classes can be compared across surveys. |
| Land use | Figures are for whole districts, not the basin | 16 | Scaled by the share of each district inside the basin | This assumes land use is spread evenly in a district, so results are estimates. |
| Flood reports | Places outside the basin | 8211 | Not counted | The file covers all of Taiwan. |
| Flood reports | Same place, year and source listed again | 84 | Counted once | We count flooded places, not the number of messages about them. |

## Not loaded, and why

- Groundwater level statistics (2 files): the wells use different codes from the well list, so we cannot tell which are inside the basin.
- ESA WorldCover 2020 and 2021: the maker used a different method each year and warns against comparing them. The built-up maps cover 1975-2020 instead.
- Elevation maps (2 files): not a time series. Used for the map and the land-height result.
- County population (NDC): whole counties only, so it says nothing about the basin.
- Rainfall and temperature index files: lists of download links, not measurements.
- Station lists, river lines and district outlines: used for locations, not as measurements.
