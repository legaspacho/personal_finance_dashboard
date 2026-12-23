# -*- coding: utf-8 -*-
"""
Created on Mon Sep 23 18:08:49 2024

@author: legaspacho
"""
import time
import holidays
import csv
import datetime
from dateutil.relativedelta import relativedelta
import pandas as pd
from datetime import datetime
import numpy as np
import os
# Company SSL-inspection proxy re-signs Yahoo traffic; curl_cffi (used by yfinance) needs a bundle
# with the company root CA (certifi + company root CA + proxy cert), created at ~/.certs/ca-bundle-corp.pem.
_corp_ca = os.path.join(os.path.expanduser("~"), ".certs", "ca-bundle-corp.pem")
if os.path.exists(_corp_ca):
    os.environ.setdefault("CURL_CA_BUNDLE", _corp_ca)
import yfinance as yf
from datetime import timedelta

#%% Reading all the csv files from Interactive brokers
cwd = os.getcwd()

# Ensure project folders and template files exist (also done by main_pandas_exceptions)
from main_pandas_exceptions import ensure_project_structure, detect_persons
ensure_project_structure(cwd)

# _input_base points to the current person's input folder (reassigned per person)
_input_base = os.path.join(cwd, "InputFiles", "Person_1")
# _output_base points to the current person's dataset output folder
_output_base = os.path.join(cwd, "datasets")

manual_date_correction = ['2024-10-07','2025-04-21']

def read_csv_with_identifier(filepath, identifier):
    relevant_rows = []
    header = None
    header_found = False

    # Open the file and read it using the csv reader
    with open(filepath, 'r') as file:
        reader = csv.reader(file)
        for row in reader:
            # Check if the first column matches the identifier
            if row[0] == identifier:
                # If header is not found yet, treat this row as the header
                if not header_found:
                    header = row
                    header_found = True
                relevant_rows.append(row)

    if header_found:
        df = pd.DataFrame(relevant_rows[1:], columns=header)
    else:
        return pd.DataFrame()
    if "Header" in df.columns:
        df = df[df["Header"] == "Data"].copy()

    if df.empty:
        print(f"No data found matching 'Header == Data' for identifier '{identifier}'.")
        return pd.DataFrame()

    return df



def get_exchange_rates(base_currency, target_currency='CHF', start_date='2021-01-01',
                       max_backdays=5, verbose=False):
    """
    Fetch historical exchange rates base_currency -> target_currency as 'Rate'.
    If history(start=...) returns empty, step start_date back one day at a time
    up to max_backdays and retry. If still empty, try period='5d' as a final fallback.

    Returns DataFrame indexed by Date (date objects) with column 'Rate'.
    """
    # Normalize currencies and basic checks
    base_currency = str(base_currency).upper()
    target_currency = str(target_currency).upper()
    if base_currency == target_currency:
        # trivial rate = 1.0 for the requested date range: try to return a small series
        today = pd.Timestamp.today().normalize().date()
        return pd.DataFrame({"Rate": [1.0]}, index=pd.Index([today], name="Date"))

    currency_pair = f"{base_currency}{target_currency}=X"
    ticker = yf.Ticker(currency_pair)

    # Normalize start_date to a pandas Timestamp (date only)
    start_ts = pd.to_datetime(start_date)
    # If the provided start is in the future, set it to today
    today_ts = pd.Timestamp.today().normalize()
    if start_ts > today_ts:
        if verbose:
            print(f"start_date {start_ts.date()} is in the future — using today {today_ts.date()} as starting point")
        start_ts = today_ts

    # Try the initial start and then step back one day at a time
    exchange_df = pd.DataFrame()
    attempts = 0
    current_start = start_ts

    while attempts <= max_backdays:
        if verbose:
            print(f"Attempt {attempts+1}: requesting history(start={current_start.date()}) for {currency_pair}")
        try:
            exchange_df = ticker.history(start=current_start.strftime("%Y-%m-%d"), interval="1d")
        except Exception as e:
            if verbose:
                print(f"history call raised: {e}")
            exchange_df = pd.DataFrame()

        if not exchange_df.empty:
            if verbose:
                print(f"Got data on attempt {attempts+1} starting {current_start.date()}")
            break

        # step back one calendar day and retry
        current_start = current_start - timedelta(days=1)
        attempts += 1

    # Final fallback: try recent period if still empty
    if exchange_df.empty:
        if verbose:
            print(f"No data after {attempts} back-steps — trying period='5d' fallback for {currency_pair}")
        try:
            exchange_df = ticker.history(period="5d", interval="1d")
        except Exception as e:
            if verbose:
                print(f"period fallback raised: {e}")
            exchange_df = pd.DataFrame()

    # If still empty, return empty DataFrame
    if exchange_df.empty:
        if verbose:
            print(f"⚠️ No FX data available for {currency_pair}")
        return exchange_df

    # Normalize and return
    if "Close" not in exchange_df.columns and "close" in exchange_df.columns:
        exchange_df.rename(columns={"close": "Close"}, inplace=True)

    result = exchange_df[["Close"]].copy()
    result.rename(columns={"Close": "Rate"}, inplace=True)
    # make index plain date objects and name it 'Date'
    result.index = pd.to_datetime(result.index).date
    result.index.name = "Date"
    return result


def parse_option_symbol(option_str):
    """
    Parse an option string like 'GOOG 16JAN26 150 C' into components.
    """
    parts = option_str.strip().split()
    if len(parts) != 4:
        raise ValueError(f"Invalid option format: {option_str}")

    underlying, date_str, strike, opt_type = parts
    expiry = datetime.strptime(date_str, "%d%b%y").strftime("%Y-%m-%d")

    return {
        "Underlying": underlying.upper(),
        "Expiry": expiry,
        "Strike": float(strike),
        "Type": opt_type.upper(),
    }
def get_option_info(option_str, start_date, get_exchange_rates):
    parsed = parse_option_symbol(option_str)
    underlying = parsed["Underlying"]
    expiry = parsed["Expiry"]
    strike = parsed["Strike"]
    call_put = parsed["Type"]

    ticker = yf.Ticker(underlying)

    try:
        info = ticker.info
        currency = info.get("currency", "USD")
    except Exception:
        currency = "USD"

    try:
        chain = ticker.option_chain(expiry)
    except Exception as e:
        print(f"Could not fetch option chain for {underlying} {expiry}: {e}")
        return None

    df = chain.calls if call_put.upper() == "C" else chain.puts
    row = df[df["strike"] == strike]
    if row.empty:
        print(f"Option not found for {option_str}")
        return None

    today = datetime.now().strftime("%Y-%m-%d")
    latest_close = row["lastPrice"].values[0]
    date_retrieved = pd.to_datetime(today)

    if currency != "CHF":
        exchange_df = get_exchange_rates(currency, "CHF", date_retrieved)
        if not exchange_df.empty:
            rate = exchange_df["Rate"].iloc[-1]
        else:
            rate = 1.0
    else:
        rate = 1.0

    close_chf = latest_close * rate

    start_date_dt = pd.to_datetime(start_date)
    end_date_dt = pd.to_datetime(today)
    date_range = pd.date_range(start=start_date_dt, end=end_date_dt, freq="B")
    date_range = date_range.strftime("%Y-%m-%d")

    df_data = pd.DataFrame({
        "Date": date_range,
        "Symbol": option_str,
        "Currency": currency,
        "Close": latest_close,
        "Close_CHF": close_chf,
        "Close_CHF_constant": close_chf,   # same value now, can adjust later if needed
        "Dividends": 0.0,
        "Rate" : 1.0,
        "Volume" : 1.0,
        "Currency" : 'USD',
        "Capital Gains": 0.0,
        "Dividends_CHF": 0.0,
        "Stock Splits": 0.0,
        'Open': 0.0,
        'High': 0.0,
        'Low': 0.0,
    })

    df_data = df_data.ffill().bfill()
    df_data = df_data[['Date', 'Open', 'High', 'Low', 'Close', 'Volume', 'Dividends',
       'Stock Splits', 'Capital Gains', 'Symbol', 'Rate', 'Close_CHF',
       'Close_CHF_constant', 'Dividends_CHF', 'Currency']]
    #df_data = df_data[["Date", "Dividends_CHF", "Symbol", "Close_CHF", "Stock Splits", "Close_CHF_constant"]]

    return df_data

def get_daily_OpenClose(symbols, start_date, exception_lst, df_symbol_currency):
    data_frames = []
    data_options = []
    for symbol in symbols:
        if symbol not in exception_lst:
            ticker = yf.Ticker(symbol)
            try:
                df = ticker.history(start=start_date, interval="1d")
                df.index = df.index.date  # Convert index to date only
                df['Symbol'] = symbol
                # Assume the ticker's currency is the same as its stock market currency
                market_currency = df_symbol_currency[df_symbol_currency["Symbol"]==symbol]["Currency"].iloc[0]

                if market_currency != 'CHF':
                    # Get exchange rates from market currency to USD
                    exchange_df = get_exchange_rates(market_currency, 'CHF', start_date)
                    if not exchange_df.empty:
                        # Merge stock data with exchange rates
                        df = df.join(exchange_df, how='right')
                        
                        df.dropna(inplace=True)
                        df['Open'] = df['Open'] * df['Rate']
                        df['High'] = df['High'] * df['Rate']
                        df['Low'] = df['Low'] * df['Rate']
                        df['Close_CHF'] = df['Close'] * df['Rate']
                        df['Close_CHF_constant'] = df['Close'] * df['Rate'].iloc[0]
                        df['Dividends_CHF'] = df['Dividends'] * df['Rate']
                        df['Currency'] = market_currency
                    else:
                        df['Currency'] = market_currency
                else:
                    # Already quoted in CHF: no conversion needed. Name the index "Date"
                    # like the FX-joined branch, otherwise the rows lose their date later.
                    df.index.name = 'Date'
                    df['Close_CHF'] = df['Close']
                    df['Close_CHF_constant'] = df['Close']
                    df['Dividends_CHF'] = df['Dividends']
                    df['Currency'] = 'CHF'
                if df is not None:
                    data_frames.append(df)
            except Exception as e:
                
                parts = symbol.strip().split()
                is_option = len(parts) == 4 and parts[3].upper() in ["C", "P"]
                if is_option:
                    try:
                        df_option = get_option_info(symbol, start_date, get_exchange_rates)
                        if df_option is not None:
                            data_options.append(df_option)
                    except Exception as e:
                        print(f"Error fetching option data for {symbol}: {e}")

    if not data_frames:
        combined_df = pd.DataFrame(columns=["Date","Dividends_CHF","Symbol","Close_CHF","Stock Splits","Close_CHF_constant"])
    else:
        combined_df = pd.concat(data_frames)
        combined_df.reset_index(inplace=True)

    if data_options:
        data_options_df = pd.concat(data_options)
        data_options_df.reset_index(inplace=True, drop=True)
    else:
        data_options_df = pd.DataFrame(columns=["Date","Dividends_CHF","Symbol","Close_CHF","Stock Splits","Close_CHF_constant"])

    df_all = pd.concat([combined_df, data_options_df], ignore_index=True)
    df_all = df_all[["Date","Dividends_CHF","Symbol","Close_CHF", "Stock Splits", 'Close_CHF_constant']].copy()
    df_all['Date'] = pd.to_datetime(df_all['Date'], format='%Y-%m-%d')
    df_all = df_all.dropna(subset=["Date"]).copy()
    #df_all.to_csv(r'datasets\tests_options.csv',index=False)
    return df_all

def get_daily_stock_data(symbols, start_date, exception_lst):
    data_frames = []

    for symbol in symbols:
        if symbol not in exception_lst:
            ticker = yf.Ticker(symbol)
            df = ticker.history(start=start_date, interval="1d")
            df['Symbol'] = symbol
            # Append the DataFrame to the list
            data_frames.append(df)

    data_frames = pd.concat(data_frames)
    # Reset the index
    #combined_df.reset_index(inplace=True)
    
    return data_frames

def final_df(stock_data, df_all):
    asset_category = ['Stocks', 'Equity and Index Options']
    stock_data = stock_data.sort_values(by=['Symbol', 'Date'], ascending=[True, False])

    stock_data['Cumsum_Splits'] = (
        stock_data['Stock Splits']
        .replace(0, 1) 
        .groupby(stock_data['Symbol']) 
        .cumprod()[::-1]  
    )
    stock_data['Cumsum_Splits'] = stock_data['Cumsum_Splits'].replace(0,np.nan) #We need a value of 1 to multiply
    stock_data = stock_data.sort_values(by=['Symbol', 'Date'], ascending=[True, True])

    df_all = df_all[df_all["Asset Category"] != "Forex"].copy()

    df_stocks = df_all[df_all["Asset Category"].isin(asset_category)].copy()
    df_stocks.loc[df_stocks["Asset Category"] == "Equity and Index Options", "Quantity"] *= 100

    df_stocks = df_stocks[['Date',"Symbol","Quantity"]].copy()
    df_stocks['Quantity'] = pd.to_numeric(df_stocks['Quantity'], errors='coerce')

    df_stock_value = pd.merge(stock_data, df_stocks, on = ["Date","Symbol"], how = 'outer')
    df_stock_value = df_stock_value.sort_values(by=['Symbol',"Date"])
    df_stock_value["Cumsum_Splits"] = df_stock_value["Cumsum_Splits"].fillna(1)

    df_stock_value['Quantity_cum'] = df_stock_value['Cumsum_Splits'] * df_stock_value['Quantity']
    df_stock_value['Quantity_cum'] = df_stock_value['Quantity_cum'].fillna(0)

    df_stock_value['Stock Quantity']  = df_stock_value.groupby('Symbol')['Quantity_cum'].cumsum()

    df_stock_value['Dividends_CHF_tot'] = df_stock_value['Dividends_CHF'] * df_stock_value["Stock Quantity"]
    df_stock_value['Dividends_tot']  = df_stock_value.groupby('Symbol')['Dividends_CHF_tot'].cumsum()

    import datetime
    df_stock_value["total_chf"] = df_stock_value["Stock Quantity"] * df_stock_value["Close_CHF"]
    df_stock_value["total_chf_constant"] = df_stock_value["Stock Quantity"] * df_stock_value["Close_CHF_constant"]

    df_stock_value_full = df_stock_value.copy()

    df_stock_value['Date'] = pd.to_datetime(df_stock_value['Date'])
    filter_date = datetime.date(2024, 9, 20)
    pd.set_option('display.max_columns', None)
    pd.set_option('display.expand_frame_repr', False)

    df_stock_value = df_stock_value[["Date", "Symbol", "Stock Quantity","Close_CHF" ,"Dividends_tot","total_chf",'total_chf_constant']].copy()

    # Save split-adjusted trades for use in dashboard buy/sell overlay
    df_trades_adjusted = df_stock_value_full[df_stock_value_full["Quantity_cum"] != 0][["Date", "Symbol", "Quantity_cum"]].copy()
    df_trades_adjusted = df_trades_adjusted.rename(columns={"Quantity_cum": "Quantity"})
    df_trades_adjusted.to_csv(os.path.join(_output_base, 'trades_split_adjusted.csv'), index=False)


    return df_stock_value

def _load_isin_mapping():
    """Load ISIN-to-ticker mapping from CSV. Returns dict."""
    csv_path = os.path.join(_input_base, "Degiro", "isin_to_ticker.csv")
    if not os.path.exists(csv_path):
        # Degiro folder or mapping file doesn't exist — this is fine for IB-only users
        return {}
    try:
        df = pd.read_csv(csv_path, dtype=str)
        if df.empty or "ISIN" not in df.columns or "Symbol" not in df.columns:
            print(f"Warning: {csv_path} is empty or missing ISIN/Symbol columns — add your mappings there.")
            return {}
        mapping = dict(zip(df["ISIN"], df["Symbol"]))
        print(f"Loaded {len(mapping)} ISIN-to-ticker mappings from {csv_path}")
        return mapping
    except Exception as e:
        print(f"Warning: Could not parse {csv_path}: {e}")
        return {}

_isin_mapping = _load_isin_mapping()

def get_ticker_from_isin(isin):
    return _isin_mapping.get(isin)

def add_tickers_to_dataframe(df):
    ticker_cache = {}
    
    unique_isins = df['ISIN'].unique()
    
    for isin in unique_isins:
        if isin not in ticker_cache:
            ticker_cache[isin] = get_ticker_from_isin(isin)
    
    # Map the tickers back to the DataFrame
    df['Symbol'] = df['ISIN'].map(ticker_cache)
    df = df[["Date","Symbol","Quantity", "Asset Category","Currency"]].copy()
    df.dropna(inplace=True)
    return df

def read_degiro():
    df_degiro = []
    degiro_dir = os.path.join(_input_base, 'Degiro')
    if not os.path.exists(degiro_dir):
        return None
    file_names_degiro = [i for i in os.listdir(degiro_dir) if i[-4:] == ".csv" and i != "isin_to_ticker.csv"]
    if not file_names_degiro:
        return None

    for file_name in file_names_degiro:
        df = pd.read_csv(f'{degiro_dir}\\{file_name}')
        df_degiro.append(df)
    df_degiro = pd.concat(df_degiro)

    #Degiro reports stock split as a buy and a sell again which we should remove
    df_degiro['Datum'] = df_degiro['Datum'].astype(str)
    df_degiro['Produkt'] = df_degiro['Produkt'].astype(str)
    df_degiro = df_degiro.sort_values(by=['Datum', 'Produkt']).reset_index(drop=True)
    #df_degiro = df_degiro[df_degiro["ISIN"] =="US67066G1040"].copy().reset_index()
    to_drop = []
    for i in range(1, len(df_degiro)):
        # Check if 'Datum' and 'Produkt' are the same for consecutive rows
        if (df_degiro.loc[i, 'Datum'] == df_degiro.loc[i - 1, 'Datum']) and (df_degiro.loc[i, 'Produkt'] == df_degiro.loc[i - 1, 'Produkt']):
            # Check if 'Wert' has same absolute value but opposite signs
            if abs(df_degiro.loc[i, 'Wert']) == abs(df_degiro.loc[i - 1, 'Wert']) and df_degiro.loc[i, 'Wert'] != df_degiro.loc[i - 1, 'Wert']:
                to_drop.append(i)
                to_drop.append(i - 1)

    df_degiro = df_degiro.drop(to_drop).reset_index(drop=True)

    df_degiro = df_degiro[["Datum","ISIN","Anzahl","Unnamed: 8"]].copy()
    df_degiro = df_degiro.rename(columns={"Datum" : "Date","Anzahl": "Quantity", "Unnamed: 8" : "Currency"})
    df_degiro["Asset Category"] = "Stocks"
    df_degiro['Date'] = pd.to_datetime(df_degiro['Date'], format='%d-%m-%Y')
    df_degiro = add_tickers_to_dataframe(df_degiro)
    return df_degiro

def read_IB(file_names):
    df_all = []
    for file_name in file_names:
        df = read_csv_with_identifier(os.path.join(_input_base, 'IB', file_name), "Trades")
        if not df.empty:
            df_all.append(df)
    if not df_all:
        return pd.DataFrame(columns=["Date", "Symbol", "Quantity", "Asset Category", "Currency"])
    df_all = pd.concat(df_all)

    df_all['Date/Time'] = pd.to_datetime(df_all['Date/Time'], format='%Y-%m-%d, %H:%M:%S')
    df_all['Date'] = df_all['Date/Time'].dt.date
    df_all = df_all[["Date","Symbol","Quantity", "Asset Category","Currency"]].copy()
    df_all['Quantity'] = pd.to_numeric(df_all['Quantity'], errors='coerce')

    # Load manual stock additions from CSV (not tracked in git)
    manual_stocks_path = os.path.join(_input_base, 'IB', 'manual_stock_additions.csv')
    if os.path.exists(manual_stocks_path):
        df_manual = pd.read_csv(manual_stocks_path)
        df_all = pd.concat([df_all, df_manual], axis=0, ignore_index=True)

    df_all['Date'] = pd.to_datetime(df_all['Date'], format='%Y-%m-%d')
    return df_all


def read_deposit():
    df_all = []
    ib_dir = os.path.join(_input_base, 'IB')
    file_names = [i for i in os.listdir(ib_dir) if i[-4:] == ".csv" and not i.startswith("IB_AssetClass_")]
    for file_name in file_names:
        df = read_csv_with_identifier(os.path.join(ib_dir, file_name), "Deposits & Withdrawals")
        if not df.empty:
            df_all.append(df)
    if df_all:
        df_all = pd.concat(df_all)
        df_all = df_all[df_all["Currency"] != "Total"].copy()
        df_all = df_all[["Settle Date", "Amount"]].copy()
        df_all.rename(columns = {"Settle Date" : "Date"}, inplace = True)
        df_all['Date'] = pd.to_datetime(df_all['Date'], format='%Y-%m-%d')
    else:
        df_all = pd.DataFrame(columns=["Date", "Amount"])

    # Read Degiro deposits (optional — skip if folder is empty or missing)
    degiro_deposit_dir = os.path.join(_input_base, 'Degiro_deposit')
    df_degiro_parts = []
    if os.path.exists(degiro_deposit_dir):
        file_names_degiro = [i for i in os.listdir(degiro_deposit_dir) if i[-4:] == ".csv"]
        for file_name in file_names_degiro:
            df = pd.read_csv(f'{degiro_deposit_dir}\\{file_name}')
            df_degiro_parts.append(df)
    if df_degiro_parts:
        df_degiro = pd.concat(df_degiro_parts)
        df_degiro = df_degiro[(df_degiro["Beschreibung"] == "Einzahlung") | (df_degiro["Beschreibung"] == "Auszahlung")].copy()
        df_degiro = df_degiro[["Datum", "Saldo"]].copy()
        df_degiro.rename(columns = {"Datum" : "Date","Saldo":"Amount"}, inplace = True)
        df_degiro['Date'] = pd.to_datetime(df_degiro['Date'], format='%d/%m/%Y')
        df_all = pd.concat([df_all, df_degiro], ignore_index=True)
    else:
        print("ℹ️ No Degiro deposit files found — skipping Degiro deposits.")
    
    df_all["Amount"] = df_all["Amount"].fillna(0)
    df_all["Date"] = pd.to_datetime(df_all["Date"])
    df_all["Amount"] = df_all["Amount"].astype(float)
    df_daily = df_all.groupby("Date", as_index=False)['Amount'].sum()
    df_daily = df_daily.sort_values(by=['Date'])
    df_daily.rename(columns = {"Amount":"total_invested_chf"}, inplace=True)
    return df_daily

def snp500(df_daily):

    start_date = df_daily['Date'].min()
    end_date = pd.Timestamp.today()

    #sp500 = yf.Ticker('^GSPC')
    sp500 = yf.Ticker('VT')
    sp500_data = sp500.history(start=start_date, end=end_date)
    sp500_data = sp500_data[['Close', "Dividends"]].copy() 
    sp500_data.index = sp500_data.index.tz_localize(None)

    usd_chf = yf.Ticker('CHF=X')
    usd_chf_data = usd_chf.history(start=start_date, end=end_date)
    usd_chf_data = usd_chf_data[['Close']].rename(columns={'Close': 'USD_CHF'})

    usd_chf_data.index = usd_chf_data.index.tz_localize(None)

    combined_data = sp500_data.merge(usd_chf_data, left_index=True, right_index=True)

    combined_data['Close_CHF'] = combined_data['Close'] * combined_data['USD_CHF']
    combined_data['Dividends_CHF'] = combined_data['Dividends'] * combined_data['USD_CHF']

    combined_data = combined_data.reset_index(drop=False)
    combined_data["Date"] = pd.to_datetime(combined_data["Date"] )
    combined_data = combined_data[["Date","Close_CHF", "Dividends_CHF",'USD_CHF']].copy()

    # A deposit on a day without a VT price (weekend, US holiday) buys on the next day with a
    # price; an exact-date merge silently dropped it from the benchmark.
    deposits = df_daily[["Date", "total_invested_chf"]].copy()
    deposits["Date"] = pd.to_datetime(deposits["Date"])
    trading_days = combined_data[["Date"]].sort_values("Date").rename(columns={"Date": "trade_date"})
    deposits = pd.merge_asof(deposits.sort_values("Date"), trading_days, left_on="Date",
                             right_on="trade_date", direction="forward")
    deposits = (deposits.dropna(subset=["trade_date"])
                .groupby("trade_date", as_index=False)["total_invested_chf"].sum()
                .rename(columns={"trade_date": "Date"}))
    df_snp = pd.merge(combined_data, deposits, on = ["Date"], how = 'left')
    df_snp["total_invested_chf"] = df_snp["total_invested_chf"].fillna(0)
    df_snp["shares_eq"] = df_snp["total_invested_chf"] / df_snp["Close_CHF"]

    df_snp['shares_eq_cum']  = df_snp['shares_eq'].cumsum()
    df_snp['Dividends_shares_chf_tot'] = df_snp['Dividends_CHF'] * df_snp["shares_eq_cum"] / df_snp["Close_CHF"]
    df_snp['Dividends_CHF_cum']  = df_snp['Dividends_shares_chf_tot'].cumsum()
    df_snp["shares_stock_div_cum"] = df_snp["shares_eq_cum"] + df_snp["Dividends_CHF_cum"]
    df_snp["stock_chf_tot"] = df_snp["shares_stock_div_cum"] * df_snp["Close_CHF"]

    df_snp["stock_usd_tot"] = df_snp["stock_chf_tot"] / df_snp["USD_CHF"]
    df_snp = df_snp[["Date", "stock_chf_tot","stock_usd_tot","Close_CHF"]].copy()
    return df_snp

def save_option_underlying_prices(df_symbol_currency, start_date, symbols_with_prices):
    """Display-only helper for the dashboard's 'Stock Price & Buy Points' chart.
    Saves the daily CHF close and stock splits of the underlying of every traded option to
    option_underlyings.csv. Prices are split-adjusted (yfinance), option trade quantities
    are not, so the dashboard uses the splits to convert the quantities. Nothing else reads
    this file, so portfolio numbers are unaffected. Failures only print a warning.
    `symbols_with_prices` is kept for the call signature; held stocks are fetched again
    here only to get their split history."""
    out_path = os.path.join(_output_base, 'option_underlyings.csv')
    frames = []
    try:
        opts = df_symbol_currency[df_symbol_currency["Symbol"].astype(str).str.match(r"^\S+ \d{2}[A-Z]{3}\d{2} \S+ [CP]$")]
        for underlying, currency in opts.assign(U=opts["Symbol"].str.split().str[0])[["U", "Currency"]].drop_duplicates("U").itertuples(index=False):
            try:
                df = yf.Ticker(underlying).history(start=start_date, interval="1d")
                if df.empty:
                    print(f"⚠️ No price data for option underlying {underlying}")
                    continue
                df.index = df.index.date
                if currency != 'CHF':
                    rates = get_exchange_rates(currency, 'CHF', start_date)
                    if rates.empty:
                        print(f"⚠️ No {currency}/CHF rate for option underlying {underlying}")
                        continue
                    df = df.join(rates, how='inner')
                    df['Close_CHF'] = df['Close'] * df['Rate']
                else:
                    df['Close_CHF'] = df['Close']
                df = df[['Close_CHF', 'Stock Splits']].dropna(subset=['Close_CHF'])
                df['Date'] = pd.to_datetime(df.index)
                df['Symbol'] = underlying
                frames.append(df[['Date', 'Symbol', 'Close_CHF', 'Stock Splits']])
            except Exception as e:
                print(f"⚠️ Could not fetch option underlying {underlying}: {e}")
    except Exception as e:
        print(f"⚠️ Option underlying prices skipped: {e}")
    if frames:
        pd.concat(frames, ignore_index=True).to_csv(out_path, index=False)
        print(f"✅ Saved prices for {len(frames)} option underlyings to option_underlyings.csv")

def map_ib_symbols(symbols):
    """Broker symbol -> Yahoo ticker where they differ. Shared by the price pipeline and pnl.py.
    SP500S -> SP500S.SW was added on 2026-12-21 (before it, SP500S had no price and counted 0)."""
    s = symbols.replace({"NNND": "NNND.F", "UEI": "TRN.MI"}, regex=True)
    return s.replace({"SP500S": "SP500S.SW"})  # exact match; UBS S&P 500 hCHF ETF, IE00BD34DB16, SIX

def write_pnl():
    """Realised / open / income P&L files from the broker files (see pnl.py). Never raises."""
    try:
        import pnl
        pnl.build(_input_base, _output_base, _isin_mapping, get_exchange_rates,
                  read_csv_with_identifier, map_ib_symbols)
    except Exception as e:
        print(f"⚠️ P&L files not written: {e}")
        return
    try:
        import pnl_check
        pnl_check.run(_input_base, _output_base, _output_base, read_csv_with_identifier,
                      get_exchange_rates, map_ib_symbols, verbose=False)
    except Exception as e:
        print(f"⚠️ P&L check not written: {e}")

def drop_incomplete_trailing_days(df_final, min_ratio=0.8):
    """Drop dates at the END of the series with fewer than min_ratio x the rows of the
    previous date. Yahoo sometimes returns the latest session with NaN prices, so stocks
    are missing that day while options (flat-priced up to today) still have rows, and
    the portfolio total collapses on the last day. Dates inside the history are untouched."""
    counts = df_final.groupby("Date").size().sort_index()
    dropped = []
    while len(counts) >= 2 and counts.iloc[-1] < min_ratio * counts.iloc[-2]:
        dropped.append(f"{counts.index[-1]:%Y-%m-%d} ({counts.iloc[-1]} vs {counts.iloc[-2]} rows)")
        counts = counts.iloc[:-1]
    if dropped:
        print(f"Dropped incomplete trailing days: {', '.join(dropped)}")
        df_final = df_final[df_final["Date"] <= counts.index[-1]].copy()
    return df_final

def prepare_trading_inputs(plot_graph, manual_date_correction):
    ib_dir = os.path.join(_input_base, 'IB')
    file_names_IB = [i for i in os.listdir(ib_dir) if i[-4:] == ".csv" and i != "manual_stock_additions.csv" and not i.startswith("IB_AssetClass_")]

    # Read IB trades (may be empty if no IB CSVs)
    if file_names_IB:
        df_IB = read_IB(file_names_IB)
    else:
        df_IB = None

    # Read Degiro trades (returns None if no Degiro files)
    df_degiro = read_degiro()

    dfs = [df for df in [df_IB, df_degiro] if df is not None and not df.empty]
    if not dfs:
        print("⚠️ No trading data found in InputFiles/IB or InputFiles/Degiro — nothing to process.")
        return
    df_all = pd.concat(dfs, ignore_index=True)

    df_all = df_all.groupby(['Date', 'Symbol',"Asset Category","Currency"], as_index=False)['Quantity'].sum()
    
    df_all = df_all[df_all["Asset Category"] != "Forex"].copy()
    df_all['Symbol'] = map_ib_symbols(df_all['Symbol'])
    df_symbol_currency = df_all[["Symbol", "Currency"]].copy()
    df_symbol_currency = df_symbol_currency.drop_duplicates(subset=['Symbol', 'Currency'])
    
    symbols = df_symbol_currency["Symbol"].unique()
    start_date = '2020-01-01'
    exception_lst = ["CHF.USD","EUR.USD", "USD.CHF","USD.EUR", "EUR.CHF","USD.HKD", "NNND.F.SPO","$SOXX 19JUL24 223.33 P","VMW", "NNND.F.SPO", "SOXX 20JUN25 230 P",\
                     "SOXX 19JUL24 223.33 P","SOXX 20JUN25 230 P","SOXX 19JUL24 223.33 P","NNND.F.SPO","SOXX 19JUL24 223.33 P","SOXX 20JUN25 230 P", "MDLA","SLMI","HYRE",\
                    "POSH", "EQEU", "SUMO", "IMAE","TWTR", "SPISI", "SCOE", "36B3","9MD"]
    
    stock_data = get_daily_OpenClose(symbols, start_date, exception_lst, df_symbol_currency)
    
    df_final = final_df(stock_data, df_all)

    # Auto-detect and exclude gap days (bank holidays where stock data drops to 0)
    df_daily_sum = df_final.groupby("Date", as_index=False)[["total_chf", "Dividends_tot"]].sum()
    df_daily_sum = df_daily_sum.sort_values("Date").reset_index(drop=True)
    # A day is a gap if total_chf OR Dividends_tot drops to 0 between non-zero days
    gap_dates = []
    for col in ["total_chf", "Dividends_tot"]:
        is_zero = df_daily_sum[col] == 0
        nonzero_idx = is_zero[~is_zero].index
        if nonzero_idx.empty:
            continue
        first_nonzero = nonzero_idx.min()
        last_nonzero = nonzero_idx.max()
        gap_mask = is_zero & (df_daily_sum.index > first_nonzero) & (df_daily_sum.index < last_nonzero)
        gap_dates.extend(df_daily_sum.loc[gap_mask, "Date"].tolist())
    gap_dates = list(set(gap_dates))
    if gap_dates:
        print(f"Auto-excluded {len(gap_dates)} gap days: {sorted([str(d.date()) for d in gap_dates])}")
        df_final = df_final[~df_final["Date"].isin(gap_dates)].copy()

    us_holidays = holidays.US(years=df_final['Date'].dt.year.unique())
    us_holidays = pd.to_datetime(list(us_holidays.keys()))
    manual_date_correction = pd.to_datetime(manual_date_correction)
    
    df_final = df_final[~df_final['Date'].isin(us_holidays)]
    df_final = df_final[df_final["Date"] != pd.Timestamp.today().normalize()].copy()
    df_final = df_final[~(df_final["Date"].isin(manual_date_correction))].copy()

    drop_date_closed = ["2025-01-09T00:00:00.000000000", '']
    drop_date_closed = ['2026-11-08',"2025-01-09", '2025-04-18','2025-04-21', '2025-04-22','2024-03-29','2023-04-07','2023-04-15']
    drop_date_closed = pd.to_datetime(drop_date_closed)

    df_final = df_final[~(df_final["Date"].isin(drop_date_closed))].copy()
    df_final = drop_incomplete_trailing_days(df_final)
    df_final.to_csv(os.path.join(_output_base, 'IB_degiro.csv'), index=False)
    save_option_underlying_prices(df_symbol_currency, start_date, set(stock_data["Symbol"].dropna().unique()))
    write_pnl()
    
    # Extract cash balance from the most recent IB file (optional)
    df_cash = pd.DataFrame()
    max_year = 2000
    for file_name in file_names_IB:
        try:
            year = int(file_name[:-4])
        except ValueError:
            continue
        if year > max_year:
            max_year = year
            df_cash = read_csv_with_identifier(os.path.join(_input_base, 'IB', file_name), "Cash Report")
    if not df_cash.empty and "Currency Summary" in df_cash.columns:
        df_cash = df_cash[["Currency Summary","Currency","Total"]].copy()
        df_cash = df_cash[df_cash["Currency Summary"]=="Ending Settled Cash"].copy()
        df_cash = df_cash[df_cash["Currency"] == "Base Currency Summary"].copy()
        df_cash["Currency"] = "CHF"
    else:
        # No cash report available (e.g. Degiro-only user)
        df_cash = pd.DataFrame({"Currency Summary": ["Ending Settled Cash"], "Currency": ["CHF"], "Total": [0]})
        print("ℹ️ No IB Cash Report found — setting cash balance to 0.")
    df_cash.to_csv(os.path.join(_output_base, 'IB_degiro_cash.csv'), index=False)
    
    df_daily = read_deposit()
    df_snp = snp500(df_daily)
    df_snp.to_csv(os.path.join(_output_base, 'snp500.csv'), index=False)
    df_daily.to_csv(os.path.join(_output_base, 'deposits.csv'), index=False)

    # Read IB Asset Class files for daily NAV and cash (optional)
    ib_dir = os.path.join(_input_base, 'IB')
    nav_files = [f for f in os.listdir(ib_dir) if f.startswith("IB_AssetClass_") and f.endswith(".csv")]
    if nav_files:
        nav_dfs = []
        for nf in nav_files:
            try:
                df_nav_raw = pd.read_csv(os.path.join(ib_dir, nf), header=None)
                # Find the data rows: column 0 = "Allocation by Asset Class", column 1 = "Data"
                mask = (df_nav_raw.iloc[:, 0] == "Allocation by Asset Class") & (df_nav_raw.iloc[:, 1] == "Data")
                df_nav_data = df_nav_raw[mask].copy()
                if not df_nav_data.empty:
                    df_nav_data = df_nav_data.iloc[:, 2:].copy()
                    # Find header row to get column names
                    header_mask = (df_nav_raw.iloc[:, 0] == "Allocation by Asset Class") & (df_nav_raw.iloc[:, 1] == "Header")
                    if header_mask.any():
                        header_cols = df_nav_raw[header_mask].iloc[0, 2:].tolist()
                        df_nav_data.columns = header_cols
                    df_nav_data["Date"] = pd.to_datetime(df_nav_data["Date"], format="%Y%m%d")
                    for col in ["Cash", "NAV"]:
                        if col in df_nav_data.columns:
                            df_nav_data[col] = pd.to_numeric(df_nav_data[col], errors="coerce")
                    nav_dfs.append(df_nav_data[["Date", "Cash", "NAV"]].dropna())
            except Exception as e:
                print(f"⚠️ Could not read {nf}: {e}")
        if nav_dfs:
            df_nav_all = pd.concat(nav_dfs, ignore_index=True).drop_duplicates(subset=["Date"]).sort_values("Date")
            df_nav_all.to_csv(os.path.join(_output_base, 'daily_nav.csv'), index=False)
            print(f"✅ Loaded {len(df_nav_all)} daily NAV records from {len(nav_files)} IB AssetClass files")

    if plot_graph == True:
        df_final_sum = df_final.groupby(["Date"], as_index=False)[['Dividends_tot',"total_chf"]].sum()  # ,'category_name'        
        import matplotlib.pyplot as plt
        # Ensure 'Date' column is in datetime format if not already
        df_final_sum['Date'] = pd.to_datetime(df_final_sum['Date'])
        fig, axs = plt.subplots(2, 1, figsize=(10, 8), sharex=True)
        
        axs[0].plot(df_final_sum['Date'], df_final_sum['Dividends_tot'], color='b')
        axs[0].set_title('Date vs Dividends Tot')
        axs[0].set_ylabel('Dividends Tot')
        
        axs[1].plot(df_final_sum['Date'], df_final_sum['total_chf'], color='g')
        axs[1].set_title('Date vs Total CHF')
        axs[1].set_xlabel('Date')
        axs[1].set_ylabel('Total CHF')
        plt.tight_layout()
        plt.show()
    
def _run_person(person_name, base_cwd, manual_date_correction):
    """Process a single person's trading data. Sets globals and runs pipeline."""
    global _input_base, _output_base, _isin_mapping
    _input_base = os.path.join(base_cwd, "InputFiles", person_name)
    _output_base = os.path.join(base_cwd, "datasets", person_name)
    os.makedirs(_output_base, exist_ok=True)
    _isin_mapping = _load_isin_mapping()
    ib_dir = os.path.join(_input_base, 'IB')
    degiro_dir = os.path.join(_input_base, 'Degiro')
    has_ib = os.path.exists(ib_dir) and any(f.endswith('.csv') and f != 'manual_stock_additions.csv' for f in os.listdir(ib_dir))
    has_degiro = os.path.exists(degiro_dir) and any(f.endswith('.csv') and f != 'isin_to_ticker.csv' for f in os.listdir(degiro_dir))
    if not has_ib and not has_degiro:
        print(f"No trading data for {person_name} - skipping.")
        return
    print(f"\n{'='*40}")
    print(f"Processing investments for {person_name}...")
    print(f"{'='*40}")
    prepare_trading_inputs(False, manual_date_correction)


if __name__ == "__main__":
    from concurrent.futures import ProcessPoolExecutor
    import multiprocessing
    multiprocessing.freeze_support()

    start_time = time.time()
    base_cwd = cwd
    persons = detect_persons(base_cwd)
    # Include COMMON if it exists
    all_to_process = list(persons)
    common_dir = os.path.join(base_cwd, "InputFiles", "COMMON")
    if os.path.isdir(common_dir):
        all_to_process.append("COMMON")

    if len(all_to_process) == 1:
        _run_person(all_to_process[0], base_cwd, manual_date_correction)
    else:
        # Run all (persons + COMMON) in parallel processes
        with ProcessPoolExecutor(max_workers=len(all_to_process)) as executor:
            futures = [executor.submit(_run_person, p, base_cwd, manual_date_correction) for p in all_to_process]
            for f in futures:
                f.result()  # wait and propagate exceptions

    end_time = time.time()
    print(f"\n--- Finished run in {(end_time - start_time)/60:.1f} minutes ---")
