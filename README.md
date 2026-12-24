# Livestock prices

Public price data behind [showmelivestock.com](https://showmelivestock.com).

- `data.json`: Missouri and neighboring-state livestock prices, taken from USDA Market News reports, plus livestock headlines.
- `update_prices.py`: reads the USDA reports and rewrites `data.json`. A report that cannot be read keeps its earlier numbers and its earlier date.
- `.github/workflows/prices.yml`: runs the script six times a day.

- `farm.json`: public fuel prices, drought percentages and USDA's price outlook, sent from the owner's computer because those sites do not answer GitHub.

The slaughter lamb outlook is entered by hand and carries its own date.
This project is independent and is not run by USDA or the State of Missouri.
