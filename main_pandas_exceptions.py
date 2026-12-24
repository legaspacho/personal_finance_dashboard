import csv
import datetime
from dateutil.relativedelta import relativedelta
import pandas as pd
from datetime import datetime
import numpy as np
import os
import shutil
from rapidfuzz import process, fuzz
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed

cwd = os.getcwd()

# Collect status messages during data pipeline for display in dashboard
_pipeline_messages = []

def _log(msg, level="info"):
    """Print to console and collect for dashboard display."""
    print(msg)
    _pipeline_messages.append({"level": level, "msg": msg})

# Default person directory — first detected person folder
DEFAULT_PERSON = "Person_1"

def _get_person_dir(cwd, person=None):
    """Return the base path for a person's InputFiles."""
    person = person or DEFAULT_PERSON
    return os.path.join(cwd, "InputFiles", person)

FLAG_FILES = [
    "flag_clothes", "flag_drop_row", "flag_entertainment", "flag_food",
    "flag_health", "flag_holidays", "flag_house", "flag_insurance",
    "flag_investments", "flag_other", "flag_pillar2a", "flag_pirates",
    "flag_restaurant", "flag_salary", "flag_sport", "flag_subscriptions", "flag_taxes",
    "flag_transportation", "flag_twint",
]

# Flag lists tried on the Subject of rows that no description flag matched (first match wins)
SUBJECT_RULE_CATEGORIES = [
    ("flag_holidays", "holidays"), ("flag_restaurant", "restaurant"), ("flag_sport", "sport"),
    ("flag_entertainment", "entertainment"), ("flag_food", "food"), ("flag_clothes", "clothes"),
    ("flag_health", "health"), ("flag_transportation", "transportation"), ("flag_house", "housing"),
    ("flag_subscriptions", "subscriptions"), ("flag_insurance", "insurance"),
]

def ensure_project_structure(cwd):
    """Create missing directories and template CSV files for first-time setup."""
    person_dir = _get_person_dir(cwd)
    sub_dirs = [
        "neon", "swisscard", "Degiro", "Degiro_deposit", "IB",
        "Postfinance", "ZKB", "Flags", "Initialisation", "Exception_csv",
    ]
    for d in sub_dirs:
        os.makedirs(os.path.join(person_dir, d), exist_ok=True)
    os.makedirs(os.path.join(cwd, "InputFiles", "example_data"), exist_ok=True)
    os.makedirs(os.path.join(cwd, "datasets"), exist_ok=True)

    flag_files = FLAG_FILES
    starter_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "InputFiles", "example_data", "Flags")
    for f in flag_files:
        p = os.path.join(person_dir, "Flags", f"{f}.csv")
        if not os.path.exists(p):
            starter = os.path.join(starter_dir, f"{f}.csv")
            if os.path.exists(starter):
                shutil.copyfile(starter, p)
                print(f"Created flag file from starter list: {f}.csv")
            else:
                open(p, 'w').close()
                print(f"Created empty flag file: {f}.csv")

    templates = {
        "Initialisation/bank_init.csv":
            "Date,Amount,Original amount,Original currency,Exchange rate,Description,Subject,Category,Tags,Wise,Spaces,category\n"
            "01/10/2021,,,,,Start Date Dashboard,,,,,,\n"
            "30/09/2021,5000,,,,salary,,salary,,no,no,salary\n",
        "Initialisation/pillar2a.csv":
            "Date,Amount,Original amount,Original currency,Exchange rate,Description,Subject,Category,Tags,Wise,Spaces,category\n"
            "01/01/2022,200,,,,pillar2a,,taxes,,,,pillar2a\n",
        "Initialisation/taxes_init.csv":
            "Date,Amount,Original amount,Original currency,Exchange rate,Description,Subject,Category,Tags,Wise,Spaces,category\n",
        "Exception_csv/categorization_exceptions.csv":
            "description_substring,amount_min,amount_max,year_condition,year_min,year_max,month_condition,month_min,month_max,date_min,date_max,new_description,new_category,new_month,new_year,subject,category, Memo\n",
        "Exception_csv/manual_correction.csv":
            "Task,year,month,day,Amount,Description,category,fix_variable\n",
        "IB/manual_stock_additions.csv":
            "Date,Symbol,Quantity,Asset Category,Currency\n",
        "Degiro/isin_to_ticker.csv":
            "ISIN,Symbol\n",
        "Initialisation/personal_config.csv":
            "key,value\nphone_number,YOUR_PHONE_NUMBER\ndrop_row_start_date,2022-07-11\n",
    }
    for rel_path, content in templates.items():
        p = os.path.join(person_dir, rel_path)
        if not os.path.exists(p):
            with open(p, 'w') as f:
                f.write(content)
            print(f"Created template: {rel_path}")

ensure_project_structure(cwd)

def _load_personal_config(person_dir):
    """Load personal config from a person's Initialisation folder."""
    config_path = os.path.join(person_dir, "Initialisation", "personal_config.csv")
    config = {}
    if os.path.exists(config_path):
        _cfg = pd.read_csv(config_path)
        config = dict(zip(_cfg["key"], _cfg["value"].astype(str)))
    return config

# Load default person config at module level
_personal_config = _load_personal_config(_get_person_dir(cwd))
PHONE_NUMBER = _personal_config.get("phone_number", "PHONE_NUMBER")

def normalize(s: str) -> str:
    if not isinstance(s, str):
        return ""
    # lower, strip accents, collapse spaces
    s = s.lower().strip()
    s = ''.join(
        c for c in unicodedata.normalize('NFKD', s)
        if not unicodedata.combining(c)
    )
    s = re.sub(r'\s+', ' ', s)
    return s

def initialisation_manual(df_all, person_dir):
    file_path = os.path.join(person_dir, 'Initialisation', 'bank_init.csv')

    if os.path.exists(file_path):
        df_init = pd.read_csv(f'{file_path}')
        df_init['Date'] = pd.to_datetime(df_init['Date'], format='%d/%m/%Y')

        df_init['Date'] = df_init['Date'].dt.strftime('%Y-%m-%d')
        description_search_init = "Start Date Dashboard"
        start_transactions = df_init[df_init["Description"] == description_search_init]["Date"].iloc[0]
        df_init = df_init[df_init["Description"] != description_search_init].copy()

        df_all = df_all[df_all["Date"] >= start_transactions].copy()

        df_all = pd.concat([df_all, df_init]).reset_index(drop=True)
    else:
        print(f"No files to initialise banking")

    return df_all

def initialisation_taxes(df_all, person_dir):
    file_path = os.path.join(person_dir, 'Initialisation', 'taxes_init.csv')

    if os.path.exists(file_path):
        df_init = pd.read_csv(f'{file_path}')
        df_init['Date'] = pd.to_datetime(df_init['Date'], format='%d/%m/%Y')
        df_init['Date'] = df_init['Date'].dt.strftime('%Y-%m-%d')
        description_search_init = "taxes_delete"
        tax_amount = df_init[df_init["Description"] == description_search_init]["Amount"].tolist()
        df_init = df_init[~(df_init["Description"] == description_search_init)].copy()
        df_init["Description"] = "taxes"
        df_all = df_all[~((df_all['Amount'].isin(tax_amount)))].copy()
        df_all = pd.concat([df_all, df_init]).reset_index(drop=True)
        df_all["Date"] = pd.to_datetime(df_all['Date'], format='%Y-%m-%d')
        
        df_all["month"] = df_all["Date"].dt.month
        df_all["year"] = df_all["Date"].dt.year 
        df_all["category"] = np.nan
        df_all["sub-category"] = np.nan
    else:
        print(f'No files to initialise taxes')
    return df_all

def pillar2a(df_all, person_dir):
    file_path = os.path.join(person_dir, 'Initialisation', 'pillar2a.csv')

    if os.path.exists(file_path):
        df_2a = pd.read_csv(f'{file_path}')
        df_2a['Date'] = pd.to_datetime(df_2a['Date'], format='%d/%m/%Y')
        df_2a = df_2a.sort_values(by='Date')

        result = []

        for idx, row_salary in df_all[df_all["category"] == "salary"].iterrows():
            date_salary = pd.to_datetime(row_salary['Date'])
            
            previous_date = pd.to_datetime('2000-01-01')  # Initialize previous_date
            
            for index_pke, row_pke in df_2a.iterrows():
                current_date = row_pke['Date']  # Current date of row in df_2a

                if (date_salary < current_date) and (date_salary >= previous_date):
                    previous_date = current_date  # Update the previous_date

                    modified_row = row_pke.copy()
                    modified_row["Date"] = date_salary

                    result.append(modified_row)
                    break
        
        if result:
            df_all = pd.concat([df_all, pd.DataFrame(result)], ignore_index=True)
            df_all["Date"] = pd.to_datetime(df_all['Date'], format='%Y-%m-%d') 
            df_all["month"] = df_all["Date"].dt.month
            df_all["year"] = df_all["Date"].dt.year 
            df_all["day"] = df_all["Date"].dt.day 

    else:
        print("No files to initialise pillar 2a")

    return df_all

def flag_match(flag, text):
    """Substring match (case-insensitive). A flag starting with 're:' is a regex, e.g. 're:swiss\d{8,}'."""
    text = str(text)
    if flag.lower().startswith("re:"):
        return re.search(flag[3:], text, re.IGNORECASE) is not None
    return flag.lower() in text.lower()
def read_flags(person_dir):
    flag_dir = os.path.join(person_dir, 'Flags')
    if not os.path.exists(flag_dir):
        print(f"⚠️ Folder {flag_dir} not found — no flags loaded.")

    for name in FLAG_FILES:
        globals()[name] = []
    # Loop through all CSVs and create variables dynamically
    for filename in os.listdir(flag_dir):
        if filename.endswith(".csv"):
            varname = os.path.splitext(filename)[0]  # e.g., e.csv → e
            path = os.path.join(flag_dir, filename)
            try:
                flags = (
                    pd.read_csv(path, header=None)[0]  # first column
                    .dropna()
                    .astype(str)
                    .map(str.strip)
                    .tolist()
                )
                # case-insensitive: plain keywords lower-cased; regex flags kept as written
                # (lower-casing would turn \D into \d), flag_match uses re.IGNORECASE for them
                flags = [f if f.lower().startswith("re:") else f.lower() for f in flags]
            except pd.errors.EmptyDataError:  # empty flag file (e.g. new user)
                flags = []
            globals()[varname] = flags   # creates variable like e, flag_utilities
            print(f"Loaded {varname} with {len(flags)} items.")
    


def apply_exceptions(person_dir, df_all, handled=None):
    """handled: optional set; receives the index of every row whose description or category a rule set."""
    exceptions_path = os.path.join(person_dir, 'Exception_csv', 'categorization_exceptions.csv')
    
    if os.path.exists(exceptions_path):
        exceptions_df = pd.read_csv(exceptions_path, dtype=str)
        print("Exceptions applied.")
    
        # Ensure correct types in df_all
        df_all["Amount"] = pd.to_numeric(df_all["Amount"], errors="coerce")
        df_all["month"] = pd.to_numeric(df_all["month"], errors="coerce")
        df_all["year"] = pd.to_numeric(df_all["year"], errors="coerce")
        if "Date" in df_all.columns:
            df_all["Date"] = pd.to_datetime(df_all["Date"], errors="coerce")

        print_rule = False
        for index, row in df_all.iterrows():

            for _, rule in exceptions_df.iterrows():
                # --- Match subject and category with AND condition if both are specified ---
                subject_specified = pd.notna(rule.get("subject")) and rule["subject"].strip() != ""
                category_specified = pd.notna(rule.get("category")) and rule["category"].strip() != ""

                if subject_specified and category_specified:
                    rule_subject = rule["subject"].strip().lower()
                    row_subject = str(row.get("Subject", "")).strip().lower()
                    rule_category = rule["category"].strip().lower()
                    row_category = str(row.get("category", "")).strip().lower()

                    if rule_subject not in row_subject or rule_category != row_category:
                        continue

                elif subject_specified:
                    rule_subject = rule["subject"].strip().lower()
                    row_subject = str(row.get("Subject", "")).strip().lower()
                    if rule_subject not in row_subject:
                        continue

                elif category_specified:
                    rule_category = rule["category"].strip().lower()
                    row_category = str(row.get("category", "")).strip().lower()
                    if rule_category != row_category:
                        continue

                # --- Description substring match ---
                if pd.notna(rule["description_substring"]) and rule["description_substring"].lower() not in str(row["Description"]).lower():
                    continue

                # --- Amount range ---
                if pd.notna(rule["amount_min"]) and row["Amount"] < float(rule["amount_min"]):
                    continue
                if pd.notna(rule["amount_max"]) and row["Amount"] > float(rule["amount_max"]):
                    continue

                # --- Year logic ---
                year_cond = str(rule.get("year_condition", "")).strip()
                y_min = str(rule.get("year_min", "")).strip()
                y_max = str(rule.get("year_max", "")).strip()

                if year_cond in {"&", "|"} and y_min.isdigit() and y_max.isdigit():
                    y_min, y_max = int(y_min), int(y_max)
                    if year_cond == "&":
                        if not (y_min <= row["year"] <= y_max):
                            continue
                    elif year_cond == "|":
                        if not (row["year"] <= y_min or row["year"] >= y_max):
                            continue
                else:
                    if y_min.isdigit() and row["year"] < int(y_min):
                        continue
                    if y_max.isdigit() and row["year"] > int(y_max):
                        continue

                # --- Month logic ---
                month_cond = str(rule.get("month_condition", "")).strip()
                m_min = str(rule.get("month_min", "")).strip()
                m_max = str(rule.get("month_max", "")).strip()

                if month_cond in {"&", "|"} and m_min.isdigit() and m_max.isdigit():
                    m_min, m_max = int(m_min), int(m_max)
                    if m_min == m_max:
                        if row["month"] != m_min:
                            continue
                    elif month_cond == "&":
                        if not (m_min <= row["month"] <= m_max):
                            continue
                    elif month_cond == "|":
                        if not (row["month"] >= m_min or row["month"] <= m_max):
                            continue
                elif m_min.isdigit() and row["month"] != int(m_min):
                    continue

                # --- Date range ---
                if pd.notna(rule["date_min"]) or pd.notna(rule["date_max"]):
                    if "Date" not in df_all.columns:
                        continue
                    row_date = row["Date"]
                    if pd.notna(rule["date_min"]) and row_date < pd.to_datetime(rule["date_min"], dayfirst=True, errors="coerce"):
                        continue
                    if pd.notna(rule["date_max"]) and row_date > pd.to_datetime(rule["date_max"], dayfirst=True, errors="coerce"):
                        continue

                # --- Apply changes ---
                if handled is not None and (pd.notna(rule["new_description"]) or pd.notna(rule["new_category"])):
                    handled.add(index)
                if pd.notna(rule["new_description"]):
                    df_all.at[index, "Description"] = rule["new_description"]
                if pd.notna(rule["new_category"]):
                    df_all.at[index, "category"] = rule["new_category"]
                if pd.notna(rule["new_month"]):
                    df_all.at[index, "month"] = int(rule["new_month"])
                if pd.notna(rule["new_year"]):
                    df_all.at[index, "year"] = int(rule["new_year"])
                if pd.notna(rule["new_month"]) or pd.notna(rule["new_year"]):
                    # a moved transaction counts on the 1st of its new month: only the month matters,
                    # and the original day may not exist there (31 Jan -> Feb would crash)
                    df_all.at[index, "Date"] = df_all.at[index, "Date"].replace(day=1)

                break  # Stop at first matching rule

            print_rule = False
    else:
        print("No exceptions file found. Skipping exceptions.")
    return df_all


def clean_postfinance(df_all, format):

    if format == 'csv':
        extracted = df_all['Description'].str.extract(r'CARTE N° XXXX\d{4} (.*?) ID PAIEMENT')[0]
        df_all["Description"] = extracted.fillna(df_all['Description'])
        extracted = df_all['Description'].str.extract(r'CARTE NO XXXX\d{4} (.*?)')[0]
        df_all["Description"] = extracted.fillna(df_all['Description'])

        extracted = df_all['Description'].str.extract(r'CRÉDIT CH\d{19} (.*?) REFERENCE DE L')[0]
        df_all["Description"] = extracted.fillna(df_all['Description'])

        extracted = df_all['Description'].str.extract(r'DÉBIT CH\d{19} (.*?) REFERENCE DE L')[0]
        df_all["Description"] = extracted.fillna(df_all['Description'])

        extracted = df_all['Description'].str.extract(r'DÉBIT CH\d{19} (.*?)')[0]
        df_all["Description"] = extracted.fillna(df_all['Description'])

        extracted = df_all['Description'].str.extract(r'CRÉDIT CH\d{19} (.*?)')[0]
        df_all["Description"] = extracted.fillna(df_all['Description'])

        extracted = df_all['Description'].str.extract(r'^(?:.*DESTINATAIRE PAIEMENT:.*)?DESTINATAIRE PAIEMENT:\s*(.*?)\s*ID DE TRANSACTION:')[0]
        df_all["Description"] = extracted.fillna(df_all['Description'])

        extracted = df_all['Description'].str.extract(r'DESTINATAIRE PAIEMENT:\s*(.*?)\s*ID DE TRANSACTION:')[0]
        df_all["Description"] = extracted.fillna(df_all['Description'])

        for index, row in df_all.iterrows():
            if "RÉCEPTION D'ARGENT TWINT" in row["Description"]:
                df_all.loc[index, "Description"] = "Twint" + row["Description"].split(PHONE_NUMBER)[1]
            elif f"{PHONE_NUMBER} POUR NUMERO MOBILE" in row["Description"]:
                df_all.loc[index, "Description"] = "Twint" + row["Description"].split(f"{PHONE_NUMBER} POUR NUMERO MOBILE")[1]
            elif "ACHAT/PRESTATION TWINT" in row["Description"]:
                df_all.loc[index, "Description"] = "Achat" + row["Description"].split(PHONE_NUMBER)[1]
    original_descriptions = df_all['Description'].copy()

    original_descriptions = df_all['Description'].copy()

    # Apply case-insensitive replacement
    pattern = r'achat/prestation twint du\d{2}\.\d{2}\.\d{4} depuis le n° de téléphone \+\d+'
    df_all['Description'] = df_all['Description'].str.replace(pattern, '', regex=True, flags=re.IGNORECASE).str.strip()

    changed_rows = df_all[original_descriptions != df_all['Description']]
    #print(changed_rows)
    pattern = r'charge\s+cpte\s+carte\s+de\s+credit\s+[a-z]*\s*\d+\s+du\s+\d{2}\.\d{2}\.\d{4}'
    df_all['Description'] = (
        df_all['Description']
        .str.replace(pattern, 'charge carte de credit', regex=True, flags=re.IGNORECASE)
        .str.strip()
    )

    pattern = r"envoi d'argent twint du \d{2}\.\d{2}\.\d{4} pour numero mobile\. \+\d+\s*"
    df_all['Description'] = (
        df_all['Description']
        .str.replace(pattern, '', regex=True, flags=re.IGNORECASE)
        .str.strip()
    )

    df_all.loc[df_all['Description'].str.contains(r"retrait d'espèces", case=False, na=False), 'Description'] = "retrait d'espèces"


    pattern = r"envoi d'argent twint du\d{2}\.\d{2}\.\d{4} depuis le n° de téléphone \+\d+ pour numero mobile\. \+\d+\s*"
    df_all['Description'] = (
        df_all['Description']
        .str.replace(pattern, '', regex=True, flags=re.IGNORECASE)
        .str.strip()
    )

    delete_lst = [
        "CRÉDIT DONNEUR D'ORDRE:",
    ]
    for word in delete_lst:
        df_all["Description"] = df_all["Description"].str.replace(word, "", regex=False)
    return df_all


def read_postfinance_xml(person_dir, df_prev):
    all_data = []
    file_inputs = os.path.join(person_dir, 'Postfinance')
    file_names = [i for i in os.listdir(file_inputs) if i[-4:] == ".xml"]

    if file_names:
        for filename in file_names:
            filepath = os.path.join(file_inputs, filename)
            print(f"Processing {filename}...")
            all_data.extend(parse_xml_file(filepath))
        
        df_all = pd.DataFrame(all_data)
        df_all["category"] = "others"
        df_all.rename(columns={"ValueDate":"Date"}, inplace=True)
        df_all["Amount"] = df_all["Amount"].astype(float)
        df_all["Amount"] = df_all.apply(
            lambda row: -float(row["Amount"]) if row["CreditDebit"] == "DBIT" else float(row["Amount"]),
            axis=1
        )
        df_all.replace('', 0, inplace=True)  # Replace empty strings
        df_all.fillna(0, inplace=True)        # Replace NaN values
        df_all["Date"] = pd.to_datetime(df_all['Date'], format='%Y-%m-%d')
        df_all['Date'] = df_all['Date'].dt.strftime('%Y-%m-%d')
        df_all = df_all[["Date","category","Description","Amount"]].copy()
        df_all = clean_postfinance(df_all,'xml')
        if df_prev is not None:
            df_all = pd.concat([df_prev, df_all])
    else:
        print("No files from post finance found")        
        if df_prev is not None:
            return df_prev
        else:
            return None
    return df_all


def read_postfinance_csv(person_dir, df_prev):
    file_inputs = os.path.join(person_dir, 'Postfinance')
    file_names = [i for i in os.listdir(file_inputs) if i[-4:] == ".csv"]
    df_all = []
    if file_names:
        for file_name in file_names:
            df_valid, df_postprocess = process_data(f'{file_inputs}\\{file_name}')
            df_valid, new_header = process_valid(df_valid)
            df_postprocess = process_postprocess(df_postprocess, new_header)

            df = pd.concat([df_postprocess, df_valid]).reset_index(drop=True)
            df_all.append(df)
        df_all = pd.concat(df_all)

        df_all = df_all.rename(columns={"Texte de notification":"Description"})
        df_all.replace('', 0, inplace=True)  # Replace empty strings
        df_all.fillna(0, inplace=True)        # Replace NaN values
        df_all["Débit en CHF"] = df_all["Débit en CHF"].astype(float)
        df_all["Crédit en CHF"] = df_all["Crédit en CHF"].astype(float)
        df_all["Amount"] = df_all["Débit en CHF"] + df_all["Crédit en CHF"] 
        df_all = df_all.drop(columns = ["Débit en CHF", "Crédit en CHF"])
        df_all["Date"] = pd.to_datetime(df_all['Date'], format='%d.%m.%Y')
        df_all['Date'] = df_all['Date'].dt.strftime('%Y-%m-%d')

        df_all["category"] = "others"
        df_all["sub-category"] = np.nan
        df_all = df_all[["Date","category","Description","Amount"]].copy()
        
        df_all = clean_postfinance(df_all,'csv')

        if df_prev is not None:
            df_all = pd.concat([df_prev, df_all])
    else:
        print("No files from post finance found")        
        if df_prev is not None:
            return df_prev
        else:
            return None

    return df_all


def _write_unmatched_report(person_dir, df_all, idx):
    """Write Exception_csv/unmatched_descriptions.csv: descriptions that matched no flag,
    grouped (digit runs of 4+ collapsed to '#', e.g. 'swiss#'), most frequent first."""
    idx = [i for i in idx if i in df_all.index]
    out = os.path.join(person_dir, "Exception_csv", "unmatched_descriptions.csv")
    if not idx:
        pd.DataFrame(columns=["pattern", "count", "total_amount", "last_date", "example"]).to_csv(out, index=False)
        print("Unmatched descriptions: none")
        return
    d = df_all.loc[idx, ["Date", "Amount", "Description"]].copy()
    d["Description"] = d["Description"].astype(str)
    d["pattern"] = d["Description"].str.replace(r"\d{4,}", "#", regex=True).str.strip()
    rep = d.groupby("pattern").agg(
        count=("Amount", "size"),
        total_amount=("Amount", lambda x: round(pd.to_numeric(x, errors="coerce").sum(), 2)),
        last_date=("Date", "max"),
        example=("Description", "first"),
    ).reset_index()
    rep["abs_total"] = rep["total_amount"].abs()
    rep = rep.sort_values(["count", "abs_total"], ascending=False).drop(columns="abs_total")
    rep.to_csv(out, index=False)
    print(f"Unmatched descriptions: {len(rep)} patterns ({len(d)} rows) -> {out}")

def categorise(person_dir, df_all):
    read_flags(person_dir)
    df_all['category'] = df_all['category'].astype('object')
    df_all.loc[(df_all["Original currency"].notna()) & (df_all["category"].isna()) & (df_all["Original currency"] != "CHF"), 'category'] = "holidays"
    df_all.loc[df_all["category"].isna(), 'category'] = "others"
    unmatched_idx = []  # rows no flag matched and still "others" -> candidates for new flags
    
    for index, row in df_all.iterrows():
        #Salary
        skip = False
        for flag in flag_salary:
            if (flag_match(flag, row["Description"])) & (skip == False):
                df_all.loc[index, "category"] = "salary"
                skip = True
                if flag.lower() != "salary": #Note de frais et voyage rembourse
                    df_all.loc[index, "Description"] = "salary"
                    df_all.loc[index, "category"] = "salary"
        #Investments
        for flag in flag_investments:
            if (flag_match(flag, row["Description"])) & (skip == False):
                df_all.loc[index, "category"] = "investment"
                skip = True
                if "WIR Bank" in df_all.loc[index, "Description"]: 
                    df_all.loc[index, "Description"] = "Viac 3a"
        
        for flag in flag_pillar2a:
            if (flag_match(flag, row["Description"])) & (skip == False):
                df_all.loc[index, "category"] = "pillar2a"
                skip = True
        
        #Housing
        for flag in flag_house:
            if (flag_match(flag, row["Description"])) & (skip == False):
                df_all.loc[index, "category"] = "housing"
                skip = True
        #Taxes
        for flag in flag_taxes:
            if (flag_match(flag, row["Description"])) & (skip == False):
                df_all.loc[index, "category"] = "taxes"
                skip = True

        #Transportation
        for flag in flag_transportation:
            if (flag_match(flag, row["Description"])) & (skip == False):
                df_all.loc[index, "category"] = "transportation"
                skip = True
        #Insurance
        for flag in flag_insurance:
            if (flag_match(flag, row["Description"])) & (skip == False):
                df_all.loc[index, "category"] = "insurance"
                skip = True
        #Subscriptions (streaming, apps, mobile plans...)
        for flag in flag_subscriptions:
            if (flag_match(flag, row["Description"])) & (skip == False):
                df_all.loc[index, "category"] = "subscriptions"
                skip = True
        #Food
        for flag in flag_food:
            if (flag_match(flag, row["Description"])) & (skip == False):
                df_all.loc[index, "category"] = "food"
                skip = True
        #Clothes
        for flag in flag_clothes:
            if (flag_match(flag, row["Description"])) & (skip == False):
                df_all.loc[index, "category"] = "clothes"
                skip = True
        #Other
        for flag in flag_other:
            if (flag_match(flag, row["Description"])) & (skip == False):
                df_all.loc[index, "category"] = "others"
                skip = True
        #Sport
        for flag in flag_sport:
            if (flag_match(flag, row["Description"])) & (skip == False):
                df_all.loc[index, "category"] = "sport"
                skip = True

        #Health
        for flag in flag_health:
            if (flag_match(flag, row["Description"])) & (skip == False):
                df_all.loc[index, "category"] = "health"
                skip = True
        
        #Restaurant
        for flag in flag_restaurant:
            if (flag_match(flag, row["Description"])) & (skip == False):
                df_all.loc[index, "category"] = "restaurant"
                
                for flag_res in flag_holidays: #IF I wrote before doing the neon transfer the subject
                    if flag_match(flag_res, df_all.loc[index, "Subject"]):
                        df_all.loc[index, "Description"] = "Twint"
                        df_all.loc[index, "category"] = "holidays"
                
                for flag_other_lvl2 in flag_other: #IF I wrote before doing the neon transfer the subject
                    if flag_match(flag_other_lvl2, df_all.loc[index, "Subject"]):
                        df_all.loc[index, "Description"] = "Twint_present"
                        df_all.loc[index, "category"] = "others"
                
                for flag_other_lvl2 in flag_sport: #IF I wrote before doing the neon transfer the subject
                    if flag_match(flag_other_lvl2, df_all.loc[index, "Subject"]):
                        df_all.loc[index, "Description"] = "Twint_sport"
                        df_all.loc[index, "category"] = "sport"
                        
                for flag_t in flag_twint:
                    if (flag_t.lower() in df_all.loc[index, "Description"].lower()) & (abs(df_all.loc[index, "Amount"]) <= 110)&(skip==False):  #Twint must be below 200 chf otherwise holidays
                        df_all.loc[index, "Description"] = "Twint"
                        
                    elif (flag_t.lower() in df_all.loc[index, "Description"].lower()) & (abs(df_all.loc[index, "Amount"]) >= 110)&(skip==False):
                        df_all.loc[index, "category"] = "holidays"    
                        df_all.loc[index, "Description"] = "Twint"
    
                if "Uber" in df_all.loc[index, "Description"]:
                    df_all.loc[index, "Description"] = "Uber eat"
                skip = True
        
        #Holidays
        for flag in flag_holidays:
                if (flag_match(flag, row["Description"])) & (skip ==False):
                    skip = True
                    df_all.loc[index, "category"] = "holidays"

        #Entertainment
        for flag in flag_entertainment:
            if (flag_match(flag, row["Description"])) & (skip == False):
                df_all.loc[index, "category"] = "entertainment"
                skip = True
        #Drop rows (swiss card for double counting etc)
        drop_row_start = _personal_config.get("drop_row_start_date", "2022-07-11")
        drop_row_dt = datetime.strptime(drop_row_start, "%Y-%m-%d")
        for flag in flag_drop_row:
            if (flag_match(flag, row["Description"])) & (row["Date"] >= drop_row_dt) & (skip == False):
                df_all = df_all.drop(labels=index, axis=0)
                skip = True

        for flag in flag_pirates:
            if (flag_match(flag, row["Description"])) & (skip == False):
                df_all.loc[index, "category"] = "website"
    
                skip = True

        # Subject rule: a row no description flag matched (still "others") is matched on its
        # Subject (e.g. Neon's "Flight Lisbon"), same keywords and order; categories already set
        # (by a flag or the foreign-currency rule) are never overridden.
        if not skip and index in df_all.index and df_all.loc[index, "category"] == "others":
            subject = str(row.get("Subject", "") or "").strip()
            if subject and subject.lower() != "nan":
                for flag_name, cat_name in SUBJECT_RULE_CATEGORIES:
                    if any(flag_match(f, subject) for f in globals().get(flag_name, [])):
                        df_all.loc[index, "category"] = cat_name
                        skip = True
                        break

        if not skip and index in df_all.index and df_all.loc[index, "category"] == "others":
            unmatched_idx.append(index)

    # snapshot of the unmatched rows as the flags saw them (before exception rules rename or move them)
    unmatched_snapshot = df_all.loc[[i for i in unmatched_idx if i in df_all.index], ["Date", "Amount", "Description"]].copy()

    df_all["Date"] = pd.to_datetime(dict(year=df_all.year, month=df_all.month, day=df_all.Date.dt.day))
    handled = set()
    df_all = apply_exceptions(person_dir, df_all, handled)
    # report only rows that no exception rule renamed or recategorised either
    _write_unmatched_report(person_dir, unmatched_snapshot, [i for i in unmatched_snapshot.index if i not in handled])
    df_all["Date"] = pd.to_datetime(dict(year=df_all.year, month=df_all.month, day=df_all.Date.dt.day))
    #print(df_all[df_all["Description"].str.lower().str.contains("ilham")])

    return df_all

def swisscard(person_dir, df_prev):
    swisscard_dir = os.path.join(person_dir, 'swisscard')
    file_names = [i for i in os.listdir(swisscard_dir) if i[-4:] == ".csv"]

    if file_names:
        df_all = []
        for file_name in file_names:
            df = pd.read_csv(os.path.join(swisscard_dir, file_name), on_bad_lines='skip', sep=',')
            df_all.append(df)

        df_all = pd.concat(df_all)
        df_all = df_all.reset_index(drop=True)
        df_all = df_all.rename(columns={"Transaction date" : "Date","Currency":"Original currency"})
        df_all['Date'] = pd.to_datetime(df_all['Date'],dayfirst = True)

        df_all.loc[:,"category"] = np.nan
        df_all.loc[:,"sub-category"] = np.nan
        df_all.loc[:,"Subject"] = np.nan
        df_all["Amount"] = df_all["Amount"] * -1
        #df_swisscard_all = categorise(df_all)
        df_all = df_all[['Date', 'Amount', 'Original currency', 'Description', 'Subject']]
        df_all['Date'] = df_all['Date'].dt.strftime('%Y-%m-%d')

        if df_prev is not None:
            df_all = pd.concat([df_prev, df_all])
    else:
        print("No files from swisscard found")
        if df_prev is not None:
            return df_prev
        else:
            return None
    return df_all

def read_neon(person_dir):
    neon_dir = os.path.join(person_dir, 'neon')

    file_names = [i for i in os.listdir(neon_dir) if i[-4:] == ".csv"]
    if file_names:
        df_all = []
        for file_name in file_names:
            file_name = os.path.join(neon_dir, file_name)
            df = pd.read_csv(file_name, on_bad_lines='skip', sep=';')
            df_all.append(df)

        df_all = pd.concat(df_all)
        df_all = df_all.reset_index(drop=True)
        df_all["Date"] = pd.to_datetime(df_all['Date'], format='%Y-%m-%d')
        df_all['Date'] = df_all['Date'].dt.strftime('%Y-%m-%d')
        df_all = df_all[['Date', 'Amount', 'Original currency', 'Description', 'Subject', 'Category']]
    else:
        print("No files from neon found")
        return None
    return df_all

def sbb_half_tax(df_all):
    modified_rows = []
    for index, row in df_all[(df_all["category"]=="transportation")&(df_all["Amount"]<=-1600)].iterrows():
        Sbb_amount = row["Amount"] / 10 # make it monthly
        df_all = df_all.drop(labels=index, axis=0)
        row["Date"] = row["Date"] + relativedelta(months=-1)
        for month in range(1,13):
            new_row = row.copy()
            new_row["Date"] = row["Date"] + relativedelta(months=month)
            new_row["Amount"] = Sbb_amount
            new_row["year"] = new_row["Date"].year
            new_row["month"] = new_row["Date"].month
            if new_row["Date"] <= datetime.now(): # do not add if in the future
                modified_rows.append(new_row)
    df_all = pd.concat([df_all, pd.DataFrame(modified_rows)], axis=0, ignore_index=True)
    df_all["Date"] = pd.to_datetime(dict(year=df_all.year, month=df_all.month, day=df_all.Date.dt.day))
    df_all["month"] = df_all["Date"].dt.month
    df_all["year"] = df_all["Date"].dt.year 
    df_all["day"] = df_all["Date"].dt.day
        
    #Add fix and variable categories
    fix_list = ["housing", "transportation", "insurance", "taxes", "subscriptions"]
    df_all.loc[df_all["category"].isin(fix_list),"fix_variable"] = "fix"
    df_all.loc[~df_all["category"].isin(fix_list),"fix_variable"] = "variable"
    return df_all

def find_header(file_path):
    with open(file_path, mode='r', encoding='utf-8') as file:
        reader = csv.reader(file, delimiter=';')  # Use semicolon as delimiter
        header_row_index = None
        for index, row in enumerate(reader):
            if row and row[0].strip().lower() == 'date':  # Adjust based on your actual header
                header_row_index = index
                break
    
    return header_row_index

def process_data(file_path, col_valid="Unnamed: 1"):
    header_row_index = find_header(file_path)
    df = pd.read_csv(file_path, delimiter=',', skiprows=header_row_index)

    df_valid = df[df[col_valid].isna()]
    df_postprocess = df[~(df[col_valid].isna())]

    df_valid = df_valid.drop(columns=[col_valid])
    df_valid.dropna(inplace=True)
    return df_valid, df_postprocess

def process_valid(df_valid):
    data = []
    
    # Iterate over each row in df_valid
    for index, row in df_valid.iterrows():
        # If the row has only one column
        if len(row) == 1:
            # Get the content of the first (and only) column
            cell_value = row.iloc[0].strip()  # Strip leading/trailing whitespace
            
            # Check if there is a semicolon in the cell value
            if ';' not in cell_value:
                continue  # Skip this row if no semicolon
            
            # Split the single string into columns using semicolon
            row = cell_value.split(';')
        
        # Truncate or pad the row to ensure it has exactly 5 elements
        row = row[:5]  # Keep first 5 columns
        while len(row) < 5:  # Pad with None if fewer than 5 columns
            row.append(None)
        
        data.append(row)
    
    # Rebuild the DataFrame using the processed data, keeping the original header
    new_header = df_valid.columns[:5] # Keep first 5 column names from the original
    new_header = new_header[0].split(';')
    df_processed = pd.DataFrame(data, columns=new_header)
    
    return df_processed, new_header

def process_postprocess(df_postprocess, new_header):
    if df_postprocess.shape[1] >= 2:
        df_postprocess['merged'] = df_postprocess.iloc[:, 0].astype(str) + ' ' + df_postprocess.iloc[:, 1].astype(str)        
        df_postprocess = df_postprocess.drop(columns=[df_postprocess.columns[0], df_postprocess.columns[1]])  # Drop first two columns

    data = []
    for index, row in df_postprocess.iterrows():
        new_row = ""
        row_count = 0
        
        for line in row:
            line = line.replace('"', '')
            new_row = new_row + line
            continue
        new_row = new_row.split(';') 

        if len(new_row) < 5:
            print(f"{len(row)} Skipping malformed row: {row}")
            continue  # Skip malformed rows
        
        new_row = new_row[:5] 
        while len(new_row) < 5:
            new_row.append(None)

        data.append(new_row)

    df_processed = pd.DataFrame(data, columns = new_header)
    return df_processed

def read_zkb(person_dir, df_prev):
    zkb_dir = os.path.join(person_dir, 'ZKB')

    file_names = [i for i in os.listdir(zkb_dir) if i[-4:] == ".csv"]
    if file_names:
        df_all = []
        for file_name in file_names:
            file_name = os.path.join(zkb_dir, file_name)
            df = pd.read_csv(file_name, on_bad_lines='skip', sep=';')
            df_all.append(df)

        df_all = pd.concat(df_all)
        df_all = df_all.reset_index(drop=True)
        df_all["Date"] = pd.to_datetime(df_all['Date'], format='%d.%m.%Y')
        df_all.rename(columns = {"Booking text":"Description", "Curr": "Original currency"}, inplace=True)
        df_all["Amount"] = df_all["Credit CHF"].astype(float).fillna(0) - df_all["Debit CHF"].astype(float).fillna(0)
        df_all.drop(columns=["Credit CHF", "Debit CHF","ZKB reference", "Payment purpose", "Details", "Reference number", "Balance CHF","Amount details"], inplace =True)
        df_all["Description"] = df_all["Description"].astype(str)
        df_all['Description'] = df_all['Description'].str.replace(r'Purchase ZKB Visa Debit card no. xxxx \d{4},', '', regex=True).str.strip()
        df_all['Description'] = df_all['Description'].str.replace(r'Debit Standing order:', '', regex=True).str.strip()
        df_all['Description'] = df_all['Description'].str.replace(r'Debit eBill:', '', regex=True).str.strip()
        df_all['Date'] = df_all['Date'].dt.strftime('%Y-%m-%d')

        if df_prev is not None:
            df_all = pd.concat([df_prev, df_all])
    else:
        print("No files from ZKB found")
        if df_prev is not None:
            return df_prev
        else:
            return None
    return df_all

def normalize_descriptions_to_flags(df, person_dir):
    """Replace descriptions with the matching flag keyword (canonical name).
    E.g. 'five spice gmbh' -> 'Five Spice' if 'Five Spice' is in a flag file."""
    flag_dir = os.path.join(person_dir, "Flags")
    if not os.path.exists(flag_dir):
        return df

    # Collect all flag keywords (preserving original case as canonical name)
    all_flags = []
    for filename in os.listdir(flag_dir):
        if filename.endswith(".csv") and filename not in ("flag_drop_row.csv", "flag_twint.csv"):
            path = os.path.join(flag_dir, filename)
            try:
                flags = pd.read_csv(path, header=None)[0].dropna().astype(str).map(str.strip).tolist()
            except pd.errors.EmptyDataError:  # empty flag file
                flags = []
            flags = [f for f in flags if not f.lower().startswith("re:")]  # regex flags have no display name
            all_flags.extend(flags)

    # Sort by length descending so longer/more specific flags match first
    # Only use flags with 6+ chars to avoid short words matching unrelated descriptions
    # Exclude generic category words that would swallow specific restaurant names
    generic_words = {"restaurant", "ristorante", "pizzeria", "gastronomie", "filiale", "korean"}
    all_flags = sorted(
        [f for f in set(all_flags) if len(f) >= 6 and f.lower() not in generic_words],
        key=len, reverse=True
    )

    # Build a mapping: for each description, find the first flag it contains
    def find_canonical(desc):
        desc_lower = desc.lower() if isinstance(desc, str) else ""
        for flag in all_flags:
            if flag.lower() in desc_lower:
                return flag
        return desc

    df['Description'] = df['Description'].map(find_canonical)
    return df


def map_similar_descriptions(df, threshold=80):
    description_to_group = {}
    used = set()
    df['Description'] = df['Description'].str.replace(r'zürich', '', regex=True).str.strip()
    df['Description'] = df['Description'].str.replace(r'gmbh', '', regex=True).str.strip()
    df['Description'] = df['Description'].str.replace(r'restaurant', '', regex=True).str.strip()
    
    for desc in df['Description']:
        if desc not in used:
            # Find matches above the threshold and unpack only match and score
            matches = [(match[0], match[1]) for match in process.extract(
                desc, df['Description'].tolist(), scorer=fuzz.ratio, limit=None
            )]
            
            # Filter matches based on the threshold
            similar_descriptions = [match for match, score in matches if score >= threshold]
            
            representative = desc
            for similar_desc in similar_descriptions:
                description_to_group[similar_desc] = representative
            used.update(similar_descriptions)
    
    df['Description'] = df['Description'].map(description_to_group)
    return df

def ml_categorise_others(df, score_threshold=75):
    """For transactions categorised as 'others', use fuzzy matching against
    known description->category pairs to suggest a better category.
    Only the Description column is updated (suffixed with _ML) to flag it."""
    skip_categories = {"others", "salary", "investment", "pillar2a", "taxes"}
    df_known = df[~df["category"].isin(skip_categories)].copy()
    if df_known.empty:
        return df

    # Build lookup: most common category per description
    cat_lookup = (
        df_known.groupby("Description")["category"]
        .agg(lambda x: x.value_counts().index[0])
        .to_dict()
    )
    known_descs = list(cat_lookup.keys())
    if not known_descs:
        return df

    others_mask = df["category"] == "others"
    for idx in df[others_mask].index:
        desc = str(df.at[idx, "Description"])
        if not desc or desc == "nan":
            continue
        match = process.extractOne(desc, known_descs, scorer=fuzz.ratio)
        if match and match[1] >= score_threshold:
            matched_desc = match[0]
            new_cat = cat_lookup[matched_desc]
            df.at[idx, "category"] = new_cat
            df.at[idx, "Description"] = desc + "_ML"
    return df


def apply_manual_corrections(df_all, person_dir):
    correction_file = os.path.join(person_dir, 'Exception_csv', 'manual_correction.csv')
    if not os.path.exists(correction_file):
        print("No manual_correction.csv found. Skipping.")
        return df_all

    corrections = pd.read_csv(correction_file)
    corrections.columns = corrections.columns.str.strip()
    for col in corrections.select_dtypes(include=["object", "string"]).columns:
        corrections[col] = corrections[col].map(lambda x: x.strip() if isinstance(x, str) else x)

    corrections["year"] = corrections["year"].astype(int)
    corrections["month"] = corrections["month"].astype(int)
    corrections["day"] = pd.to_numeric(corrections["day"], errors='coerce')
    corrections["Amount"] = corrections["Amount"].astype(float)

    df_all["Description"] = df_all["Description"].str.strip()

    for _, row in corrections[corrections["Task"] == "delete_row"].iterrows():
        mask = (df_all["year"] == row["year"]) & (df_all["month"] == row["month"])
        if not pd.isna(row["day"]):
            mask &= df_all["day"] == int(row["day"])
        if not pd.isna(row["Amount"]):
            mask &= df_all["Amount"] == float(row["Amount"])
        if isinstance(row["Description"], str) and row["Description"].strip() != "":
            mask &= df_all["Description"].str.contains(row["Description"].strip(), case=False, na=False)
        before = len(df_all)
        df_all = df_all[~mask]
        print(f"Deleted {before - len(df_all)} rows matching: {row.to_dict()}")

    for _, row in corrections[corrections["Task"] == "add_row"].iterrows():
        day = int(row["day"]) if not pd.isna(row["day"]) else 1
        fix_variable = row['fix_variable'] if not pd.isna(row.get("fix_variable")) else 'variable'
        new_row = {
            "year": int(row["year"]),
            "month": int(row["month"]),
            "day": day,
            "category": row.get("category", "others"),
            "Description": row["Description"],
            "Amount": float(row["Amount"]),
            "fix_variable": fix_variable,
        }
        df_all = pd.concat([df_all, pd.DataFrame([new_row])], ignore_index=True)
        print(f"Added row: {new_row}")

    return df_all


def detect_persons(cwd):
    """Scan InputFiles/ for person folders (any folder containing Flags/ or Initialisation/).
    Excludes 'Common' and 'example_data'."""
    input_dir = os.path.join(cwd, "InputFiles")
    persons = []
    for name in sorted(os.listdir(input_dir)):
        folder = os.path.join(input_dir, name)
        if os.path.isdir(folder) and name not in ("example_data", "COMMON"):
            if os.path.isdir(os.path.join(folder, "Flags")) or os.path.isdir(os.path.join(folder, "Initialisation")):
                persons.append(name)
    return persons if persons else [DEFAULT_PERSON]


def has_common(cwd):
    """Check if a COMMON folder exists with data."""
    common_dir = os.path.join(cwd, "InputFiles", "COMMON")
    return os.path.isdir(common_dir)


def _process_person(cwd, person_name):
    """Run the full pipeline for a single person. Returns (person_name, success)."""
    person_dir = os.path.join(cwd, "InputFiles", person_name)
    datasets_dir = os.path.join(cwd, "datasets")

    # Load personal config for this person
    personal_config = _load_personal_config(person_dir)
    phone_number = personal_config.get("phone_number", "PHONE_NUMBER")

    # Temporarily set globals for functions that rely on them
    global _personal_config, PHONE_NUMBER
    _personal_config = personal_config
    PHONE_NUMBER = phone_number

    df_all = read_neon(person_dir)
    df_all = read_zkb(person_dir, df_all)
    df_all = swisscard(person_dir, df_all)
    df_all = read_postfinance_csv(person_dir, df_all)
    df_all = read_postfinance_xml(person_dir, df_all)

    if df_all is None or df_all.empty:
        # Save empty datasets so downstream code doesn't need to check existence
        person_datasets = os.path.join(datasets_dir, person_name)
        os.makedirs(person_datasets, exist_ok=True)
        pd.DataFrame(columns=["year","month","day","category","fix_variable","Description","Amount","Description_original"]).to_csv(os.path.join(person_datasets, "spent_all.csv"), index=False)
        pd.DataFrame(columns=["year","month","category","fix_variable","Amount"]).to_csv(os.path.join(person_datasets, "spent_category.csv"), index=False)
        pd.DataFrame(columns=["category"]).to_csv(os.path.join(person_datasets, "category.csv"), index=False)
        return person_name, False

    # Deduplicate
    df_all = df_all.drop_duplicates(subset=["Date", "Amount", "Description"], keep="first")

    df_all = initialisation_manual(df_all, person_dir)
    df_all = initialisation_taxes(df_all, person_dir)
    df_all["Date"] = pd.to_datetime(df_all["Date"])
    df_all["month"] = df_all["Date"].dt.month
    df_all["year"] = df_all["Date"].dt.year
    if "category" not in df_all.columns:
        df_all["category"] = np.nan
    if "sub-category" not in df_all.columns:
        df_all["sub-category"] = np.nan
    df_all["Description"] = df_all["Description"].astype(str)
    df_all = categorise(person_dir, df_all)
    df_all = pillar2a(df_all, person_dir)
    df_all = sbb_half_tax(df_all)

    df_all_save = df_all[["year", "month", "day", "category", "fix_variable", "Description", "Amount"]].copy()
    df_all_save = apply_manual_corrections(df_all_save, person_dir)

    df_group = df_all_save.groupby(["year", "month", "category", "fix_variable"], as_index=False)[["Amount"]].sum()

    df_all_save['Description_original'] = df_all_save['Description']
    df_all_save['Description'] = df_all_save['Description'].str.lower()
    df_all_save = normalize_descriptions_to_flags(df_all_save, person_dir)
    df_all_save = map_similar_descriptions(df_all_save, threshold=95)

    # Save per-person datasets
    person_datasets = os.path.join(datasets_dir, person_name)
    os.makedirs(person_datasets, exist_ok=True)
    df_all_save.to_csv(os.path.join(person_datasets, "spent_all.csv"), index=False)
    df_group.to_csv(os.path.join(person_datasets, "spent_category.csv"), index=False)
    pd.DataFrame(df_group["category"].unique(), columns=["category"]).to_csv(os.path.join(person_datasets, "category.csv"), index=False)

    return person_name, len(df_all_save)


def main(cwd):
    _pipeline_messages.clear()
    persons = detect_persons(cwd)
    datasets_dir = os.path.join(cwd, "datasets")
    os.makedirs(datasets_dir, exist_ok=True)

    # Process COMMON if it exists (uses Person_1's flags if COMMON's Flags is empty)
    if has_common(cwd):
        common_dir = os.path.join(cwd, "InputFiles", "COMMON")
        # Check if COMMON has any actual bank data before processing
        common_has_data = any(
            os.path.exists(os.path.join(common_dir, d)) and 
            any(f.endswith('.csv') for f in os.listdir(os.path.join(common_dir, d)))
            for d in ["neon", "swisscard", "ZKB", "Postfinance", "IB", "Degiro"]
            if os.path.exists(os.path.join(common_dir, d))
        )
        if common_has_data:
            common_flags = os.path.join(common_dir, "Flags")
            if not os.path.exists(common_flags) or not os.listdir(common_flags):
                os.makedirs(common_flags, exist_ok=True)
                import shutil
                src_flags = os.path.join(cwd, "InputFiles", persons[0], "Flags")
                for f in os.listdir(src_flags):
                    dst = os.path.join(common_flags, f)
                    if not os.path.exists(dst):
                        shutil.copy2(os.path.join(src_flags, f), dst)
            common_init = os.path.join(common_dir, "Initialisation")
            os.makedirs(common_init, exist_ok=True)
            if not os.path.exists(os.path.join(common_init, "bank_init.csv")):
                # Create bank_init with same start date as Person_1 but zero balances
                src = os.path.join(cwd, "InputFiles", persons[0], "Initialisation", "bank_init.csv")
                start_date = "01/10/2021"
                if os.path.exists(src):
                    df_src = pd.read_csv(src)
                    row = df_src[df_src["Description"] == "Start Date Dashboard"]
                    if not row.empty:
                        start_date = row["Date"].iloc[0]
                with open(os.path.join(common_init, "bank_init.csv"), 'w') as f:
                    f.write("Date,Amount,Original amount,Original currency,Exchange rate,Description,Subject,Category,Tags,Wise,Spaces,category\n")
                    f.write(f"{start_date},,,,,Start Date Dashboard,,,,,,\n")
                    f.write(f"{start_date},0,,,,salary,,salary,,no,no,salary\n")
                    f.write(f"{start_date},0,,,,Degiro,,investment,,no,no,investment\n")
            os.makedirs(os.path.join(common_dir, "Exception_csv"), exist_ok=True)
            _log(f"\n\U0001f3e0 Processing COMMON...")
            name, result = _process_person(cwd, "COMMON")
            if result:
                _log(f"\u2705 COMMON complete: {result} transactions")
            else:
                _log(f"\u26a0\ufe0f No bank data found for COMMON", "warning")

    # Process persons
    if len(persons) == 1:
        name, result = _process_person(cwd, persons[0])
        if result:
            _log(f"\u2705 {name} complete: {result} transactions")
        else:
            _log(f"\u26a0\ufe0f No bank data found for {name}", "warning")
    else:
        with ThreadPoolExecutor(max_workers=len(persons)) as executor:
            futures = {executor.submit(_process_person, cwd, p): p for p in persons}
            for future in as_completed(futures):
                name, result = future.result()
                if result:
                    _log(f"\u2705 {name} complete: {result} transactions")
                else:
                    _log(f"\u26a0\ufe0f No bank data found for {name}", "warning")



if __name__ == "__main__":
    main(cwd)
