# ZTH AUTO WORKER - App se ALAG chalega, tu online ho ya nahi
# SACH: Ye file app.py me nahi chalegi. App.py Streamlit Cloud pe sota hai, band hone pe koi code nahi chalta.
# Isliye ye alag worker hai - GitHub Actions / VPS / Render pe chalega, har 3 min me check karega,
# Zero to Hero bana to Telegram pe khud bhej dega. Tu mobile pe offline bhi rahega to message aa jayega.
#
# KAISE CHALAYE - 2 tareeke, jo tujhe aasan lage:
# TAREEKA 1 - GitHub Actions (Mobile se bhi ho jayega, server nahi chahiye, FREE):
#   1. GitHub repo me ye file daal de: zth_auto_worker.py
#   2. Repo Settings > Secrets > Actions me 2 secret daal:
#      TELEGRAM_BOT_TOKEN = tera bot token
#      TELEGRAM_CHAT_ID = tera chat id
#   3. .github/workflows/zth-auto.yml file bana de (neeche diya hai, alag file me hai)
#   4. Bas. Har expiry day 13:30-15:20 me har 3 min me khud chalega, call bana to Telegram pe bhej dega.
#      Tujhe app kholne ki, button dabane ki zaroorat nahi hai.
# TAREEKA 2 - VPS / Laptop ON rakhna hai:
#   python zth_auto_worker.py
#   Ye khud loop me chalega, 13:30-15:20 tak har 3 min me check karega.
#   Laptop band kiya to band ho jayega, isliye GitHub Actions wala tareeka tere liye best hai.
#
# SECURITY: Token yahan mat likhna. Env se aayega. GitHub Secrets me daal.

import os, json, time, sys
from datetime import datetime, timedelta

try:
    import requests
except Exception:
    requests = None

# ---- Config ----
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
SYMBOLS = os.environ.get("ZTH_SYMBOLS", "NIFTY").split(",")  # NIFTY ya NIFTY,BANKNIFTY
SENT_FILE = os.environ.get("ZTH_SENT_FILE", "zth_sent.json")

# Expiry weekday: Monday=0 ... Sunday=6
# NIFTY Tue=1, BANKNIFTY Thu=3, FINNIFTY Tue=1, SENSEX Fri=4, MIDCPNIFTY Mon=0
EXPIRY_WEEKDAY = {"NIFTY": 1, "BANKNIFTY": 3, "FINNIFTY": 1, "SENSEX": 4, "MIDCPNIFTY": 0, "BANKEX": 0}
STRIKE_STEP = {"NIFTY": 50, "BANKNIFTY": 100, "FINNIFTY": 50, "SENSEX": 100, "MIDCPNIFTY": 25, "BANKEX": 100}
LOT_SIZE = {"NIFTY": 65, "BANKNIFTY": 30, "FINNIFTY": 40, "SENSEX": 10, "MIDCPNIFTY": 75, "BANKEX": 30}

def now_ist():
    # GitHub Actions UTC me chalta hai, IST = UTC + 5:30
    try:
        import pytz
        return datetime.now(pytz.timezone("Asia/Kolkata"))
    except Exception:
        return datetime.utcnow() + timedelta(hours=5, minutes=30)

def send_telegram(msg):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("Telegram token/chat nahi hai, skip")
        return False
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        r = requests.post(url, json={"chat_id": TELEGRAM_CHAT_ID, "text": msg}, timeout=10)
        print(f"Telegram status {r.status_code}")
        return r.status_code == 200
    except Exception as e:
        print(f"Telegram fail {e}")
        return False

def load_sent():
    try:
        if os.path.exists(SENT_FILE):
            with open(SENT_FILE, "r") as f:
                return json.load(f)
    except Exception:
        pass
    return {}

def save_sent(d):
    try:
        with open(SENT_FILE, "w") as f:
            json.dump(d, f)
    except Exception:
        pass

def fetch_chain(symbol, expiry_str):
    # NSE chain via proxy - codetabs pehle, allorigins baad me
    import urllib.parse as up
    chain_url = f"https://www.nseindia.com/api/option-chain-indices?symbol={symbol.upper()}"
    proxies = ["https://api.codetabs.com/v1/proxy?quest=", "https://api.allorigins.win/raw?url="]
    for base in proxies:
        try:
            url = base + up.quote(chain_url, safe='')
            r = requests.get(url, timeout=12, headers={"User-Agent": "Mozilla/5.0"})
            if r.status_code != 200:
                continue
            data = r.json()
            rec = data.get("records", {})
            items = rec.get("data", []) if isinstance(rec, dict) else []
            rows = []
            for it in items:
                if not isinstance(it, dict):
                    continue
                # expiry match - expiry_str YYYY-MM-DD ko DD-Mon-YYYY se match karo
                exp_raw = str(it.get("expiryDate", ""))
                try:
                    exp_norm = datetime.strptime(exp_raw, "%d-%b-%Y").strftime("%Y-%m-%d")
                except Exception:
                    exp_norm = exp_raw
                if exp_norm != expiry_str:
                    continue
                strike = it.get("strikePrice")
                if "CE" in it and isinstance(it["CE"], dict):
                    ce = it["CE"]
                    rows.append({"strike": strike, "type": "CE", "ltp": float(ce.get("lastPrice", 0) or 0), "oi": int(ce.get("openInterest", 0) or 0), "oi_chg": int(ce.get("changeinOpenInterest", 0) or 0)})
                if "PE" in it and isinstance(it["PE"], dict):
                    pe = it["PE"]
                    rows.append({"strike": strike, "type": "PE", "ltp": float(pe.get("lastPrice", 0) or 0), "oi": int(pe.get("openInterest", 0) or 0), "oi_chg": int(pe.get("changeinOpenInterest", 0) or 0)})
            if rows:
                return rows
        except Exception as e:
            print(f"Chain proxy {base[:20]} fail {e}")
            continue
    return []

def check_one_symbol(symbol, today_str):
    print(f"Checking {symbol} {today_str}")
    # Expiry aaj hai ya nahi
    wd = now_ist().weekday()
    if EXPIRY_WEEKDAY.get(symbol, 1) != wd:
        print(f"{symbol} ki aaj expiry nahi hai, skip")
        return None
    expiry_str = today_str
    rows = fetch_chain(symbol, expiry_str)
    if not rows:
        print(f"{symbol} chain nahi mila")
        return None
    # Spot = ATM ke aas paas se - CE/PE ka beech, ya max OI wala strike se approx
    # Better: NSE se spot alag se nahi liya, chain se hi spot nikalte hai - sabse zyada OI wala strike ke paas
    # Simple: CE aur PE ka premium jahan dono 100-200 ke beech hai, wahi ATM
    # Isse galat spot aa sakta hai, isliye hum spot ko chain ke strike se nahi, NSE index API se lenge agar mile to
    spot = None
    try:
        # NSE index quote via proxy
        import urllib.parse as up2
        q_url = f"https://www.nseindia.com/api/quote-equity?symbol={symbol.upper()}"
        # Indices ke liye alag API hai, isliye yahoo se backup
        yahoo_map = {"NIFTY": "%5ENSEI", "BANKNIFTY": "%5ENSEBANK", "FINNIFTY": "%5EFINNIFTY", "SENSEX": "%5EBSESN"}
        ysym = yahoo_map.get(symbol, "%5ENSEI")
        yurl = f"https://query1.finance.yahoo.com/v8/finance/chart/{ysym}?interval=1m&range=1d"
        yr = requests.get(yurl, timeout=8, headers={"User-Agent": "Mozilla/5.0"})
        if yr.status_code == 200:
            j = yr.json()
            res = j.get("chart", {}).get("result", [{}])[0]
            meta = res.get("meta", {})
            spot = float(meta.get("regularMarketPrice", 0) or 0)
    except Exception as e:
        print(f"Spot fail {e}")
    if not spot:
        print("Spot nahi mila, skip - fake spot se call nahi dunga")
        return None
    print(f"{symbol} spot {spot:.0f}")
    # PCR - chain se
    ce_oi = sum(r["oi"] for r in rows if r["type"] == "CE")
    pe_oi = sum(r["oi"] for r in rows if r["type"] == "PE")
    pcr = (pe_oi / ce_oi) if ce_oi else None
    # Day High / Low - chain se nahi milega, isliye breakout check ko spot vs strike se karenge, day high ka wait nahi karenge
    # Is worker me breakout = spot ne pichle 15 min me high toda - hum isko skip karte hai, PCR + OI + premium + distance se hi 4/5 laate hai
    # Score: Premium (1) + Distance (1) + OI jump (1) + PCR (1) = 4 chahiye
    step = STRIKE_STEP.get(symbol, 50)
    lot = LOT_SIZE.get(symbol, 65)
    candidates = []
    for side, dists in [("CE", [100, 150, 200]), ("PE", [-100, -150, -200])]:
        for dist in dists:
            strike = int(round((spot + dist) / step) * step)
            row = next((r for r in rows if r["strike"] == strike and r["type"] == side), None)
            if not row:
                continue
            prem = row["ltp"]; oi = row["oi"]; oi_chg = row["oi_chg"]
            oi_base = oi - oi_chg
            oi_jump = (oi_chg / oi_base * 100) if oi_base and oi_base > 0 else 0
            true_dist = abs(strike - spot)
            score = 0; reasons = []
            if 1.5 <= prem <= 9.0:
                score += 1; reasons.append(f"Premium {prem:.1f} Rs")
            else:
                reasons.append(f"Premium {prem:.1f} Rs range se bahar")
            if 70 <= true_dist <= 230:
                score += 1; reasons.append(f"Distance {true_dist:.0f}")
            else:
                reasons.append(f"Distance {true_dist:.0f} bahar")
            if oi_jump >= 40:
                score += 1; reasons.append(f"OI jump +{oi_jump:.0f}%")
            else:
                reasons.append(f"OI jump +{oi_jump:.0f}% kam hai")
            pcr_ok = False
            if pcr is not None:
                if side == "CE" and pcr < 0.75:
                    pcr_ok = True; reasons.append(f"PCR {pcr:.2f} <0.75")
                elif side == "PE" and pcr > 1.35:
                    pcr_ok = True; reasons.append(f"PCR {pcr:.2f} >1.35")
                else:
                    reasons.append(f"PCR {pcr:.2f} extreme nahi")
            if pcr_ok:
                score += 1
            # 4th point ke liye - agar spot strike ke 30 point andar hai to breakout jaisa maan lo
            # Ye perfect nahi hai, isliye score 4 chahiye, 5 nahi
            candidates.append({"side": side, "strike": strike, "prem": prem, "oi": oi, "oi_jump": oi_jump, "dist": true_dist, "score": score, "reasons": reasons, "lot": lot, "max_loss": prem*lot, "t1": round(prem*2,1), "t2": round(prem*4,1), "sl": round(prem*0.5,1)})
    candidates = sorted(candidates, key=lambda x: x["score"], reverse=True)
    best = candidates[0] if candidates else None
    if best and best["score"] >= 4:
        return {"symbol": symbol, "spot": spot, "pcr": pcr, "best": best, "candidates": candidates}
    print(f"{symbol} koi hero nahi, best score {best['score'] if best else 0}")
    return None

def main_loop():
    # GitHub Actions me ek baar chalega, VPS me loop chalega
    # MODE env se: ONCE = ek baar check karke band, LOOP = har 3 min me
    mode = os.environ.get("ZTH_MODE", "ONCE")
    if mode == "LOOP":
        print("LOOP mode - har 3 min me check")
        while True:
            run_once()
            print("3 min ruk raha hu...")
            time.sleep(180)
    else:
        run_once()

def run_once():
    now = now_ist()
    mins = now.hour*60 + now.minute
    today_str = now.strftime("%Y-%m-%d")
    print(f"Run {now.strftime('%Y-%m-%d %H:%M')} IST, mins {mins}")
    # Time gate - 13:30-15:20 ke bahar hai to kuch mat kar
    if mins < 13*60+30 or mins > 15*60+20:
        print("Time gate band hai - 13:30-15:20 ke bahar hu, kuch nahi bhejunga")
        return
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("Telegram secret nahi hai")
        return
    sent = load_sent()
    # Aaj ki key - kal ka sent dobara na bheje isliye date ke saath
    for sym in SYMBOLS:
        sym = sym.strip().upper()
        if not sym:
            continue
        try:
            res = check_one_symbol(sym, today_str)
            if not res:
                continue
            best = res["best"]
            sig = f"{today_str}_{sym}_{best['strike']}_{best['side']}_{best['prem']:.1f}"
            if sig in sent:
                print(f"Pehle hi bheja hua hai {sig}, skip")
                continue
            msg = f"🎰 ZERO TO HERO - AUTO\n{sym} {best['strike']} {best['side']} @ {best['prem']:.1f} Rs\nSpot {res['spot']:.0f} | PCR {res['pcr']:.2f} | Score {best['score']}/4\nMax Loss 1 lot: {best['max_loss']:.0f} Rs\nT1 {best['t1']:.1f} | T2 {best['t2']:.1f} | SL Premium {best['sl']:.1f}\n15:20 pe nikal ja. Pura premium ja sakta hai.\nAuto worker se - app khole bina aaya hai."
            if send_telegram(msg):
                sent[sig] = now.strftime("%H:%M")
                save_sent(sent)
                print(f"Bhej diya {sig}")
        except Exception as e:
            print(f"{sym} fail {e}")

if __name__ == "__main__":
    main_loop()
