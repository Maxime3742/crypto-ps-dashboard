"""Collecte actions : univers (US + Europe), prix (Yahoo Finance), fondamentaux et analystes."""
import io
import pickle
import time

import numpy as np
import pandas as pd

from .core import CFG, DATA, HTTP, STORE, iso, log, mark, read_json, write_json

INDICES = {
    "SP500":   {"url": "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies", "region": "US", "suffix": "", "min": 400},
    "NDX100":  {"url": "https://en.wikipedia.org/wiki/Nasdaq-100", "region": "US", "suffix": "", "min": 90},
    "CAC40":   {"url": "https://en.wikipedia.org/wiki/CAC_40", "region": "EU", "suffix": ".PA", "min": 35},
    "DAX40":   {"url": "https://en.wikipedia.org/wiki/DAX", "region": "EU", "suffix": ".DE", "min": 35},
    "FTSE100": {"url": "https://en.wikipedia.org/wiki/FTSE_100_Index", "region": "EU", "suffix": ".L", "min": 90},
    "AEX25":   {"url": "https://en.wikipedia.org/wiki/AEX_index", "region": "EU", "suffix": ".AS", "min": 20},
    "IBEX35":  {"url": "https://en.wikipedia.org/wiki/IBEX_35", "region": "EU", "suffix": ".MC", "min": 30},
    "FTSEMIB": {"url": "https://en.wikipedia.org/wiki/FTSE_MIB", "region": "EU", "suffix": ".MI", "min": 35},
    "SMI":     {"url": "https://en.wikipedia.org/wiki/Swiss_Market_Index", "region": "EU", "suffix": ".SW", "min": 18},
}
BENCH = {"US": "SPY", "EU": "^STOXX"}
TICK_COLS = ["Symbol", "Ticker", "Ticker symbol", "EPIC", "Code", "Ticker Symbol", "Yahoo Finance"]
NAME_COLS = ["Security", "Company", "Name", "Company name", "Constituent", "Company Name"]
SECT_COLS = ["GICS Sector", "Sector", "ICB Sector", "Industry", "Prime Standard Sector",
             "FTSE Industry Classification Benchmark sector", "ICB Industry", "Sector[13]"]
UNIVERSE_FILE = DATA / "universe_stocks.json"
PRICES_FILE = STORE / "stocks" / "prices.pkl"
FUND_DIR = STORE / "stocks" / "fund"


def _col(df, names):
    for n in names:
        for c in df.columns:
            if str(c).strip().lower() == n.lower():
                return c
    for n in names:
        for c in df.columns:
            if n.lower() in str(c).lower():
                return c
    return None


def _clean_ticker(t, suffix, region):
    t = str(t).strip().split("[")[0].strip()
    if ":" in t:
        t = t.split(":")[-1].strip()
    t = t.replace(" ", "")
    if not t or t.lower() == "nan" or len(t) > 12:
        return None
    if region == "US":
        return t.replace(".", "-").upper()
    t = t.rstrip(".").upper()
    if suffix and t.endswith(suffix.upper()):
        return t[: -len(suffix)] + suffix
    if "." in t and not suffix == ".L":
        return t  # déjà suffixé
    if suffix == ".L":
        t = t.replace(".", "-")
    return t + suffix


def build_universe(force=False):
    cached = read_json(UNIVERSE_FILE, None)
    if cached and not force and time.time() - cached.get("_ts", 0) < 7 * 86400:
        return cached["stocks"]
    stocks, seen, problems = [], {}, []
    for code in CFG["universe"]["stock_indices"]:
        meta = INDICES[code]
        try:
            html = HTTP.get(meta["url"], kind="text", ttl=86400)
            tables = pd.read_html(io.StringIO(html))
        except Exception as e:
            problems.append(f"{code}: {e}")
            continue
        best = None
        for t in tables:
            if isinstance(t.columns, pd.MultiIndex):
                t.columns = [" ".join(map(str, c)).strip() for c in t.columns]
            tc = _col(t, TICK_COLS)
            if tc is not None and len(t) >= meta["min"] * 0.8 and (best is None or len(t) > len(best[0])):
                best = (t, tc)
        if best is None:
            problems.append(f"{code}: tableau introuvable")
            continue
        t, tc = best
        nc, sc = _col(t, NAME_COLS), _col(t, SECT_COLS)
        n = 0
        for _, row in t.iterrows():
            tk = _clean_ticker(row[tc], meta["suffix"], meta["region"])
            if not tk:
                continue
            if tk in seen:
                seen[tk]["indices"].append(code)
                continue
            rec = {"ticker": tk, "name": str(row[nc]) if nc is not None else tk,
                   "sector": str(row[sc]) if sc is not None and str(row[sc]) != "nan" else "",
                   "region": meta["region"], "indices": [code]}
            seen[tk] = rec
            stocks.append(rec)
            n += 1
        log(f"  univers {code}: {n} actions")
    if len(stocks) < 200 and cached:
        mark("Wikipedia (univers)", False, "; ".join(problems) or "trop peu d'actions", len(cached["stocks"]))
        return cached["stocks"]
    write_json(UNIVERSE_FILE, {"_ts": time.time(), "built": iso(), "stocks": stocks, "problems": problems})
    mark("Wikipedia (univers)", True, "; ".join(problems), len(stocks), "https://en.wikipedia.org")
    return stocks


def download_prices(tickers):
    import yfinance as yf
    frames = {}
    tickers = sorted(set(tickers) | set(BENCH.values()))
    for i in range(0, len(tickers), 150):
        chunk = tickers[i:i + 150]
        try:
            df = yf.download(chunk, period="2y", interval="1d", auto_adjust=True, group_by="ticker",
                             threads=True, progress=False)
        except Exception as e:
            log(f"  yfinance lot {i}: {e}")
            continue
        for t in chunk:
            try:
                sub = df[t] if isinstance(df.columns, pd.MultiIndex) else df
                sub = sub.dropna(subset=["Close"])
                if len(sub) > 60:
                    frames[t] = sub[["Open", "High", "Low", "Close", "Volume"]].astype(float)
            except KeyError:
                pass
        log(f"  prix {min(i + 150, len(tickers))}/{len(tickers)} ({len(frames)} ok)")
        time.sleep(1)
    if len(frames) < 50:
        raise RuntimeError(f"Yahoo Finance n'a renvoyé que {len(frames)} séries")
    PRICES_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(PRICES_FILE, "wb") as f:
        pickle.dump({"ts": iso(), "frames": frames}, f)
    mark("Yahoo Finance (prix)", True, "", len(frames), "https://finance.yahoo.com")
    return frames


def load_prices():
    try:
        with open(PRICES_FILE, "rb") as f:
            return pickle.load(f)
    except FileNotFoundError:
        return None


def panels(frames, tickers):
    keep = [t for t in tickers if t in frames]
    C = pd.DataFrame({t: frames[t]["Close"] for t in keep}).sort_index()
    V = pd.DataFrame({t: frames[t]["Volume"] for t in keep}).reindex(C.index)
    H = pd.DataFrame({t: frames[t]["High"] for t in keep}).reindex(C.index)
    L = pd.DataFrame({t: frames[t]["Low"] for t in keep}).reindex(C.index)
    return C, V, H, L


def _safe(fn, default=None):
    try:
        v = fn()
        return default if v is None else v
    except Exception:
        return default


def fundamentals(ticker):
    """Fondamentaux, résultats, révisions d'analystes. Rien n'est inventé : None si absent."""
    path = FUND_DIR / f"{ticker.replace('^', '_')}.json"
    cached = read_json(path)
    if cached and cached.get("_v") == 2 and time.time() - cached.get("_ts", 0) < 20 * 3600:
        return cached
    import yfinance as yf
    tk = yf.Ticker(ticker)
    out = {"_ts": time.time(), "_v": 2, "ticker": ticker, "fetched_at": iso()}
    info = _safe(lambda: tk.info, {}) or {}
    for k in ("longName", "sector", "industry", "marketCap", "currency", "exchange", "revenueGrowth",
              "earningsGrowth", "earningsQuarterlyGrowth", "profitMargins", "averageVolume",
              "sharesOutstanding", "recommendationMean", "numberOfAnalystOpinions", "forwardPE", "trailingPE",
              "totalRevenue", "bid", "ask", "heldPercentInsiders"):
        v = info.get(k)
        out[k] = None if (isinstance(v, float) and np.isnan(v)) else v
    ed = _safe(lambda: tk.get_earnings_dates(limit=8))
    if ed is not None and len(ed):
        ed = ed.copy()
        ed.index = pd.to_datetime(ed.index, utc=True)
        now = pd.Timestamp.now(tz="UTC")
        fut = ed[ed.index > now]
        past = ed[ed.index <= now]
        out["next_earnings"] = iso(fut.index.min().to_pydatetime()) if len(fut) else None
        sc = _col(past, ["Surprise(%)", "Surprise (%)"])
        if sc is not None and len(past.dropna(subset=[sc])):
            last = past.dropna(subset=[sc]).sort_index().iloc[-1]
            out["last_surprise_pct"] = float(last[sc])
            out["last_earnings"] = iso(past.dropna(subset=[sc]).sort_index().index[-1].to_pydatetime())
    trend = _safe(lambda: tk.eps_trend)
    if trend is not None and len(trend):
        for period in ("0y", "+1y"):
            if period in trend.index:
                r = trend.loc[period]
                cur, ago = r.get("current"), r.get("30daysAgo")
                if cur is not None and ago and not np.isnan(cur) and not np.isnan(ago) and ago != 0:
                    out[f"eps_rev30_{period}"] = float(cur / ago - 1) * (1 if ago > 0 else -1)
    ud = _safe(lambda: tk.upgrades_downgrades)
    if ud is not None and len(ud):
        ud = ud.copy()
        ud.index = pd.to_datetime(ud.index, utc=True)
        recent = ud[ud.index > pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=30)]
        ac = _col(recent, ["Action"])
        if ac is not None:
            out["upgrades_30d"] = int((recent[ac] == "up").sum())
            out["downgrades_30d"] = int((recent[ac] == "down").sum())
            out["analyst_actions"] = [
                {"date": iso(i.to_pydatetime()), "firm": str(r.get("Firm", "")), "action": str(r[ac]),
                 "to": str(r.get("ToGrade", "")), "from": str(r.get("FromGrade", ""))}
                for i, r in recent.sort_index(ascending=False).head(6).iterrows()]
    out.update(_quarterly(tk))
    ins = _safe(lambda: tk.insider_purchases)
    if ins is not None and len(ins):
        try:
            lab = ins.columns[0]
            rows = {str(r[lab]).strip().lower(): r for _, r in ins.iterrows()}
            buy, sell = rows.get("purchases"), rows.get("sales")
            out["insider_buys_6m"] = int(buy.get("Trans") or 0) if buy is not None else None
            out["insider_sells_6m"] = int(sell.get("Trans") or 0) if sell is not None else None
            net = rows.get("net shares purchased (sold)")
            out["insider_net_shares_6m"] = float(net.get("Shares")) if net is not None and net.get("Shares") == net.get("Shares") else None
        except Exception:
            pass
    b, a = out.get("bid"), out.get("ask")
    out["spread_pct"] = (a - b) / ((a + b) / 2) if b and a and a > b > 0 else None
    write_json(path, out)
    return out


def _row(df, names):
    for n in names:
        if n in df.index:
            return df.loc[n].astype(float)
    return None


def _quarterly(tk):
    """Accélération du chiffre d'affaires, évolution des marges et nombre d'actions (comptes trimestriels)."""
    out = {}
    inc = _safe(lambda: tk.quarterly_income_stmt)
    if inc is not None and len(inc.columns) >= 3:
        inc = inc[sorted(inc.columns, reverse=True)]           # du plus récent au plus ancien
        rev = _row(inc, ["Total Revenue", "Operating Revenue"])
        opi = _row(inc, ["Operating Income", "EBIT"])
        if rev is not None:
            r = rev.values
            if len(r) >= 6 and r[4] and r[5]:
                out["rev_yoy_q"] = r[0] / r[4] - 1
                out["rev_accel"] = (r[0] / r[4] - 1) - (r[1] / r[5] - 1)
                out["accel_basis"] = "sur un an, trimestre le plus récent vs le précédent"
            elif len(r) >= 5 and r[4]:
                out["rev_yoy_q"] = r[0] / r[4] - 1
                if r[1] and r[2]:
                    out["rev_accel"] = (r[0] / r[1] - 1) - (r[1] / r[2] - 1)
                    out["accel_basis"] = "d'un trimestre sur l'autre"
            elif len(r) >= 3 and r[1] and r[2]:
                out["rev_accel"] = (r[0] / r[1] - 1) - (r[1] / r[2] - 1)
                out["accel_basis"] = "d'un trimestre sur l'autre"
            if opi is not None and r[0]:
                o = opi.values
                m0 = o[0] / r[0]
                ref = 4 if len(r) >= 5 and r[4] else 1
                if r[ref]:
                    out["op_margin"] = m0
                    out["op_margin_chg"] = m0 - o[ref] / r[ref]
                    out["margin_basis"] = "vs le même trimestre l'an dernier" if ref == 4 else "vs le trimestre précédent"
    bs = _safe(lambda: tk.quarterly_balance_sheet)
    if bs is not None and len(bs.columns) >= 2:
        bs = bs[sorted(bs.columns, reverse=True)]
        sh = _row(bs, ["Ordinary Shares Number", "Share Issued"])
        if sh is not None:
            v = [x for x in sh.values if x == x and x > 0]
            if len(v) >= 2:
                ref = v[min(4, len(v) - 1)]
                out["shares_growth"] = v[0] / ref - 1
                out["shares_basis"] = f"sur {min(4, len(v) - 1)} trimestre(s)"
    for k, v in list(out.items()):
        if isinstance(v, float) and (np.isnan(v) or np.isinf(v)):
            out[k] = None
    return out


def collect_fundamentals(tickers):
    res, ok = {}, 0
    for i, t in enumerate(tickers):
        try:
            res[t] = fundamentals(t)
            ok += 1
        except Exception as e:
            log(f"  fondamentaux {t}: {e}")
        if i % 20 == 19:
            log(f"  fondamentaux {i + 1}/{len(tickers)}")
    mark("Yahoo Finance (fondamentaux, analystes)", ok > 0, f"{ok}/{len(tickers)} candidats", ok,
         "https://finance.yahoo.com")
    return res


def cached_fundamentals(tickers):
    out = {}
    for t in tickers:
        d = read_json(FUND_DIR / f"{t.replace('^', '_')}.json")
        if d:
            out[t] = d
    return out
