# Livestock prices

Public price data behind [showmelivestock.com](https://showmelivestock.com).

- `data.json`: Missouri and neighboring-state livestock prices, taken from USDA Market News reports, plus livestock headlines.
- `update_prices.py`: reads the USDA reports and rewrites `data.json`. A report that cannot be read keeps its earlier numbers and its earlier date.
- `.github/workflows/prices.yml`: runs the script six times a day.

Futures, hay, corn, feeder pig, fuel and USDA outlook figures are entered by hand and carry their own dates.
This project is independent and is not run by USDA or the State of Missouri.
