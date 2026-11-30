import os
import io
from concurrent.futures import ThreadPoolExecutor
import urllib3
import requests
import pandas as pd
from fastapi import FastAPI, UploadFile, File
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

app = FastAPI()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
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
        df.columns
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


def fetch_spark_batch(sym_chunk: list) -> dict:
    """Fetches up to 50 NSE stocks in a SINGLE fast Yahoo Spark HTTP request."""
    tickers = ",".join(f"{s}.NS" for s in sym_chunk)
    url = f"https://yahoo.com{tickers}&range=2d&interval=1d"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    }
    batch_quotes = {}
    try:
        res = requests.get(url, headers=headers, timeout=6, verify=False)
        if res.status_code == 200:
            results = res.json().get("spark", {}).get("result", [])
            for item in results:
                raw_ticker = item.get("symbol", "")
                sym = raw_ticker.replace(".NS", "")
                resp_list = item.get("response", [])
                if not resp_list:
                    continue
                meta = resp_list.get("meta", {})
                ltp = meta.get("regularMarketPrice")
                prev = meta.get("chartPreviousClose") or meta.get("previousClose") or ltp
                if ltp is not None:
                    ltp = round(float(ltp), 2)
                    prev = round(float(prev), 2)
                    chg = round(((ltp - prev) / prev) * 100, 2) if prev else 0.0
                    batch_quotes[sym] = {"ltp": ltp, "chg": chg}
    except Exception as e:
        print("Spark batch error:", e)
    return batch_quotes


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)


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

    write_watchlist(uploaded_items)
    return {"status": "ok", "added": len(uploaded_items), "watchlist": uploaded_items[:3500]}


@app.get("/api/quotes")
def get_quotes(symbols: str = ""):
    if not symbols:
        return {}
    sym_list = [s.strip().upper() for s in symbols.split(",") if s.strip()][:500]
    
    # Split into chunks of 50 symbols per Spark API call
    chunks = [sym_list[i:i + 50] for i in range(0, len(sym_list), 50)]
    quotes = {}

    with ThreadPoolExecutor(max_workers=10) as executor:
        for batch_result in executor.map(fetch_spark_batch, chunks):
            quotes.update(batch_result)

    return quotes
