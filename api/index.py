import os
import io
import pandas as pd
import yfinance as yf
from dotenv import load_dotenv
from fastapi import FastAPI, UploadFile, File
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

load_dotenv()

app = FastAPI()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# Looks for stocks.xlsx in root folder (../stocks.xlsx) or api/stocks.xlsx
ROOT_EXCEL_PATH = os.path.join(os.path.dirname(BASE_DIR), "stocks.xlsx")
TMP_EXCEL_PATH = "/tmp/stocks.xlsx" if os.name != "nt" else ROOT_EXCEL_PATH



class StockItem(BaseModel):
    symbol: str
    note: str = ""


class DeleteItem(BaseModel):
    symbol: str


def parse_dataframe(df: pd.DataFrame) -> list:
    if df.empty:
        return []
    cols_lower = {str(c).strip().lower(): c for c in df.columns}
    sym_col = next(
        (cols_lower[k] for k in ["symbol", "ticker", "stock", "stocks", "scrip"] if k in cols_lower),
        df.columns[0]
    )
    note_col = next(
        (cols_lower[k] for k in ["note", "notes", "remark", "remarks", "action"] if k in cols_lower),
        None
    )

    items = []
    seen = set()
    for _, row in df.iterrows():
        raw_sym = str(row[sym_col]).replace("\xa0", " ").strip().upper()
        sym = raw_sym.replace(".NS", "").replace(".BO", "").strip()
        if not sym or sym in ("NAN", "NONE", "") or sym in seen:
            continue
        seen.add(sym)

        note_val = ""
        if note_col and pd.notna(row[note_col]):
            note_val = str(row[note_col]).strip()

        items.append({"symbol": sym, "note": note_val})
    return items


def read_watchlist() -> list:
    for path in (TMP_EXCEL_PATH, ROOT_EXCEL_PATH):
        if os.path.exists(path):
            try:
                df = pd.read_excel(path)
                return parse_dataframe(df)
            except Exception as e:
                print(f"Error reading {path}:", e)
    return []


def write_watchlist(watchlist: list):
    try:
        df = pd.DataFrame(
            [{"Symbol": item["symbol"], "Note": item.get("note", "")} for item in watchlist],
            columns=["Symbol", "Note"]
        )
        df.to_excel(TMP_EXCEL_PATH, index=False)
    except Exception as e:
        print("Error writing stocks.xlsx:", e)



@app.get("/", response_class=HTMLResponse)
def serve_home():
    html_path = os.path.join(BASE_DIR, "index.html")
    with open(html_path, "r", encoding="utf-8") as f:
        return f.read()


@app.get("/api/watchlist")
def get_watchlist():
    return read_watchlist()[:3500]


@app.post("/api/watchlist/save")
def save_stock(item: StockItem):
    wl = read_watchlist()
    sym = item.symbol.strip().upper()
    existing = next((s for s in wl if s["symbol"] == sym), None)
    if existing:
        existing["note"] = item.note
    else:
        wl.insert(0, {"symbol": sym, "note": item.note})
    write_watchlist(wl)
    return {"status": "ok"}


@app.post("/api/watchlist/delete")
def delete_stock(item: DeleteItem):
    wl = read_watchlist()
    sym = item.symbol.strip().upper()
    wl = [s for s in wl if s["symbol"] != sym]
    write_watchlist(wl)
    return {"status": "ok"}


@app.post("/api/watchlist/upload")
async def upload_excel(file: UploadFile = File(...)):
    contents = await file.read()
    filename = file.filename.lower()

    try:
        if filename.endswith(".csv"):
            df = pd.read_csv(io.BytesIO(contents))
        elif filename.endswith((".xlsx", ".xls")):
            df = pd.read_excel(io.BytesIO(contents))
        else:
            return {"error": "Unsupported file format. Please upload .xlsx, .xls, or .csv"}
    except Exception as e:
        return {"error": f"Could not read file: {str(e)}"}

    uploaded_items = parse_dataframe(df)
    if not uploaded_items:
        return {"error": "No valid stock symbols found in the file."}

    # Save the uploaded Excel sheet directly as api/stocks.xlsx
    write_watchlist(uploaded_items)
    return {"status": "ok", "added": len(uploaded_items), "watchlist": uploaded_items[:3500]}


@app.get("/api/quotes")
def get_quotes(symbols: str = ""):
    if not symbols:
        return {}
    sym_list = [s.strip().upper() for s in symbols.split(",") if s.strip()]
    ns_tickers = [f"{s}.NS" for s in sym_list]
    quotes = {}

    try:
        df = yf.download(
            tickers=ns_tickers,
            period="5d",
            interval="1d",
            group_by="ticker",
            progress=False,
            threads=True
        )
        if df.empty:
            return quotes

        single_ticker = len(ns_tickers) == 1

        for sym in sym_list:
            ns_sym = f"{sym}.NS"
            try:
                close_series = df["Close"].dropna() if single_ticker else df[ns_sym]["Close"].dropna()
                if len(close_series) >= 2:
                    ltp = float(close_series.iloc[-1])
                    prev = float(close_series.iloc[-2])
                    chg = round(((ltp - prev) / prev) * 100, 2)
                    quotes[sym] = {"ltp": round(ltp, 2), "chg": chg}
                elif len(close_series) == 1:
                    ltp = float(close_series.iloc[-1])
                    quotes[sym] = {"ltp": round(ltp, 2), "chg": 0.0}
            except Exception:
                continue
    except Exception as e:
        print("Quote fetch error:", e)

    return quotes
