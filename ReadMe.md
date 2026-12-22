# 💰 Personal Finance Dashboard

A Dash-based personal finance dashboard that aggregates bank transactions, credit card statements, and stock trading data into interactive visualizations. Supports **multiple persons** and shared household expenses.

## 🚀 Quick Start

```bash
pip install -r requirements.txt
```

### First-time setup
1. Clone the repo and run `python overview_free.py` once — it will **auto-create** all missing folders and template CSV files under `InputFiles/Person_1/`
2. Follow the setup steps below to populate your data
3. Run `python degiro_IB.py` to fetch stock/trading data (requires internet)
4. Run `python overview_free.py` to launch the dashboard at http://127.0.0.1:8050

### Updating data
1. Drop new bank/card CSVs into the corresponding `InputFiles/Person_X/` folders
2. Run `degiro_IB.py` if you have new trading data
3. Run `overview_free.py` to refresh the dashboard

## 👥 Multi-Person Support

The dashboard supports multiple independent persons and a shared COMMON account:

```
InputFiles/
├── Person_1/       # First person (required)
├── Person_2/       # Second person (optional)
├── COMMON/         # Shared household expenses (optional)
└── example_data/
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

Drop CSV files into the corresponding folders under `InputFiles/Person_1/` (or Person_2, COMMON):

| Bank/Source | Folder | Format |
|---|---|---|
| Neon | `Person_1/neon/` | Yearly CSVs from the app (semicolon-separated) |
| Swisscard | `Person_1/swisscard/` | Download from web portal (comma-separated) |
| ZKB | `Person_1/ZKB/` | Export from e-banking (semicolon-separated) |
| Postfinance | `Person_1/Postfinance/` | CSV or XML from e-banking |
| Degiro | `Person_1/Degiro/` | Yearly transaction CSVs |
| Interactive Brokers | `Person_1/IB/` | Activity Statements > Year to date > CSV |
| Degiro deposits | `Person_1/Degiro_deposit/` | Account statement CSV |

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

Edit CSV files in `InputFiles/Person_1/Flags/` (empty files are auto-created). Each file contains one keyword per line (no header). A transaction is categorized if its description contains any keyword from the flag file.

| Flag file | Category | Example keywords |
|---|---|---|
| `flag_salary.csv` | salary | `salary`, `payroll` |
| `flag_restaurant.csv` | restaurant | `Pizzeria`, `Uber Eats`, `TWINT` |
| `flag_food.csv` | food | `Migros`, `Coop`, `Denner` |
| `flag_house.csv` | housing | `Sunrise`, `rent`, `electricity` |
| `flag_taxes.csv` | taxes | `Kanton Zurich`, `Steueramt` |
| `flag_transportation.csv` | transportation | `SBB`, `Lime` |
| `flag_insurance.csv` | insurance | `Sanitas`, `CSS` |
| `flag_holidays.csv` | holidays | `SNCF`, `Airbnb`, `hotel` |
| `flag_entertainment.csv` | entertainment | `Spotify`, `Netflix`, `cinema` |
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

## 📁 Repository Structure

```
├── overview_free.py          # Main dashboard (run this)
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
