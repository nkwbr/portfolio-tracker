# 📊 Portfolio Tracker

A local, multi-currency investment portfolio tracker built in Python.
No cloud. No account. No subscription.

---

## Features

- **Securities** — open positions with purchase history, weighted average
  cost, live valuation, P&L and weight per position
- **Crypto positions** — same logic
- **Staking rewards** — enter the quantity received: it adds to the position at
  zero cost, so its value shows up in the P&L
- **Dividends** — net amounts received on Securities, converted at the
  payment-date rate, with their own total kept apart from the P&L
- **Position archiving** — fully sold positions can be archived: they leave
  the active views and the dashboard aggregates, stop being price-synced and
  are frozen against edits, while their sales history stays intact and
  exportable. Reversible at any time
- **Multi-currency** — EUR, USD, CHF, GBP, JPY, HKD and CNY supported;
  all values consolidated into a chosen reporting currency
- **Live price sync** — stock prices via Yahoo Finance (also used for daily
  FX rates); crypto prices via CoinGecko public API — all free, no API key
  required; one-click Sync all covers prices and FX in one shot
- **Sales tracking** — realized P&L for both Securities and Crypto disposals,
  with an average cost that follows buys and sales in date order, and historical FX rates at transaction date (Frankfurter / ECB)
- **Dashboard** — four consolidated KPIs (invested, valuation, P&L and P&L %,
  mirrored in the Securities and Cryptos tabs), pie charts by asset class /
  broker / position, annual trend chart and year-over-year snapshot
  (Securities + Cryptos + Total), plus consistency banners flagging missing
  FX rates, negative stock and uncomputable cost basis
- **Portfolio history** — manual annual snapshots with Dec 31 FX rates
  (Frankfurter / ECB); fixed columns Securities + Cryptos; sortable by year
- **Fully configurable** — brokers and asset classes defined freely
  in Options
- **Three interface themes** — Terminal Pro, Private Bank and Bold Modern,
  switchable in Options
- **CSV export** — timestamped ZIP with 7 CSV files (positions, sales,
  dividends, history and consolidated summary); computed P&L columns included;
  no external dependency

---

## Privacy & APIs

All personal financial data is stored locally in `portfolio_data.json`
and never leaves the machine.

External API calls are made only on explicit user request (🔄 button) —
no automatic background calls, no telemetry.

All external APIs are free, require no account and no subscription:

| API | Purpose | Key required |
|-----|---------|--------------|
| Yahoo Finance (`yfinance`) | Live stock prices and daily FX rates | No |
| CoinGecko public API | Live crypto prices | No |
| Frankfurter (ECB) | Historical FX rates — purchase lots, sales and dividends (transaction date) + History snapshots (Dec 31) — from 1999-01-04 | No |

---

## Screenshots

![Dashboard](assets/dashboard.png)

![Securities](assets/securities.png)

![Sales](assets/sales.png)

![Dividends](assets/dividends.png)

![Cryptos](assets/cryptos.png)

![Options](assets/options.png)

---

## Quick start

### Linux / macOS

```bash
git clone https://github.com/nkwbr/portfolio-tracker.git
cd portfolio-tracker
python3 -m venv venv
source venv/bin/activate
pip install yfinance
python3 portfolio_tracker.py
```

For later runs, skip the install — just reactivate the environment and launch:

```bash
source venv/bin/activate && python3 portfolio_tracker.py
```

### Windows

```cmd
git clone https://github.com/nkwbr/portfolio-tracker.git
cd portfolio-tracker
python -m venv venv
venv\Scripts\activate
pip install yfinance
python portfolio_tracker.py
```

For later runs, skip the install — just reactivate the environment and launch:

```cmd
venv\Scripts\activate && python portfolio_tracker.py
```

Then the browser opens at `http://localhost:8080`.

Full user documentation available in-app at `http://localhost:8080/docs`.

---

## Data storage

All data is saved in `portfolio_data.json` in the project folder.
This file is generated at first launch and stays on the local machine only.
It can be backed up (Export JSON) or exported as CSV from the Options tab.

If the file exists but cannot be read, the app says so and saves nothing until
it is repaired or a backup is restored with Import JSON. The unreadable file is
kept as `portfolio_data.unreadable-<date>.json`.

---

## Tests

The calculations are covered by automated tests, run on fictitious data only:

```bash
python3 -m unittest discover -s tests
```

Node.js is needed for the tests only, not to run the app.

---

## License

MIT
