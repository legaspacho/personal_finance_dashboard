# 💰 Personal Finance Dashboard

A Dash-based personal finance dashboard that aggregates bank transactions, credit card statements, and stock trading data into interactive visualizations. Supports **multiple persons** and shared household expenses.

## 🚀 Quick Start

```bash
pip install -r requirements.txt
```

### Try it first with demo data
`python make_demo.py` builds a `demo/` folder with two years of made-up bank transactions and IB trades (VT, AAPL, MSFT, GOOGL; prices are real, from Yahoo) and opens the dashboard on it at http://127.0.0.1:8060. It never touches your own `InputFiles/` or `datasets/`, and it can run next to your own dashboard. Rerun it to rebuild the demo; delete `demo/` when you no longer need it.

### First-time setup
1. Clone the repo, install the packages (above), and run `python overview_free.py` once: it **auto-creates** all missing folders and template CSV files under `InputFiles/Person_1/`, with starter flag lists.
2. Export your bank and broker files and put them in the folders described in [Step 1](#step-1-add-your-bank-data), then fill in the [initial balances](#step-2-initialize-your-starting-balances).
3. Start the dashboard: **double-click `run.bat`** (Windows) or run `python run.py`. It runs three steps and stops at the first problem:
   1. `check_setup.py` checks the setup (missing folders or files, template values, unreadable flag files, Yahoo access) and prints a one-line fix for each problem. It changes nothing; you can also run it alone (`--offline` skips the Yahoo check).
   2. `degiro_IB.py` fetches stock prices, only if you have IB or Degiro files (about a minute, needs internet).
   3. `overview_free.py` processes the bank data and opens the dashboard at http://127.0.0.1:8050.

   Options: `--skip-prices` (use the last saved prices), `--force` (continue despite a FAIL), `--no-browser`. Set the `PORT` environment variable to use another port.

### Updating data
1. Drop new bank/card/broker files into the corresponding `InputFiles/Person_X/` folders
2. Close the running dashboard, then double-click `run.bat` again (or `python run.py --skip-prices` if there are no new trades)

### Behind a company proxy (SSL errors)
On some company networks an SSL-inspection proxy re-signs web traffic with the company's own certificate. Python does not trust it, so you get `SSL certificate problem: self signed certificate in certificate chain`: stock prices stay empty ("possibly delisted") and `pip install` fails. `check_setup.py` reports this as an SSL failure.

Fix (Windows): build a certificate bundle from Python's default list plus the certificates Windows already trusts, at `~/.certs/ca-bundle-corp.pem` (run in a Command Prompt):

```bat
py -3 -c "import os,ssl,certifi; d=os.path.expanduser('~/.certs'); os.makedirs(d,exist_ok=True); c=[open(certifi.where()).read()]+[ssl.DER_cert_to_PEM_cert(x) for s in ('ROOT','CA') for x,e,_ in ssl.enum_certificates(s) if e=='x509_asn']; open(os.path.join(d,'ca-bundle-corp.pem'),'w').write(chr(10).join(c))"
```

- `degiro_IB.py` and `check_setup.py` use this file automatically when it exists (as `CURL_CA_BUNDLE`, which yfinance reads). Certificate checks stay on.
- For pip: `py -3 -m pip install --cert %USERPROFILE%\.certs\ca-bundle-corp.pem -r requirements.txt`, or set the `PIP_CERT` environment variable to that path.
- Run the command again if prices break again after IT renews the proxy certificate.
- macOS/Linux: ask IT for the company root certificate (PEM) and append it to a copy of `certifi`'s bundle at the same path.

## 👥 Multi-Person Support

The dashboard supports multiple independent persons and a shared COMMON account:

```
InputFiles/
├── Person_1/       # First person (required)
├── Person_2/       # Second person (optional)
├── COMMON/         # Shared household expenses (optional)
└── example_data/        # Templates and starter flag lists (Flags/)
```

Each person folder has the same structure (neon/, swisscard/, ZKB/, Postfinance/, Degiro/, IB/, Flags/, Initialisation/, Exception_csv/).

- **Person_1 / Person_2** — Fully independent dashboards with their own bank data, flags, investments
- **COMMON** — Shared expenses (e.g. joint credit card). Processed like a person but split equally among all persons
- **Combined** — Sum of all persons + full COMMON

### How it works
- A **person selector** at the top of each tab lets you switch between Person_1, Person_2, or Combined
- Each person's view includes their own data **plus their share of COMMON** (amount ÷ N persons)
- Combined view shows the sum of all persons + full COMMON (not divided)
- If Person_2 or COMMON has no data, empty files are created and they don't affect other persons
- COMMON uses Person_1's categorization flags if it doesn't have its own

### Adding a new person
1. Create `InputFiles/Person_X/` with the same subfolder structure
2. Add bank CSVs, flags, and initialisation files
3. Re-run the dashboard — it auto-detects person folders

### Performance
- Multiple persons are processed in **parallel** (ThreadPoolExecutor for bank data, ProcessPoolExecutor for stock data)

## 📊 Dashboard Overview

![Dashboard overview](assets/dashboard_top.png)

The dashboard has **three tabs**:

### Tab 1: Finance Dashboard
- **Person selector** — Switch between persons or Combined view
- **Filters** — Date range (year ticks), category multi-select, spending aggregation, area chart grouping
- **KPIs** — Net worth (vs 12 months ago, incl. pillar 2a), portfolio value, saving rate YTD, income saved YTD, dividends YTD (market gain YTD, XIRR), and spend YTD for a selectable category
- **Cumulative graph** — Monthly savings, bank balance, cumulative wealth
- **Investment graph** — Portfolio value (CHF/USD), invested amount, dividends, XIRR; view selector (high level, dividends, stocks, deep finder) in the chart header
- **Spending breakdown** — Waterfall chart (with transaction counts), treemap, stacked area, category rolling averages
- **Year-over-Year comparison** — Compare any category's monthly spend across years
- **Transaction table** — Filterable list of all transactions

![KPI section](assets/KPI_section.png)
![Waterfall and treemap](assets/treemap_waterfall.png)
![Bottom dashboard](assets/bottom_dashboard.png)

### Tab 2: Investment Portfolio
- **Person selector** — Switch between persons or Combined view
- **KPIs** — Total gain, unrealised gain, realised gain, annualised XIRR (vs VT benchmark)
- **Portfolio overview** — High level, dividends breakdown, stock breakdown, deep finder
- **Portfolio details** — Allocation pie, per-stock growth, monthly returns, rolling XIRR
- **Stock price chart** — Per-stock price history with buy/sell points and average cost. Option trades are shown on the underlying's chart as the stock-equivalent trade in CHF (shares controlled × underlying price, display only); underlyings traded only through options appear as "<ticker> (options)" (prices from `datasets/<person>/option_underlyings.csv`, written by `degiro_IB.py`)
- **Holdings table** — Current positions with weights

![Portfolio high level](assets/stock_HighLevel.png)
![Stock details](assets/stock_details.png)
![Dividends details](assets/dividends_details.png)
![Deep finder - inception](assets/deep_finder_inception.png)
![Deep finder - YTD](assets/deep_finder_YTD.png)

### Tab 3: Buy vs. Rent
- Real estate purchase vs. renting & investing simulator

## 🔧 How to Set It Up

### Step 1: Add your bank data

Put the exported files into the folders under `InputFiles/Person_1/` (or `Person_2`, `COMMON`). File names do not matter unless stated, and several files per folder are fine (e.g. one per year): overlapping transactions are de-duplicated on date, amount and description. Some exports must be in a specific **language**, because the code reads their column names.

| Source | Folder | Format the code expects |
|---|---|---|
| Neon | `neon/` | CSV, `;`-separated |
| ZKB | `ZKB/` | CSV, `;`-separated, **English** e-banking |
| Swisscard | `swisscard/` | CSV, `,`-separated |
| PostFinance | `Postfinance/` | CSV, **French** (XML import is not available yet) |
| Interactive Brokers | `IB/` | Activity Statement CSV per year, named `<year>.csv` + optional NAV report |
| Degiro trades | `Degiro/` | Transactions CSV, **German** + `isin_to_ticker.csv` |
| Degiro deposits | `Degiro_deposit/` | Account statement CSV, **German** |

Details per source. The *How to export* steps follow the banks' current apps and portals (checked December 2026); menu names can change.

- **Neon**: account statement per year, e.g. `2025_account_statements.csv`. Columns used: `Date` (YYYY-MM-DD), `Amount`, `Original currency`, `Description`, `Subject`, `Category`. *How to export:* neon has no web banking: in the app, *Profile > Account statements*, pick a year and download the CSV (named like `2025_account_statements.csv`). One file per year.
- **ZKB**: columns used: `Date` (DD.MM.YYYY), `Booking text`, `Curr`, `Credit CHF`, `Debit CHF`; the file must also contain `ZKB reference`, `Payment purpose`, `Details`, `Reference number`, `Balance CHF`, `Amount details` (standard export). *How to export:* in ZKB eBanking (language set to English), open the account, go to its transactions, choose *Export* > CSV and set the period. eBanking shows the last two years of transactions, so export regularly.
- **Swisscard**: columns used: `Transaction date` (day first), `Description`, `Currency`, `Amount` (positive = spending). *How to export:* the Swisscard app itself only offers PDF; use Swisscard *Web Services* in a browser (swisscard.ch, login confirmed in the app) and download the transactions as CSV.
- **PostFinance**: CSV in French; the info lines above the table are skipped automatically. Columns used: `Date` (DD.MM.YYYY), `Texte de notification`, `Crédit en CHF`, `Débit en CHF`. If you receive TWINT payments, set `phone_number` in `Initialisation/personal_config.csv` as it appears in the TWINT descriptions. *How to export:* in PostFinance E-Finance (language set to French), open *Bewegungsübersicht / Aperçu des mouvements*, pick the account, *All movements*, set the period, then *Exporter* (CSV).
- **Interactive Brokers** (`IB/`):
  - Activity Statement per calendar year as CSV, named by year: `2024.csv`, `2025.csv`, ... (*Activity Statements > Year to date > CSV*; use a full-year period for past years). The code reads the `Trades`, `Deposits & Withdrawals` and `Cash Report` sections; the cash balance comes from the newest `<year>.csv`. Re-export the current year to update it.
  - Optional, for the daily cash and NAV history: `IB_AssetClass_<year>.csv`, a report with an `Allocation by Asset Class` section with daily `Date` (YYYYMMDD), `Cash` and `NAV`. *How to export:* in IBKR Portal, *PortfolioAnalyst > Reports*, create a custom report with the section *Allocation by Asset Class*, daily frequency, one calendar year, and download it as CSV (IB FAQ: daily NAV comes from this section).
  - Optional: `manual_stock_additions.csv` (`Date,Symbol,Quantity,Asset Category,Currency`) for positions that are missing from the statements.
- **Degiro trades** (`Degiro/`): *Transactions* export in German, one file per year is fine. Columns used: `Datum` (DD-MM-YYYY), `Produkt`, `ISIN`, `Anzahl`, `Wert`, and the currency in the 9th column. Fill `isin_to_ticker.csv` with one row per ISIN (`ISIN,Symbol`, e.g. `US0378331005,AAPL`) so the prices can be fetched from Yahoo. *How to export:* in DEGIRO (web, language German), *Inbox > Transactions*, set the period (start before your first trade), *Export* > CSV (`Transactions.csv`).
- **Degiro deposits** (`Degiro_deposit/`): *Account statement* (Kontoübersicht) in German. Rows with `Beschreibung` = `Einzahlung` / `Auszahlung` are counted as deposits / withdrawals; columns used: `Datum` (DD/MM/YYYY), `Beschreibung`, `Saldo`. DEGIRO's header is shifted by one column: the amount of each movement sits under `Saldo`, the running balance in the unnamed column after it, and the code relies on that. *How to export:* *Inbox > Account statement* (Kontoübersicht), same period, *Export* > CSV (`Account.csv`).

Run `python check_setup.py` after adding files: it reports files in the wrong format or folder.

### Step 2: Initialize your starting balances

Edit the files in `InputFiles/Person_1/Initialisation/` (templates are auto-created):

**bank_init.csv** — Your starting point:
```
Date,Amount,...,Description,...,category
01/10/2021,,,,,Start Date Dashboard,,,,,,
30/09/2021,5000,,,,salary,,salary,,no,no,salary
30/09/2021,-2000,,,,Degiro,,investment,,no,no,investment
```
- Set the `Start Date Dashboard` row to when you want tracking to begin
- Add your initial bank balance as "salary"
- Add initial investment platform balances as negative "investment" amounts

**pillar2a.csv** — Monthly employer pension contribution:
```
Date,Amount,...,Description,...,category
01/01/2022,200,,,,pillar2a,,taxes,,,,pillar2a
```
- Each row defines the monthly pillar 2a amount starting from that date
- Add a new row when the amount changes (e.g. salary raise)

**taxes_init.csv** — Tax smoothing (optional):
```
Date,Amount,...,Description,...,category
30/09/2021,-4500,,,,taxes_delete,,taxes,,,,taxes
01/10/2021,-375,,,,tax_add_manual,,taxes,,no,no,taxes
```
- Use `taxes_delete` to remove lump-sum tax payments
- Use `tax_add_manual` to add smoothed monthly amounts instead

### Step 3: Set up categorization flags

Edit CSV files in `InputFiles/Person_1/Flags/`. On first run, missing flag files are created from the starter lists in `InputFiles/example_data/Flags/` (common Swiss merchants such as Migros, Coop, SBB, Swisscom), so most transactions are categorized from day one. Each file contains one keyword per line (no header). A transaction is categorized if its description contains any keyword from the flag file (case-insensitive).

- **Regex flags**: a line starting with `re:` is a regular expression, e.g. `re:swiss\d{8}` matches `SWISS7242351329178`. Lines cannot contain commas, so write `\d{8}` rather than `\d{8,}`.
- Upper/lower case does not matter, in any flag file.
- **Subject rule**: a transaction that no keyword matched (still "others") is matched once more on its *Subject* (e.g. Neon's subject "Flight Lisbon" -> holidays via `flight`). It never overrides a category that is already set.
- **In the dashboard**: the *Data & categories* tab lists uncategorised descriptions, lets you add a keyword to a flag file in one click, shows how recent each data source is, and reloads the data without restarting.
- After each run, `InputFiles/<Person>/Exception_csv/unmatched_descriptions.csv` lists descriptions no flag matched, most frequent first: use it to grow your flag files.

| Flag file | Category | Example keywords |
|---|---|---|
| `flag_salary.csv` | salary | `salary`, `payroll` |
| `flag_restaurant.csv` | restaurant | `Pizzeria`, `Uber Eats`, `TWINT` |
| `flag_food.csv` | food | `Migros`, `Coop`, `Denner` |
| `flag_house.csv` | housing | `Sunrise`, `rent`, `electricity` |
| `flag_taxes.csv` | taxes | `Kanton Zurich`, `Steueramt` |
| `flag_transportation.csv` | transportation | `SBB`, `Lime` |
| `flag_insurance.csv` | insurance | `Sanitas`, `CSS` |
| `flag_subscriptions.csv` | subscriptions (fixed cost) | `Spotify`, `Netflix`, `Apple.com`, `Yallo` |
| `flag_holidays.csv` | holidays | `SNCF`, `Airbnb`, `hotel` |
| `flag_entertainment.csv` | entertainment | `cinema`, `Ticketcorner`, `Steam` |
| `flag_sport.csv` | sport | `Decathlon`, `ski pass` |
| `flag_health.csv` | health | `pharmacy`, `Amavita` |
| `flag_clothes.csv` | clothes | `Zara`, `H&M` |
| `flag_investments.csv` | investment | `Degiro`, `Interactive Brokers`, `Viac` |
| `flag_pillar2a.csv` | pillar2a | `pension fund` |
| `flag_other.csv` | others | `Apple`, `Amazon` |
| `flag_twint.csv` | (sub-filter) | Keywords to identify Twint transfers |
| `flag_drop_row.csv` | (delete) | Keywords for duplicate transactions to remove |
| `flag_pirates.csv` | website | Keywords for website-related costs |

⚠️ **Important**: Flags are checked as substrings, so keep them specific enough to avoid false matches (e.g. `Ooki` would match `Booking.com`).

**Description normalization**: Flag keywords with 6+ characters are also used to normalize transaction descriptions in charts (treemap, etc.). For example, if "Five Spice" is in your restaurant flags, then "Five Spice gmbh", "Five Spice AG" will all appear as "Five Spice" in visualizations. Generic words like "restaurant", "pizzeria", "gastronomie", "filiale", "korean" are excluded from this normalization.

### Step 4: Exception rules (optional)

**categorization_exceptions.csv** in `InputFiles/Person_1/Exception_csv/` — Override categorization for specific transactions:
```
description_substring,amount_min,amount_max,year_condition,year_min,year_max,month_condition,month_min,month_max,date_min,date_max,new_description,new_category,new_month,new_year,subject,category, Memo
SBB,,-700,,,,,,,,,,,,,,,Half tax annual pass
```
- Rules are matched top-to-bottom, first match wins
- Put specific rules before generic ones
- Use `&` for AND conditions on year/month ranges, `|` for OR

**manual_correction.csv** in `InputFiles/Person_1/Exception_csv/` — Delete and re-add transactions to fix dates or categories:
```
Task,year,month,day,Amount,Description,category,fix_variable
delete_row,2025,3,31,253,airbnb,holidays,variable
add_row,2025,2,1,253,airbnb,holidays,variable
```
- `delete_row` removes matching transactions (day/amount/description are optional filters)
- `add_row` inserts a new transaction
- Useful for moving refunds to match the original charge date

**personal_config.csv** in `InputFiles/Person_1/Initialisation/` — Personal settings (auto-created with placeholders):
```
key,value
phone_number,YOUR_PHONE_NUMBER
```
- `phone_number` — Your Swiss mobile number (used to parse Postfinance Twint descriptions)

**manual_stock_additions.csv** in `InputFiles/Person_1/IB/` — Manually add stock positions not captured by IB/Degiro exports:
```
Date,Symbol,Quantity,Asset Category,Currency
2024-01-15,AAPL,10,Stocks,USD
```
- Useful for corporate actions, stock splits, or positions transferred from other brokers

**Moving a transaction to another month** (`new_month` / `new_year`): the moved transaction is dated the 1st of its new month, so any day works (e.g. 31 January moved to February). The *Data & categories* tab can write such a rule for you, after a dry run of the full categorisation.

**Renaming** (`new_description`): give one transaction, or all transactions containing a text, a clearer name; date, amount and category stay. Also available in the *Data & categories* tab, with the same dry run. Only the first matching rule applies to a transaction.

## 📁 Repository Structure

```
├── run.bat / run.py          # Start here: check setup -> prices -> dashboard
├── check_setup.py            # Setup checker (read-only, one-line fixes)
├── make_demo.py              # Demo data folder (demo/) + dashboard on port 8060
├── overview_free.py          # Main dashboard
├── degiro_IB.py              # Stock data fetcher (run before dashboard)
├── main_pandas_exceptions.py # Data processing pipeline
├── buy_vs_rent.py            # Buy vs rent simulator
├── theme.py                  # Theme configuration
├── requirements.txt          # Python dependencies
├── assets/
│   └── bootstrap.css         # Custom CSS overrides
├── datasets/                 # Generated CSVs (auto-created, per-person)
│   ├── Person_1/
│   │   ├── spent_all.csv         # All transactions
│   │   ├── spent_category.csv    # Monthly category totals
│   │   ├── IB_degiro.csv         # Stock portfolio data
│   │   ├── snp500.csv            # Benchmark data
│   │   ├── IB_degiro_cash.csv    # Cash balance
│   │   └── trades_split_adjusted.csv
│   ├── Person_2/            # Same structure (if exists)
│   └── COMMON/              # Same structure (if exists)
├── InputFiles/
│   ├── Person_1/            # First person's data
│   │   ├── neon/
│   │   ├── swisscard/
│   │   ├── ZKB/
│   │   ├── Postfinance/
│   │   ├── Degiro/
│   │   ├── Degiro_deposit/
│   │   ├── IB/
│   │   ├── Flags/
│   │   ├── Initialisation/
│   │   └── Exception_csv/
│   ├── Person_2/            # Second person (optional, same structure)
│   ├── COMMON/              # Shared expenses (optional, same structure)
│   └── example_data/
└── BackupScript/             # Legacy/backup scripts
```

## 🛠 Technology

- **Python 3.11+**
- **Dash** + **Plotly** — Interactive web dashboard
- **Pandas** — Data processing
- **yfinance** — Stock market data
- **rapidfuzz** — Fuzzy description matching
- **scipy** — XIRR calculation

## 📌 Key Features

- **Multi-person support** — Independent dashboards per person with a Combined view
- **Shared expenses (COMMON)** — Joint account expenses split equally among persons
- **Multi-bank support** — Neon, Swisscard, ZKB, Postfinance
- **Stock portfolio tracking** — Degiro + Interactive Brokers with FX conversion (per-person)
- **XIRR calculation** — True annualized investment return including FX impact
- **Automatic categorization** — Flag-based keyword matching with exception overrides
- **Description normalization** — Flag keywords used as canonical names in charts (treemap, etc.)
- **Year-over-Year comparison** — Compare spending patterns across years
- **Saving rate KPI** — Track what percentage of income you're saving
- **Color-coded KPIs** — Green/red indicators vs last year/month
- **Auto gap-day detection** — Automatically excludes bank holidays from stock data
- **Manual corrections** — CSV-based system to fix transaction dates and categories
- **Parallel processing** — Multiple persons processed concurrently for faster startup
- **Auto-setup** — Creates all required folders and template files on first run
