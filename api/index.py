import os
import json
import yfinance as yf
from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI()

def get_sheet():
    creds_env = os.getenv("GOOGLE_CREDS_JSON")
    if not creds_env:
        return None
    import gspread
    from google.oauth2.service_account import Credentials
    creds = Credentials.from_service_account_info(
        json.loads(creds_env),
        scopes=["https://googleapis.com", "https://googleapis.com"]
    )
    return gspread.authorize(creds).open("My_Kite_Database")

@app.get("/api/symbols")
def get_all_symbols():
    """Loads all 3,000 symbols & notes from Google Drive / Sheets."""
    db = get_sheet()
    if db:
        rows = db.worksheet("Watchlist").get_all_records()
        return [
            {"symbol": str(r["symbol"]).strip().upper(), "note": str(r.get("note", ""))}
            for r in rows if r.get("symbol")
        ][:3000]

    # Fallback sample list if Google Sheet isn't connected yet
    return [
        {"symbol": "ETERNAL", "note": ""},
        {"symbol": "JIOFIN", "note": "buy"},
        {"symbol": "MOTHERSON", "note": "buy"},
        {"symbol": "ONGC", "note": ""},
        {"symbol": "APTUS", "note": "ok"}
    ]

@app.get("/api/quotes")
def get_batch_quotes(symbols: str):
    """Fetches live prices for a batch of up to 500 NSE stocks within Vercel's 10s limit."""
    raw_list = [s.strip().upper() for s in symbols.split(",") if s.strip()][:500]
    if not raw_list:
        return {}

    nse_tickers = [f"{s}.NS" for s in raw_list]
    df = yf.download(nse_tickers, period="2d", interval="1m", progress=False, threads=True)
    result = {}

    if df.empty:
        return result

    closes = df["Close"]
    for s in raw_list:
        ticker = f"{s}.NS"
        try:
            series = closes[ticker].dropna() if len(nse_tickers) > 1 else closes.dropna()
            if not series.empty:
                ltp = round(float(series.iloc[-1]), 2)
                prev = round(float(series.iloc[0]), 2)
                chg = round(((ltp - prev) / prev) * 100, 2) if prev else 0.0
                result[s] = {"ltp": ltp, "chg": chg}
        except Exception:
            pass

    return result

class NoteReq(BaseModel):
    symbol: str
    note: str

@app.post("/api/note")
def update_note(req: NoteReq):
    db = get_sheet()
    if db:
        ws = db.worksheet("Watchlist")
        cell = ws.find(req.symbol.upper())
        if cell:
            ws.update_cell(cell.row, 2, req.note)
            return {"status": "Saved to Google Drive!"}
    return {"status": "Add GOOGLE_CREDS_JSON in Vercel to save permanently"}
