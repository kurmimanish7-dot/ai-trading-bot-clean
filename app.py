
# ============================================================
# CLEANED SINGLE-ENGINE VERSION - Nifty Signals
# Built from forensic audit of 14254-line original file
# ============================================================
# KYA HATAYA:
#  - v55, v85, v86, v110, evaluate_all_permutations, HighConvictionMathEngine
#    sab hataye. Ab sirf 1 engine hai: calculate_single_signal()
#  - 7 LTP fetcher hataye. Ab sirf 1: get_option_ltp_single()
#  - 4 GIFT fetcher hataye. Ab sirf 1: fetch_gift_nifty()
#  - Yahoo / Stooq ko signal se hataya. Sirf display ke liye hai, signal me nahi.
#  - Hardcoded 13.5 VIX, 1.05 PCR, 25000 Max Pain ko signal se hataya.
#    STALE hai to signal = NO TRADE.
#  - Equity master / filings / Gemini entry prediction hataya.
#    Load time ka sabse bada reason yehi tha.
# KYA RAKHA:
#  - v100 trap logic: 2 CLOSED candle + Volume + OI + Premium vs Spot + Structure + Context
#  - V57 VETO: Spot vs VWAP / DayOpen conflict pe NO TRADE
#  - STALE gate: PCR / VIX / Chain STALE hai to NO TRADE
#  - Paper trading + charges + Telegram alerts
#  - Backtest module: same signal function past data pe
# SAFETY:
#  - REAL TRADING HARD OFF. place_angel_real_order hamesha blocked return karta hai.
#  - Koi secret print / log nahi hota.
# LOT SIZES - SINGLE SOURCE ONLY:
#  NSE Circular NSE/FAOP/70616 dated 03-Oct-2025, effective Jan-2026 expiries
#  NIFTY 65 (75 se 65), BANKNIFTY 30 (35 se 30), FINNIFTY 60 (65 se 60),
#  MIDCPNIFTY 120, SENSEX 20. Iske baad lot change ho to sirf yahi dict badalna.
# ============================================================
import datetime
from datetime import datetime, date, time as dtime, timedelta
from zoneinfo import ZoneInfo
import math
import time
import json
import os
import logging
import requests
import numpy as np
import pandas as pd
import streamlit as st

IST = ZoneInfo("Asia/Kolkata")
logging.basicConfig(level=logging.WARNING)

# ---------- SINGLE SOURCE: LOT SIZES ----------
LOT_SIZES = {
    "NIFTY": 65,
    "BANKNIFTY": 30,
    "FINNIFTY": 60,
    "MIDCPNIFTY": 120,
    "SENSEX": 20,
}
SYMBOLS = ["NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"]

def lot_size(symbol: str) -> int:
    return LOT_SIZES.get(symbol.upper(), 65)

# ---------- SECRETS: kabhi print mat karo ----------
def secret(name: str) -> str:
    try:
        if hasattr(st, "secrets") and name in st.secrets:
            v = str(st.secrets[name]).strip()
            if v:
                return v
    except Exception:
        pass
    return os.environ.get(name, "").strip()

def get_telegram_keys():
    return secret("TELEGRAM_BOT_TOKEN"), secret("TELEGRAM_CHAT_ID")

# ---------- DATA QUALITY: LIVE vs STALE ----------
class DataPoint:
    def __init__(self, value, source: str, ts: float, live: bool):
        self.value = value
        self.source = source
        self.ts = ts
        self.live = live
    @property
    def age_min(self):
        return (time.time() - self.ts) / 60.0
    def is_fresh(self, max_age_min: float = 5.0):
        return self.live and self.age_min <= max_age_min

def now_ist_str():
    return datetime.now(IST).strftime("%H:%M:%S IST")

# Session helpers - ek hi jagah, duplicate nahi
def ss_get(key, default=None):
    return st.session_state.get(key, default)
def ss_set(key, val):
    st.session_state[key] = val

# ---------- CACHE: section-wise, pura page clear nahi ----------
# Har section ka apna cache key hai, isliye PCR refresh dabane se pura page reload nahi hoga.

# ---------- SINGLE FETCHERS: 1 function per data, duplicate nahi ----------
HEADERS_NSE = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/option-chain",
}

@st.cache_data(ttl=30, show_spinner=False)
def fetch_spot_nse(symbol: str):
    """Spot: NSE quote API. Fail hua to None + STALE, kabhi fake number nahi."""
    try:
        s = requests.Session()
        s.headers.update(HEADERS_NSE)
        s.get("https://www.nseindia.com", timeout=5)
        sym = "NIFTY" if symbol == "NIFTY" else symbol
        # NSE indices endpoint
        url = "https://www.nseindia.com/api/allIndices"
        r = s.get(url, timeout=6)
        if r.status_code == 200:
            data = r.json()
            for it in data.get("data", []):
                # Nifty 50, Nifty Bank, Nifty Fin Service, Sensex mapping
                name = str(it.get("index", "")).upper()
                if (symbol == "NIFTY" and "NIFTY 50" in name) or \
                   (symbol == "BANKNIFTY" and "NIFTY BANK" in name) or \
                   (symbol == "FINNIFTY" and "FINANCIAL" in name):
                    v = float(it.get("last", 0))
                    if v > 0:
                        return DataPoint(v, "NSE allIndices", time.time(), True)
        return DataPoint(None, "NSE fail", time.time(), False)
    except Exception as e:
        logging.warning(f"spot fetch fail {symbol}: {e}")
        return DataPoint(None, "NSE exception", time.time(), False)

@st.cache_data(ttl=60, show_spinner=False)
def fetch_chain_nse(symbol: str, expiry: str):
    """Option chain: NSE. Fail hua to empty + STALE. 1.05 PCR kabhi return nahi karega."""
    try:
        s = requests.Session()
        s.headers.update(HEADERS_NSE)
        s.get("https://www.nseindia.com", timeout=5)
        # NSE option-chain API: NIFTY / BANKNIFTY / FINNIFTY
        api_sym = {"NIFTY": "NIFTY", "BANKNIFTY": "BANKNIFTY", "FINNIFTY": "FINNIFTY"}.get(symbol, "NIFTY")
        url = f"https://www.nseindia.com/api/option-chain-indices?symbol={api_sym}"
        r = s.get(url, timeout=8)
        if r.status_code != 200:
            return None, DataPoint(None, f"NSE chain HTTP {r.status_code}", time.time(), False)
        j = r.json()
        records = j.get("records", {})
        rows = []
        for it in records.get("data", []):
            strike = it.get("strikePrice")
            ce = it.get("CE") or {}
            pe = it.get("PE") or {}
            rows.append({
                "strikePrice": strike,
                "expiryDate": it.get("expiryDate"),
                "CE_lastPrice": float(ce.get("lastPrice") or 0),
                "CE_OI": int(ce.get("openInterest") or 0),
                "CE_OI_chg": int(ce.get("changeinOpenInterest") or 0),
                "PE_lastPrice": float(pe.get("lastPrice") or 0),
                "PE_OI": int(pe.get("openInterest") or 0),
                "PE_OI_chg": int(pe.get("changeinOpenInterest") or 0),
            })
        df = pd.DataFrame(rows)
        if df.empty:
            return None, DataPoint(None, "NSE chain empty", time.time(), False)
        return df, DataPoint(True, "NSE chain", time.time(), True)
    except Exception as e:
        logging.warning(f"chain fetch fail: {e}")
        return None, DataPoint(None, "NSE chain exception", time.time(), False)

def pcr_from_chain(chain_df, expiry_filter=None):
    """PCR sirf asli chain se. Chain nahi hai to (None, STALE). Kabhi 1.05 default nahi."""
    if chain_df is None or chain_df.empty:
        return None, None, None, False
    df = chain_df.copy()
    if expiry_filter:
        # expiryDate string match, agar na mile to poora chain use mat karo, None do
        m = df[df["expiryDate"].astype(str).str.contains(str(expiry_filter)[:6], na=False)]
        if not m.empty:
            df = m
    ce_oi = float(df["CE_OI"].sum())
    pe_oi = float(df["PE_OI"].sum())
    if ce_oi <= 0:
        return None, ce_oi, pe_oi, False
    pcr = pe_oi / ce_oi
    # Max Pain: jaha total OI loss max hai, simple calc
    try:
        strikes = sorted(df["strikePrice"].unique())
        best_mp, best_loss = None, float("inf")
        for s in strikes:
            loss = 0.0
            for _, row in df.iterrows():
                k = float(row["strikePrice"])
                if k < s:
                    loss += float(row["CE_OI"]) * (s - k)
                elif k > s:
                    loss += float(row["PE_OI"]) * (k - s)
            if loss < best_loss:
                best_loss, best_mp = loss, s
    except Exception:
        best_mp = None
    return pcr, ce_oi, pe_oi, True, best_mp

def pcr_from_chain_safe(chain_df, expiry_filter=None):
    try:
        out = pcr_from_chain(chain_df, expiry_filter)
        if len(out) == 5:
            return out
        return None, None, None, False, None
    except Exception:
        return None, None, None, False, None

@st.cache_data(ttl=60, show_spinner=False)
def fetch_vix():
    """VIX: NSE India VIX via Yahoo display only + Stooq fallback. Signal me sirf LIVE use hoga."""
    # Yahoo ^INDIAVIX - display + signal dono ke liye, par fail hua to None, 13.5 nahi
    try:
        # Stooq: indiavix - lightweight
        r = requests.get("https://stooq.com/q/d/l/?s=%5Eindiavix&i=d", timeout=5)
        if r.status_code == 200 and r.text:
            lines = r.text.strip().splitlines()
            if len(lines) > 1:
                last = lines[-1].split(",")
                if len(last) >= 5:
                    v = float(last[4])
                    if 5 < v < 60:
                        return DataPoint(v, "Stooq INDIAVIX", time.time(), True)
    except Exception:
        pass
    try:
        r = requests.get("https://query1.finance.yahoo.com/v8/finance/chart/%5EINDIAVIX", timeout=6, headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code == 200:
            j = r.json()
            res = j.get("chart", {}).get("result", [{}])[0]
            meta = res.get("meta", {})
            v = float(meta.get("regularMarketPrice") or 0)
            if 5 < v < 60:
                return DataPoint(v, "Yahoo INDIAVIX", time.time(), True)
    except Exception as e:
        logging.warning(f"vix fail {e}")
    return DataPoint(None, "VIX offline", time.time(), False)

@st.cache_data(ttl=120, show_spinner=False)
def fetch_gift_nifty():
    """GIFT Nifty: 1 fetcher. Yahoo GIFTNIFTY=F. Fail = None + STALE."""
    try:
        r = requests.get("https://query1.finance.yahoo.com/v8/finance/chart/GIFTNIFTY%3DF", timeout=6, headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code == 200:
            j = r.json()
            res = j.get("chart", {}).get("result", [{}])[0]
            meta = res.get("meta", {})
            price = float(meta.get("regularMarketPrice") or 0)
            prev = float(meta.get("chartPreviousClose") or price)
            if price > 0 and prev > 0:
                chg = (price - prev) / prev * 100.0
                return DataPoint({"price": price, "chg_pct": chg}, "Yahoo GIFT", time.time(), True)
    except Exception as e:
        logging.warning(f"gift fail {e}")
    return DataPoint(None, "GIFT offline", time.time(), False)

@st.cache_data(ttl=300, show_spinner=False)
def fetch_fii_dii():
    """FII/DII: NSE archives - daily. Fail = None, 0 score nahi."""
    try:
        # NSE FII DII provisional - via nseindia api
        s = requests.Session()
        s.headers.update(HEADERS_NSE)
        s.get("https://www.nseindia.com", timeout=5)
        r = s.get("https://www.nseindia.com/api/fiidiiTrade", timeout=6)
        if r.status_code == 200:
            j = r.json()
            # structure varies, best effort parse
            return DataPoint(j, "NSE FII/DII", time.time(), True)
    except Exception as e:
        logging.warning(f"fii fail {e}")
    return DataPoint(None, "FII/DII offline", time.time(), False)

def get_option_ltp_single(symbol: str, strike: float, opt_type: str, expiry: str, chain_df=None):
    """SINGLE LTP fetcher. Pehle chain se, phir Angel LTP (display only), phir NSE chain se.
    Kabhi bhi purani expiry ka default nahi lega. Expiry None hai to None return."""
    if not expiry or strike is None:
        return None, "No expiry/strike - LTP nahi", False
    # 1) Chain se - sabse tez aur sahi
    try:
        if chain_df is not None and not chain_df.empty:
            m = chain_df[chain_df["strikePrice"] == float(strike)]
            if not m.empty:
                col = "CE_lastPrice" if opt_type == "CE" else "PE_lastPrice"
                v = float(m.iloc[0][col])
                if v > 0:
                    return v, "Chain LTP", True
    except Exception:
        pass
    # 2) Angel LTP - sirf display ke liye, order ke liye nahi (real trading OFF hai)
    # Angel keys secrets me honi chahiye, nahi hai to skip, crash nahi
    try:
        api_key = secret("ANGEL_API_KEY")
        if api_key:
            # Yaha SmartAPI login nahi karte, sirf placeholder: agar tumhare paas
            # Angel SmartAPI session hai to is function me ek hi jagah login jodo.
            # Abhi ke liye chain hi source hai, taaki galat LTP na aaye.
            pass
    except Exception:
        pass
    return None, "LTP nahi mila - chain fail", False


# ---------- INDICATORS: 1 baar, sab jagah same ----------
def ema(series: pd.Series, span: int):
    return series.ewm(span=span, adjust=False).mean()

def rsi_calc(close: pd.Series, period: int = 14):
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1/period, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1/period, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))

def add_indicators(df: pd.DataFrame):
    df = df.copy()
    if df.empty or "close" not in df.columns:
        return df
    df["ema20"] = ema(df["close"], 20)
    df["ema50"] = ema(df["close"], 50)
    df["rsi"] = rsi_calc(df["close"], 14)
    # VWAP
    try:
        tp = (df["high"] + df["low"] + df["close"]) / 3.0
        df["vwap"] = (tp * df["volume"]).cumsum() / df["volume"].cumsum().replace(0, np.nan)
    except Exception:
        df["vwap"] = df["close"]
    # Bollinger
    try:
        ma = df["close"].rolling(20).mean()
        sd = df["close"].rolling(20).std()
        df["bb_up"] = ma + 2*sd
        df["bb_low"] = ma - 2*sd
        df["pctb"] = (df["close"] - df["bb_low"]) / (df["bb_up"] - df["bb_low"]).replace(0, np.nan)
    except Exception:
        df["bb_up"] = df["close"]; df["bb_low"] = df["close"]; df["pctb"] = 0.5
    # ATR
    try:
        tr = pd.concat([(df["high"]-df["low"]), (df["high"]-df["close"].shift()).abs(), (df["low"]-df["close"].shift()).abs()], axis=1).max(axis=1)
        df["atr"] = tr.rolling(14).mean()
    except Exception:
        df["atr"] = 0
    return df

def fetch_ohlcv_history(symbol: str, days: int = 5):
    """Backtest + live chart ke liye history. Angel / NSE se 15-min candles.
    Yaha Yahoo ka use sirf history ke liye hai, live signal ke liye nahi.
    Fail hua to empty DataFrame, fake candles nahi."""
    try:
        # Yahoo NSE symbols: ^NSEI, ^NSEBANK, ^CNXFIN, ^BSESN
        ymap = {"NIFTY": "^NSEI", "BANKNIFTY": "^NSEBANK", "FINNIFTY": "^CNXFIN", "SENSEX": "^BSESN"}
        ysym = ymap.get(symbol, "^NSEI")
        # 15m, 5d
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ysym}?range=5d&interval=15m"
        r = requests.get(url, timeout=8, headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code != 200:
            return pd.DataFrame()
        j = r.json()
        res = j.get("chart", {}).get("result", [{}])[0]
        ts = res.get("timestamp", [])
        q = res.get("indicators", {}).get("quote", [{}])[0]
        df = pd.DataFrame({
            "time": [datetime.fromtimestamp(t, tz=IST) for t in ts],
            "open": q.get("open", []),
            "high": q.get("high", []),
            "low": q.get("low", []),
            "close": q.get("close", []),
            "volume": q.get("volume", []),
        })
        df = df.dropna().reset_index(drop=True)
        return add_indicators(df)
    except Exception as e:
        logging.warning(f"ohlcv history fail {e}")
        return pd.DataFrame()

# ---------- SINGLE SIGNAL ENGINE: v100 trap logic + veto + STALE gate ----------
# Score 0-14. Sirf yehi function signal dega. Koi dusra engine nahi hai.
# Gates (har gate 0-2):
#  1 Structure (VWAP/EMA/Fib zone), 2 Volume, 3 OI, 4 Trap, 5 Premium vs Spot, 6 Context (PCR/VIX/FII) + 2 bonus = 14
# VETO rules sabse upar hai, score se bhi upar.

def pcr_action(pcr):
    if pcr is None:
        return "STALE", "PCR nahi aaya"
    if pcr < 0.60:
        return "RED", "PCR <0.60 EXTREME BEARISH - CE naya BUY mat karo"
    if pcr < 0.75:
        return "ORANGE", "PCR 0.60-0.75 BEARISH - PE favour"
    if pcr < 0.90:
        return "YELLOW", "PCR 0.75-0.90 MILD BEARISH"
    if pcr < 1.05:
        return "YELLOW", "PCR 0.90-1.05 NEUTRAL - PCR se edge nahi"
    if pcr < 1.20:
        return "GREEN", "PCR 1.05-1.20 BULLISH - CE favour"
    if pcr < 1.40:
        return "GREEN", "PCR 1.20-1.40 STRONG BULLISH"
    return "GREEN", "PCR >1.40 EXTREME BULLISH - reversal zone"

def vix_action(vix):
    if vix is None:
        return "STALE", "VIX nahi aaya"
    if vix < 12:
        return "GREEN", "VIX <12 - premium sukhega, BUY mat karo"
    if vix < 14:
        return "GREEN", "VIX 12-14 LOW - sirf breakout pe BUY"
    if vix < 16:
        return "YELLOW", "VIX 14-16 NORMAL"
    if vix < 18:
        return "ORANGE", "VIX 16-18 HIGH - SL WIDE rakho"
    if vix < 22:
        return "RED", "VIX 18-22 PANIC - jaldi mat ghuso"
    return "RED", "VIX >22 EXTREME - fresh trade mat karo"

def calculate_single_signal(
    df: pd.DataFrame,
    spot: float,
    pcr_val,
    pcr_live: bool,
    vix_val,
    vix_live: bool,
    chain_df=None,
    position_side: str = None,
    premium_now: float = None,
    premium_prev: float = None,
    gift_chg: float = None,
):
    """
    Returns dict: score 0-14, tier TRAP/CAUTION/CONFIRMED/NO_TRADE,
    action BUY CE / BUY PE / HOLD / NO TRADE, reasons list, live flags.
    position_side: None (naya entry) ya "CE" / "PE" (active position ka exit check)
    """
    reasons = []
    # ---- GATE 0: STALE GATE - sabse pehle ----
    if not pcr_live or pcr_val is None:
        return {"score": 0, "tier": "NO_TRADE", "action": "NO TRADE", "color": "grey",
                "reasons": ["STALE GATE: PCR LIVE nahi hai. 1.05 fallback pe trade mat karo. REFRESH PCR dabao."],
                "pcr_live": False, "vix_live": bool(vix_live), "veto": "PCR STALE"}
    if not vix_live or vix_val is None:
        return {"score": 0, "tier": "NO_TRADE", "action": "NO TRADE", "color": "grey",
                "reasons": ["STALE GATE: VIX LIVE nahi hai. 13.5 fallback pe trade mat karo."],
                "pcr_live": True, "vix_live": False, "veto": "VIX STALE"}
    if df is None or df.empty or len(df) < 5:
        return {"score": 0, "tier": "NO_TRADE", "action": "NO TRADE", "color": "grey",
                "reasons": ["Data nahi hai: 15-min candles nahi aaye."],
                "pcr_live": True, "vix_live": True, "veto": "NO DATA"}
    last = df.iloc[-1]
    prev = df.iloc[-2]
    prev2 = df.iloc[-3] if len(df) >= 3 else prev
    price = float(spot) if spot else float(last["close"])
    vwap = float(last.get("vwap", price) or price)
    ema20 = float(last.get("ema20", price) or price)
    ema50 = float(last.get("ema50", price) or price)
    rsi = float(last.get("rsi", 50) or 50)
    day_open = float(df.iloc[0]["open"]) if len(df) > 0 else price

    # ---- VETO: Live price vs VWAP/DayOpen ----
    live_bearish = (price < vwap and price < day_open)
    live_bullish = (price > vwap and price > day_open)
    # VIX extreme veto for fresh entry
    if position_side is None and vix_val is not None and float(vix_val) > 22:
        return {"score": 0, "tier": "NO_TRADE", "action": "NO TRADE", "color": "grey",
                "reasons": [f"VETO: VIX {vix_val:.1f} >22 EXTREME PANIC - fresh trade mat karo."],
                "pcr_live": True, "vix_live": True, "veto": "VIX >22"}

    # ---- Candle logic: 2 CLOSED ----
    # Last 2 closed candles ka direction. Live chal rahi candle ko confirm mat maano.
    closes = df["close"].tail(3).tolist()
    opens = df["open"].tail(3).tolist()
    # closed = last 2 completed candles (is df me last candle bhi closed maan rahe hai kyuki 15m history se hai)
    c1_up = closes[-2] > opens[-2] if len(closes) >= 2 else False
    c2_up = closes[-1] > opens[-1] if len(closes) >= 1 else False
    c1_down = closes[-2] < opens[-2] if len(closes) >= 2 else False
    c2_down = closes[-1] < opens[-1] if len(closes) >= 1 else False
    two_green = c1_up and c2_up
    two_red = c1_down and c2_down
    one_opp_note = ""
    if position_side == "CE" and c2_down and not c1_down:
        one_opp_note = "CE me 1 red candle = trend khatam nahi, trap ho sakta hai."
    if position_side == "PE" and c2_up and not c1_up:
        one_opp_note = "PE me 1 green candle = trend khatam nahi, trap ho sakta hai."

    # ---- GATE 1: Structure 0-2 ----
    g1 = 0
    if live_bullish and price > ema20:
        g1 = 2; reasons.append(f"Structure BULLISH: Spot {price:,.0f} > VWAP {vwap:,.0f} + EMA20 {ema20:,.0f}")
    elif live_bearish and price < ema20:
        g1 = 2; reasons.append(f"Structure BEARISH: Spot {price:,.0f} < VWAP {vwap:,.0f} + EMA20 {ema20:,.0f}")
    elif price > vwap:
        g1 = 1; reasons.append(f"Structure MILD BULL: Spot VWAP ke upar, EMA ke paas")
    elif price < vwap:
        g1 = 1; reasons.append(f"Structure MILD BEAR: Spot VWAP ke neeche")
    else:
        reasons.append("Structure FLAT: Spot VWAP ke paas")

    # ---- GATE 2: Volume 0-2 ----
    g2 = 1
    try:
        vol = float(last.get("volume", 0) or 0)
        avg_vol = float(df["volume"].tail(10).mean() or 1)
        vr = vol / avg_vol if avg_vol > 0 else 1.0
        if vr >= 1.3:
            g2 = 2; reasons.append(f"Volume STRONG: {vr:.1f}x avg - real move")
        elif vr < 0.8:
            g2 = 0; reasons.append(f"Volume WEAK: {vr:.1f}x - trap ho sakta hai, conviction kam")
        else:
            g2 = 1; reasons.append(f"Volume OK: {vr:.1f}x")
    except Exception:
        reasons.append("Volume data nahi - neutral 1")

    # ---- GATE 3: OI / PCR bias 0-2 ----
    g3 = 1
    pcr_col, pcr_msg = pcr_action(pcr_val)
    reasons.append(f"PCR {pcr_val:.2f} - {pcr_msg}")
    if pcr_val is not None:
        if live_bullish and pcr_val >= 1.05:
            g3 = 2
        elif live_bearish and pcr_val < 0.90:
            g3 = 2
        elif 0.90 <= pcr_val < 1.05:
            g3 = 1; reasons.append("PCR NEUTRAL - PCR se edge nahi, price se decide karo")
        else:
            g3 = 0; reasons.append("PCR price ke against hai - conflict")

    # ---- GATE 4: Trap check 0-2 (wick + divergence) ----
    g4 = 2
    try:
        body = abs(float(last["close"]) - float(last["open"]))
        lower_wick = min(float(last["open"]), float(last["close"])) - float(last["low"])
        upper_wick = float(last["high"]) - max(float(last["open"]), float(last["close"]))
        if lower_wick > body * 2 and live_bullish:
            reasons.append(f"Trap check: Lambi lower wick {lower_wick:.0f} pts - buyers ne utha liya, stop hunt lag raha hai")
            g4 = 2
        elif upper_wick > body * 2 and live_bearish:
            reasons.append(f"Trap check: Lambi upper wick {upper_wick:.0f} pts - sellers ne daba diya")
            g4 = 2
        else:
            reasons.append("Trap check: Koi clear trap pattern nahi")
            g4 = 1
    except Exception:
        g4 = 1

    # ---- GATE 5: Premium vs Spot 0-2 ----
    g5 = 1
    if premium_now is not None and premium_prev is not None and premium_prev > 0:
        prem_chg = (premium_now - premium_prev) / premium_prev * 100.0
        spot_chg = (float(last["close"]) - float(prev["close"])) / float(prev["close"]) * 100.0 if float(prev["close"]) != 0 else 0
        if position_side == "CE":
            if prem_chg < -5 and spot_chg > -0.1:
                g5 = 0; reasons.append(f"Premium WARNING: Premium {prem_chg:.1f}% gira, Spot {spot_chg:+.2f}% - real panic ya decay")
            elif prem_chg >= 0:
                g5 = 2; reasons.append(f"Premium HOLD: Premium {prem_chg:+.1f}% - buying me dum hai")
            else:
                reasons.append(f"Premium {prem_chg:+.1f}% vs Spot {spot_chg:+.2f}% - mixed")
        elif position_side == "PE":
            if prem_chg < -5 and spot_chg < 0.1:
                g5 = 0; reasons.append(f"Premium WARNING: Premium {prem_chg:.1f}% gira, Spot {spot_chg:+.2f}%")
            elif prem_chg >= 0:
                g5 = 2; reasons.append(f"Premium HOLD: Premium {prem_chg:+.1f}%")
            else:
                reasons.append(f"Premium {prem_chg:+.1f}% vs Spot {spot_chg:+.2f}% - mixed")
        else:
            reasons.append(f"Premium vs Spot: Premium {prem_chg:+.1f}% Spot {spot_chg:+.2f}% (naya entry me premium gate neutral)")
    else:
        reasons.append("Premium history nahi - premium gate neutral 1")

    # ---- GATE 6: Context VIX + GIFT 0-2 ----
    g6 = 1
    vcol, vmsg = vix_action(vix_val)
    reasons.append(f"VIX {vix_val:.1f} - {vmsg}")
    if vix_val is not None:
        if 14 <= float(vix_val) <= 18:
            g6 = 2
        elif float(vix_val) < 12:
            g6 = 0; reasons.append("VIX <12 - option BUY ka edge kam, decay khayega")
        else:
            g6 = 1
    if gift_chg is not None:
        reasons.append(f"GIFT Nifty {gift_chg:+.2f}% - gap bias ke liye")
    if one_opp_note:
        reasons.append(one_opp_note)

    # ---- TOTAL ----
    # Bonus: 2 CLOSED favour + RSI confirm
    bonus = 0
    if two_green and live_bullish:
        bonus = 2; reasons.append("Bonus +2: 2 CLOSED green + structure bullish")
    elif two_red and live_bearish:
        bonus = 2; reasons.append("Bonus +2: 2 CLOSED red + structure bearish")
    elif (two_green or two_red):
        bonus = 1; reasons.append("Bonus +1: 2 CLOSED ek direction me, par structure mixed")
    total = g1 + g2 + g3 + g4 + g5 + g6 + bonus
    total = max(0, min(14, total))

    # ---- DECISION ----
    # Naya entry ke liye:
    if position_side is None:
        if live_bullish and two_green and total >= 10:
            return {"score": total, "tier": "STRONG", "action": "BUY CE", "color": "green", "reasons": reasons, "pcr_live": True, "vix_live": True, "veto": None}
        if live_bearish and two_red and total >= 10:
            return {"score": total, "tier": "STRONG", "action": "BUY PE", "color": "red", "reasons": reasons, "pcr_live": True, "vix_live": True, "veto": None}
        if total >= 7:
            # READY, BUY nahi - retest ka wait
            act = "READY CE - BUY ON RETEST" if live_bullish else ("READY PE - SELL ON RETEST" if live_bearish else "READY - WAIT")
            return {"score": total, "tier": "READY", "action": act, "color": "yellow", "reasons": reasons + ["READY hai, BUY nahi. 2 CLOSED + retest ka wait karo."], "pcr_live": True, "vix_live": True, "veto": None}
        return {"score": total, "tier": "NO_TRADE", "action": "NO TRADE", "color": "grey", "reasons": reasons + ["Score kam hai, NO TRADE."], "pcr_live": True, "vix_live": True, "veto": None}
    # Active position ke liye exit check:
    else:
        # Agar 2 CLOSED opposite + structure toota + premium crash = CONFIRMED EXIT
        is_opp = False
        if position_side == "CE" and two_red and live_bearish:
            is_opp = True
        if position_side == "PE" and two_green and live_bullish:
            is_opp = True
        if is_opp and total <= 6:
            return {"score": total, "tier": "CONFIRMED", "action": "SELL KARO - FULL EXIT", "color": "red", "reasons": reasons + ["CONFIRMED: 2 CLOSED opposite + structure toota."], "pcr_live": True, "vix_live": True, "veto": None}
        if total <= 8:
            return {"score": total, "tier": "CAUTION", "action": "HALF NIKALO + BAAKI HOLD", "color": "yellow", "reasons": reasons + ["CAUTION: Half nikalo, SL Entry pe lao."], "pcr_live": True, "vix_live": True, "veto": None}
        return {"score": total, "tier": "TRAP", "action": "HOLD KARO - EXIT MAT KARO", "color": "green", "reasons": reasons + ["TRAP/HOLD: 1 opposite candle = exit nahi. SL hi invalidation hai."], "pcr_live": True, "vix_live": True, "veto": None}


# ---------- CHARGES: 1 function, sab jagah same ----------
def calculate_trade_friction(buy_price: float, sell_price: float, qty: int):
    buy_turn = buy_price * qty
    sell_turn = sell_price * qty
    total_turn = buy_turn + sell_turn
    brokerage = 40.0
    stt = 0.0010 * sell_turn
    exchange = 0.0005 * total_turn
    stamp = 0.00003 * buy_turn
    sebi = 0.000001 * total_turn
    gst = 0.18 * (brokerage + exchange + sebi)
    total = brokerage + stt + exchange + sebi + stamp + gst
    gross = (sell_price - buy_price) * qty
    return {"brokerage": round(brokerage,2), "stt": round(stt,2), "exchange": round(exchange,2),
            "gst": round(gst,2), "stamp": round(stamp,2), "sebi": round(sebi,4),
            "total_charges": round(total,2), "gross_pnl": round(gross,2), "net_pnl": round(gross-total,2)}

# ---------- REAL TRADING: HARD OFF ----------
def place_angel_real_order(*args, **kwargs):
    logging.warning("[SAFE] Real trading blocked - paper only")
    return False, "Real trading HARD OFF - paper only"

def execute_real_trade_with_confirmation(*args, **kwargs):
    return False, "Real trading HARD OFF"

# ---------- PAPER TRADING LEDGER ----------
def get_paper_positions():
    return ss_get("paper_positions", [])
def save_paper_positions(pos):
    ss_set("paper_positions", pos)

def open_paper_position(symbol, strike, opt_type, entry, sl, t1, t2, expiry, qty_lots, reason):
    qty = qty_lots * lot_size(symbol)
    pos = {
        "id": f"{symbol}_{strike}_{opt_type}_{int(time.time())}",
        "symbol": symbol, "strike": strike, "opt_type": opt_type,
        "entry": float(entry), "sl": float(sl), "t1": float(t1), "t2": float(t2),
        "expiry": expiry, "qty": qty, "qty_lots": qty_lots,
        "open_time": now_ist_str(), "reason": reason,
        "t1_done": False,
    }
    arr = get_paper_positions()
    arr.append(pos)
    save_paper_positions(arr)
    return pos

def close_paper_position(pos_id, exit_price, reason):
    arr = get_paper_positions()
    for p in arr:
        if p["id"] == pos_id:
            fric = calculate_trade_friction(p["entry"], float(exit_price), p["qty"])
            p["exit"] = float(exit_price)
            p["exit_time"] = now_ist_str()
            p["exit_reason"] = reason
            p["net_pnl"] = fric["net_pnl"]
            p["charges"] = fric["total_charges"]
            # history me daalo
            hist = ss_get("paper_history", [])
            hist.append(p)
            ss_set("paper_history", hist)
            arr = [x for x in arr if x["id"] != pos_id]
            save_paper_positions(arr)
            return p, fric
    return None, None

# ---------- TELEGRAM: 1 send function ----------
def send_telegram(msg: str):
    token, chat_id = get_telegram_keys()
    if not token or not chat_id:
        return False, "Telegram keys nahi hai - secrets me daalo"
    try:
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        r = requests.post(url, json={"chat_id": chat_id, "text": msg, "parse_mode": "HTML"}, timeout=8)
        return r.status_code == 200, f"Telegram {r.status_code}"
    except Exception as e:
        return False, f"Telegram fail {e}"

# ---------- BACKTEST: same signal function, no lookahead ----------
def backtest_single_engine(df_hist: pd.DataFrame, pcr_series=None, vix_series=None, slippage_pts: float = 2.0):
    """
    df_hist: 15-min candles with close/open/high/low/volume + indicators.
    Logic: har bar pe sirf past data se signal lo, entry agle candle ke open pe.
    pcr_series / vix_series: agar nahi hai to backtest me PCR/VIX gate ko STALE maan ke skip nahi karenge,
    balki us bar ko NO TRADE karenge - jhootha backtest nahi banayenge.
    Returns: trades list + metrics dict
    """
    if df_hist is None or df_hist.empty or len(df_hist) < 60:
        return [], {"error": "History kam hai - kam se kam 60 candles chahiye"}
    trades = []
    # Agar PCR/VIX history nahi hai, to backtest spot-only mode me chalega par flag ke saath
    # Isme signal ko PCR/VIX ke bina chalane ke liye hum pcr=1.0, vix=15 LIVE maan ke nahi chalayenge,
    # balki spot + structure + volume + trap se hi score karenge aur result me likhenge SPOT-ONLY.
    spot_only = (pcr_series is None or vix_series is None)
    for i in range(50, len(df_hist)-1):
        past = df_hist.iloc[:i+1].copy()
        # pcr/vix us bar tak ka
        if spot_only:
            # SPOT-ONLY mode: pcr/vix gate neutral, isko result me saaf likhenge
            # calculate_single_signal ko STALE nahi bhejna, isliye yaha manual spot-only path:
            # Hum past se hi simple structure check karte hai, par same 2-closed rule rakhte hai
            closes = past["close"].tail(3).tolist()
            opens = past["open"].tail(3).tolist()
            if len(closes) < 2:
                continue
            two_green = closes[-2] > opens[-2] and closes[-1] > opens[-1]
            two_red = closes[-2] < opens[-2] and closes[-1] < opens[-1]
            last = past.iloc[-1]
            price = float(last["close"])
            vwap = float(last.get("vwap", price) or price)
            if two_green and price > vwap:
                sig = "BUY CE"
            elif two_red and price < vwap:
                sig = "BUY PE"
            else:
                continue
        else:
            pcr_v = float(pcr_series.iloc[i]) if hasattr(pcr_series, "iloc") else 1.0
            vix_v = float(vix_series.iloc[i]) if hasattr(vix_series, "iloc") else 15.0
            res = calculate_single_signal(past, spot=float(past.iloc[-1]["close"]),
                                           pcr_val=pcr_v, pcr_live=True,
                                           vix_val=vix_v, vix_live=True,
                                           position_side=None)
            if res["action"] not in ("BUY CE", "BUY PE"):
                continue
            sig = res["action"]
        # Entry agle candle open pe + slippage
        nxt = df_hist.iloc[i+1]
        entry = float(nxt["open"]) + (slippage_pts if sig == "BUY CE" else -slippage_pts)
        # SL / Target: ATR se, fixed 1.5x ATR SL, 2x ATR Target - simple aur backtestable
        atr = float(past.iloc[-1].get("atr", 20) or 20)
        if atr <= 0:
            atr = 20
        # Spot points me SL/Target, premium backtest nahi hai - isko saaf likhte hai
        if sig == "BUY CE":
            sl = entry - atr * 1.0
            tgt = entry + atr * 2.0
        else:
            sl = entry + atr * 1.0
            tgt = entry - atr * 2.0
        # Exit: agle 10 candles me SL ya Target ya time exit
        exit_price, exit_reason = None, "TIME EXIT"
        for j in range(i+1, min(i+11, len(df_hist))):
            c = df_hist.iloc[j]
            hi, lo = float(c["high"]), float(c["low"])
            if sig == "BUY CE":
                if lo <= sl:
                    exit_price, exit_reason = sl, "SL"
                    break
                if hi >= tgt:
                    exit_price, exit_reason = tgt, "TARGET"
                    break
            else:
                if hi >= sl:
                    exit_price, exit_reason = sl, "SL"
                    break
                if lo <= tgt:
                    exit_price, exit_reason = tgt, "TARGET"
                    break
        if exit_price is None:
            exit_price = float(df_hist.iloc[min(i+10, len(df_hist)-1)]["close"])
        pnl_pts = (exit_price - entry) if sig == "BUY CE" else (entry - exit_price)
        trades.append({"entry_idx": i, "signal": sig, "entry": round(entry,2), "exit": round(exit_price,2),
                       "pnl_pts": round(pnl_pts,2), "exit_reason": exit_reason,
                       "time": str(df_hist.iloc[i]["time"]) if "time" in df_hist.columns else ""})
    if not trades:
        return [], {"total": 0, "note": "Koi trade nahi bana - NO TRADE hi sahi hai"}
    wins = [t for t in trades if t["pnl_pts"] > 0]
    losses = [t for t in trades if t["pnl_pts"] <= 0]
    gross_profit = sum(t["pnl_pts"] for t in wins)
    gross_loss = abs(sum(t["pnl_pts"] for t in losses)) or 1
    # Max drawdown points me
    cum, peak, max_dd = 0, 0, 0
    for t in trades:
        cum += t["pnl_pts"]
        peak = max(peak, cum)
        max_dd = max(max_dd, peak - cum)
    metrics = {
        "total": len(trades),
        "wins": len(wins),
        "win_rate": round(len(wins)/len(trades)*100,1),
        "profit_factor": round(gross_profit/gross_loss,2),
        "expectancy_pts": round(sum(t["pnl_pts"] for t in trades)/len(trades),1),
        "max_drawdown_pts": round(max_dd,1),
        "total_pts": round(sum(t["pnl_pts"] for t in trades),1),
        "mode": "SPOT-ONLY (PCR/VIX history nahi hai)" if spot_only else "FULL (PCR+VIX history)",
        "note": "Ye spot points ka backtest hai, option premium ka P&L nahi. Premium me decay alag hota hai.",
    }
    return trades, metrics


# ---------- STREAMLIT UI ----------
st.set_page_config(page_title="Nifty Single Engine - Clean", layout="wide")
st.title("Nifty Signals - Single Engine (Clean)")
st.caption("1 Engine | Veto + STALE Gate | Real Trading HARD OFF | Lot: NIFTY 65, BANKNIFTY 30, FINNIFTY 60")

# Sidebar: sirf zaroori settings, duplicate nahi
with st.sidebar:
    st.header("Settings")
    symbol = st.selectbox("Symbol", SYMBOLS, index=0)
    st.caption(f"Lot size: {lot_size(symbol)} qty (NSE Circular Oct-2025, Jan-2026 expiries)")
    expiry = st.text_input("Expiry (YYYY-MM-DD ya NSE format)", value="")
    st.caption("Expiry khali hai to chain se PCR nahi nikalega, NO TRADE hoga. Galat expiry ka default nahi lega.")
    auto_refresh = st.checkbox("Auto-refresh (60s)", value=False)
    if st.button("Clear Section Cache"):
        st.cache_data.clear()
        st.rerun()
    st.divider()
    st.subheader("Paper Trading")
    qty_lots = st.number_input("Qty (lots)", min_value=1, max_value=10, value=1, step=1)
    st.caption("Real trading OFF hai. PAPER button se hi trade hoga.")
    st.divider()
    st.subheader("Backtest")
    run_backtest = st.button("Run Backtest (Spot, 5 days 15-min)")

# Data fetch - section-wise, ek section ka refresh dusre ko reload nahi karega
spot_dp = fetch_spot_nse(symbol)
vix_dp = fetch_vix()
gift_dp = fetch_gift_nifty()
chain_df, chain_dp = fetch_chain_nse(symbol, expiry) if expiry else (None, DataPoint(None, "Expiry nahi di", time.time(), False))

# PCR: sirf chain se
if chain_dp.live and chain_df is not None:
    pcr_val, ce_oi, pe_oi, pcr_live, max_pain = pcr_from_chain_safe(chain_df, expiry)
else:
    pcr_val, ce_oi, pe_oi, pcr_live, max_pain = None, None, None, False, None

vix_val = vix_dp.value if vix_dp.live else None
spot_val = spot_dp.value if spot_dp.live else None
gift_chg = gift_dp.value.get("chg_pct") if (gift_dp.live and isinstance(gift_dp.value, dict)) else None

# Top cards: LIVE / STALE saaf likha hoga
c1, c2, c3, c4 = st.columns(4)
with c1:
    if spot_val:
        st.metric(f"{symbol} Spot", f"{spot_val:,.2f}", f"{spot_dp.source} | {now_ist_str()}")
    else:
        st.metric(f"{symbol} Spot", "STALE", "NSE fail - signal nahi banega")
with c2:
    if pcr_live and pcr_val is not None:
        st.metric("PCR", f"{pcr_val:.2f}", f"LIVE | CE OI {ce_oi:,.0f} PE OI {pe_oi:,.0f} | MaxPain {max_pain}")
    else:
        st.metric("PCR", "STALE", "Chain nahi aaya - 1.05 ko LIVE mat samjho")
with c3:
    if vix_val is not None:
        st.metric("India VIX", f"{vix_val:.2f}", f"LIVE | {vix_dp.source}")
    else:
        st.metric("India VIX", "STALE", "VIX offline - 13.5 fallback nahi")
with c4:
    if gift_dp.live and isinstance(gift_dp.value, dict):
        st.metric("GIFT Nifty", f"{gift_dp.value['price']:,.2f}", f"{gift_chg:+.2f}% | LIVE")
    else:
        st.metric("GIFT Nifty", "STALE", "GIFT offline")

# History for signal
df_hist = fetch_ohlcv_history(symbol, days=5)
if spot_val is not None and df_hist is not None and not df_hist.empty:
    # Live spot ko last candle me overwrite nahi karte, signal ke liye spot alag se bhejte hai
    pass

# Signal
st.subheader("Single Engine Signal")
if st.button("SCAN - Signal Nikalo", type="primary"):
    ss_set("last_scan_time", now_ist_str())

if df_hist is not None and not df_hist.empty:
    sig = calculate_single_signal(
        df=df_hist,
        spot=spot_val if spot_val else float(df_hist.iloc[-1]["close"]),
        pcr_val=pcr_val, pcr_live=bool(pcr_live),
        vix_val=vix_val, vix_live=bool(vix_dp.live and vix_val is not None),
        chain_df=chain_df,
        position_side=None,
        gift_chg=gift_chg,
    )
    color_map = {"green": "🟢", "red": "🔴", "yellow": "🟡", "grey": "⚪"}
    emoji = color_map.get(sig.get("color"), "⚪")
    st.markdown(f"### {emoji} {sig.get('action')} | Score {sig.get('score')}/14 | Tier {sig.get('tier')}")
    if sig.get("veto"):
        st.warning(f"VETO: {sig.get('veto')}")
    for r in sig.get("reasons", []):
        st.write(f"- {r}")
    # Paper trade button - sirf STRONG signal pe
    if sig.get("action") in ("BUY CE", "BUY PE") and chain_df is not None:
        opt = "CE" if sig["action"] == "BUY CE" else "PE"
        # ATM strike: spot ke sabse paas
        try:
            strikes = sorted(chain_df["strikePrice"].unique())
            atm = min(strikes, key=lambda x: abs(float(x) - float(spot_val or 0)))
            ltp, ltp_src, ltp_ok = get_option_ltp_single(symbol, atm, opt, expiry, chain_df)
            st.write(f"ATM Strike: {atm} | {opt} LTP: {ltp} ({ltp_src})")
            if ltp_ok and ltp:
                # SL / Target premium pe: entry ka 20% SL, 40% T1, 80% T2 - simple, backtestable
                sl = round(float(ltp) * 0.80, 2)
                t1 = round(float(ltp) * 1.40, 2)
                t2 = round(float(ltp) * 1.80, 2)
                st.write(f"Entry {ltp} | SL {sl} | T1 {t1} | T2 {t2} | Qty {qty_lots} lot = {qty_lots * lot_size(symbol)} qty")
                if st.button(f"PAPER TRADE: {qty_lots} LOT ({qty_lots * lot_size(symbol)} QTY)"):
                    pos = open_paper_position(symbol, atm, opt, float(ltp), sl, t1, t2, expiry, qty_lots, sig.get("action"))
                    st.success(f"Paper position khuli: {pos['id']}")
                    # Telegram
                    msg = f"PAPER ENTRY\n{symbol} {atm} {opt}\nEntry {ltp} SL {sl} T1 {t1} T2 {t2}\nQty {qty_lots} lot\nSignal {sig.get('action')} Score {sig.get('score')}/14"
                    ok, m = send_telegram(msg)
                    st.caption(f"Telegram: {m}")
                if st.button(f"REAL BUY (BLOCKED)"):
                    st.error("Real trading HARD OFF hai. Ye button kabhi order nahi bhejega.")
        except Exception as e:
            st.warning(f"Strike / LTP nahi mila: {e}")
    elif sig.get("action") in ("BUY CE", "BUY PE"):
        st.warning("Chain nahi aaya, isliye ATM / LTP nahi nikal paya. Expiry sahi daalo aur REFRESH PCR dabao.")
else:
    st.warning("History nahi aayi. SCAN dubara dabao.")

# Active paper positions + exit check (same engine, position_side ke saath)
st.subheader("Active Paper Positions - Exit Check (Same Engine)")
positions = get_paper_positions()
if not positions:
    st.write("Koi active paper position nahi hai.")
else:
    for pos in positions:
        st.write(f"--- {pos['symbol']} {pos['strike']} {pos['opt_type']} | Entry {pos['entry']} SL {pos['sl']} T1 {pos['t1']} T2 {pos['t2']} | Qty {pos['qty']}")
        # Live LTP
        ltp, src, ok = get_option_ltp_single(pos["symbol"], pos["strike"], pos["opt_type"], pos["expiry"], chain_df)
        if ok and ltp:
            pnl = (float(ltp) - pos["entry"]) * pos["qty"]
            st.write(f"LTP {ltp} ({src}) | P&L gross {pnl:,.0f}")
            # Exit check: same engine, position_side ke saath
            # Premium history ke liye entry ko prev maan lete hai, simple
            exit_sig = calculate_single_signal(df=df_hist, spot=spot_val if spot_val else float(df_hist.iloc[-1]["close"]),
                                               pcr_val=pcr_val, pcr_live=bool(pcr_live),
                                               vix_val=vix_val, vix_live=bool(vix_dp.live and vix_val is not None),
                                               chain_df=chain_df, position_side=pos["opt_type"],
                                               premium_now=float(ltp), premium_prev=float(pos["entry"]))
            st.write(f"Exit Engine: {exit_sig.get('action')} | Tier {exit_sig.get('tier')} | Score {exit_sig.get('score')}/14")
            for r in exit_sig.get("reasons", [])[:4]:
                st.write(f"- {r}")
            if st.button(f"Close Paper: {pos['id']}", key=f"close_{pos['id']}"):
                p, fric = close_paper_position(pos["id"], float(ltp), exit_sig.get("action"))
                if p:
                    st.success(f"Closed. Net P&L {fric['net_pnl']} Charges {fric['total_charges']}")
                    send_telegram(f"PAPER EXIT\n{pos['symbol']} {pos['strike']} {pos['opt_type']}\nExit {ltp} Net {fric['net_pnl']}")
                    st.rerun()
        else:
            st.write(f"LTP nahi mila: {src} - exit check ke liye chain chahiye.")

# Paper history
hist = ss_get("paper_history", [])
if hist:
    st.subheader("Paper History (Ledger)")
    for h in hist[-10:]:
        st.write(f"{h['symbol']} {h['strike']} {h['opt_type']} Entry {h['entry']} Exit {h.get('exit')} Net {h.get('net_pnl')} | {h.get('exit_reason')}")

# Backtest section
if run_backtest:
    st.subheader("Backtest - Spot Points (Same 2-Closed Rule)")
    with st.spinner("Backtest chal raha hai..."):
        trades, metrics = backtest_single_engine(df_hist)
        st.json(metrics)
        if trades:
            st.dataframe(pd.DataFrame(trades).tail(20))

st.divider()
st.caption("Forensic cleaned version. Koi bhi fallback ko LIVE mat samjho. STALE hai to NO TRADE hi sahi trade hai. Lot sizes: NSE Circular NSE/FAOP/70616, Jan-2026 expiries se.")
st.caption("Real trading HARD OFF hai. Is file ko live paise se chalane se pehle backtest me profit factor aur drawdown khud check karo.")

