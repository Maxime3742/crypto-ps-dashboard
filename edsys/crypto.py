"""Collecte crypto : CoinGecko (marché, historique, dérivés, tendances), DefiLlama (TVL, revenus,
volumes DEX, chaînes), alternative.me (Fear & Greed). Historique conservé localement."""
import os
import time
from datetime import datetime, timezone

import pandas as pd

from .core import CFG, HTTP, STORE, iso, log, mark, read_json, write_json

CG = "https://api.coingecko.com/api/v3"
LL = "https://api.llama.fi"
HIST_DIR = STORE / "crypto" / "hist"
SNAP_FILE = STORE / "crypto" / "snapshots.json"   # séries quotidiennes que les API gratuites n'historisent pas
STABLE = {"usdt", "usdc", "dai", "fdusd", "usde", "tusd", "pyusd", "usds", "usdd", "frax", "lusd", "gusd",
          "busd", "usdp", "eurc", "eurs", "susde", "usd0", "rlusd", "usdy", "usdtb", "bfusd", "usd1", "ustb",
          "buidl", "usdf", "usdg", "xaut", "paxg", "susds", "syrupusdc", "usdx"}
SKIP_WORDS = ("wrapped", "staked", "bridged", "liquid staking", "restaked", "binance-peg", "-peg-")


def _skip(c):
    name, cid, sym = (c.get("name") or "").lower(), (c.get("id") or "").lower(), (c.get("symbol") or "").lower()
    if sym in STABLE or any(w in name or w in cid for w in SKIP_WORDS):
        return True
    p, ch = c.get("current_price") or 0, c.get("price_change_percentage_7d_in_currency")
    return abs(p - 1) < 0.02 and ch is not None and abs(ch) < 1.0


def markets():
    n = CFG["universe"]["crypto_top_n"]
    out = []
    for page in range(1, (n - 1) // 250 + 2):
        data = HTTP.get(f"{CG}/coins/markets", {"vs_currency": "usd", "order": "market_cap_desc",
                                                "per_page": min(250, n), "page": page,
                                                "price_change_percentage": "1h,24h,7d,30d"}, ttl=600)
        out += data
        if len(out) >= n:
            break
    coins = [c for c in out[:n] if not _skip(c)]
    mark("CoinGecko (marché)", True, f"{len(out) - len(coins)} stablecoins/jetons enveloppés écartés",
         len(coins), "https://www.coingecko.com")
    return coins


def _hist_path(cid):
    return HIST_DIR / f"{cid}.csv"


def load_history(cid):
    p = _hist_path(cid)
    if not p.exists():
        return None
    df = pd.read_csv(p, parse_dates=["date"]).set_index("date").sort_index()
    return df[~df.index.duplicated(keep="last")]


def update_histories(coins):
    """Historique quotidien prix/volume/capi. Téléchargement initial étalé sur plusieurs passages,
    puis mise à jour du jour à partir de l'instantané du marché (1 seul appel)."""
    HIST_DIR.mkdir(parents=True, exist_ok=True)
    today = pd.Timestamp(datetime.now(timezone.utc).date())
    budget, filled, failed = CFG["universe"]["crypto_backfill_per_run"], 0, 0
    if not os.environ.get("COINGECKO_DEMO_KEY"):
        budget = min(budget, 25)   # sans clé, CoinGecko limite fortement
    # Priorité aux plus grosses capitalisations sans historique, puis aux historiques trop vieux.
    need = [c for c in coins if not _hist_path(c["id"]).exists()]
    stale = []
    for c in coins:
        h = load_history(c["id"]) if _hist_path(c["id"]).exists() else None
        if h is not None and len(h) and (today - h.index.max()).days > 3:
            stale.append(c)
    for c in (need + stale)[:budget]:
        try:
            d = HTTP.get(f"{CG}/coins/{c['id']}/market_chart",
                         {"vs_currency": "usd", "days": 365, "interval": "daily"}, ttl=20 * 3600, tries=2)
            rows = {}
            for key, col in (("prices", "price"), ("total_volumes", "volume"), ("market_caps", "mcap")):
                for ts, v in d.get(key, []):
                    day = pd.Timestamp(datetime.fromtimestamp(ts / 1000, timezone.utc).date())
                    rows.setdefault(day, {})[col] = v
            df = pd.DataFrame.from_dict(rows, orient="index").sort_index()
            df.index.name = "date"
            old = load_history(c["id"])
            if old is not None:
                df = pd.concat([old, df])
                df = df[~df.index.duplicated(keep="last")].sort_index()
            df.reset_index().to_csv(_hist_path(c["id"]), index=False)
            filled += 1
        except Exception as e:
            failed += 1
            log(f"  historique {c['id']}: {e}")
            if "429" in str(e):
                break
    # Ligne du jour à partir de l'instantané
    for c in coins:
        p = _hist_path(c["id"])
        if not p.exists() or c.get("current_price") is None:
            continue
        df = load_history(c["id"])
        df.loc[today, ["price", "volume", "mcap"]] = [c["current_price"], c.get("total_volume"), c.get("market_cap")]
        df = df.sort_index().tail(800)
        df.reset_index().rename(columns={"index": "date"}).to_csv(p, index=False)
    have = sum(1 for c in coins if _hist_path(c["id"]).exists())
    mark("CoinGecko (historique)", have > 0, f"{have}/{len(coins)} historiques, {filled} téléchargés ce passage,"
         f" {failed} échecs", have, "https://www.coingecko.com")
    return have


def crypto_panels(coins):
    C, V, M = {}, {}, {}
    for c in coins:
        h = load_history(c["id"])
        if h is None or len(h) < 60:
            continue
        C[c["id"]], V[c["id"]], M[c["id"]] = h["price"], h["volume"], h["mcap"]
    return pd.DataFrame(C).sort_index(), pd.DataFrame(V).sort_index(), pd.DataFrame(M).sort_index()


# ---------------------------------------------------------------- DefiLlama
def _gid(p):
    return p.get("gecko_id") or p.get("geckoId")


def defillama():
    out = {"protocols": {}, "chains": {}, "fees": {}, "dex": {}}
    try:
        prots = HTTP.get(f"{LL}/protocols", ttl=3 * 3600, timeout=90)
        id2g, name2g = {}, {}
        for p in prots:
            g = _gid(p)
            if p.get("id"):
                id2g[str(p["id"])] = g
            if p.get("name"):
                name2g[p["name"].lower()] = g
            if p.get("parentProtocol") and g:
                id2g.setdefault(p["parentProtocol"], g)
            if not g or not p.get("tvl"):
                continue
            r = out["protocols"].setdefault(g, {"tvl": 0, "tvl_7d_ago": 0, "tvl_1d_ago": 0, "names": [], "category": p.get("category")})
            tvl = float(p.get("tvl") or 0)
            r["tvl"] += tvl
            c7, c1 = p.get("change_7d"), p.get("change_1d")
            r["tvl_7d_ago"] += tvl / (1 + c7 / 100) if c7 not in (None, -100) else tvl
            r["tvl_1d_ago"] += tvl / (1 + c1 / 100) if c1 not in (None, -100) else tvl
            r["names"].append(p.get("name"))
        for r in out["protocols"].values():
            r["tvl_chg_7d"] = r["tvl"] / r["tvl_7d_ago"] - 1 if r["tvl_7d_ago"] else None
            r["tvl_chg_1d"] = r["tvl"] / r["tvl_1d_ago"] - 1 if r["tvl_1d_ago"] else None
        mark("DefiLlama (TVL protocoles)", True, "", len(out["protocols"]), "https://defillama.com")
    except Exception as e:
        id2g, name2g = {}, {}
        mark("DefiLlama (TVL protocoles)", False, e)
    try:
        for c in HTTP.get(f"{LL}/v2/chains", ttl=3 * 3600):
            if _gid(c) and c.get("tvl"):
                out["chains"][_gid(c)] = {"tvl": float(c["tvl"]), "chain": c.get("name")}
        mark("DefiLlama (TVL chaînes)", True, "", len(out["chains"]), "https://defillama.com/chains")
    except Exception as e:
        mark("DefiLlama (TVL chaînes)", False, e)

    def overview(path, key, label):
        try:
            d = HTTP.get(f"{LL}/overview/{path}", ttl=3 * 3600, timeout=90)
            for p in d.get("protocols", []):
                g = _gid(p) or id2g.get(str(p.get("defillamaId") or "")) or name2g.get((p.get("name") or "").lower()) \
                    or id2g.get(p.get("parentProtocol") or "")
                if not g:
                    continue
                r = out[key].setdefault(g, {"t30": 0, "t7": 0, "t1y": 0, "chg30": [], "chg7": []})
                r["t30"] += float(p.get("total30d") or 0)
                r["t7"] += float(p.get("total7d") or 0)
                r["t1y"] += float(p.get("total1y") or 0)
                for src, dst in (("change_30dover30d", "chg30"), ("change_7dover7d", "chg7"), ("change_7d", "chg7")):
                    if p.get(src) is not None:
                        r[dst].append((float(p.get("total30d") or 0) + 1, float(p[src]) / 100))
            for r in out[key].values():
                for k in ("chg30", "chg7"):
                    w = sum(a for a, _ in r[k])
                    r[k] = sum(a * b for a, b in r[k]) / w if w and r[k] else None
            mark(label, True, "", len(out[key]), "https://defillama.com")
        except Exception as e:
            mark(label, False, e)
    overview("fees?excludeTotalDataChart=true&excludeTotalDataChartBreakdown=true&dataType=dailyRevenue",
             "fees", "DefiLlama (revenus)")
    overview("dexs?excludeTotalDataChart=true&excludeTotalDataChartBreakdown=true", "dex", "DefiLlama (volumes DEX)")
    return out


# ------------------------------------------------- dérivés, tendances, sentiment
def derivatives():
    try:
        d = HTTP.get(f"{CG}/derivatives", {"include_tickers": "unexpired"}, ttl=1800, timeout=90)
    except Exception as e:
        mark("CoinGecko (dérivés)", False, e)
        return {}
    agg = {}
    for t in d:
        if (t.get("contract_type") or "").lower() != "perpetual":
            continue
        sym = (t.get("index_id") or "").upper()
        oi = float(t.get("open_interest") or 0)
        fr = t.get("funding_rate")
        if not sym or oi <= 0:
            continue
        r = agg.setdefault(sym, {"oi": 0.0, "fw": 0.0, "fwn": 0.0, "venues": 0})
        r["oi"] += oi
        r["venues"] += 1
        if fr is not None:
            r["fw"] += oi * float(fr) / 100   # CoinGecko renvoie un pourcentage
            r["fwn"] += oi
    out = {s: {"oi": r["oi"], "funding": r["fw"] / r["fwn"] if r["fwn"] else None, "venues": r["venues"]}
           for s, r in agg.items()}
    mark("CoinGecko (dérivés)", True, "contrats perpétuels agrégés", len(out), "https://www.coingecko.com/en/derivatives")
    return out


def trending():
    try:
        d = HTTP.get(f"{CG}/search/trending", ttl=1800)
        ids = [c["item"]["id"] for c in d.get("coins", [])]
        mark("CoinGecko (tendances)", True, "", len(ids))
        return ids
    except Exception as e:
        mark("CoinGecko (tendances)", False, e)
        return []


def fear_greed():
    try:
        d = HTTP.get("https://api.alternative.me/fng/", {"limit": 30}, ttl=3600)
        vals = [{"value": int(x["value"]), "label": x["value_classification"],
                 "date": iso(datetime.fromtimestamp(int(x["timestamp"]), timezone.utc))} for x in d["data"]]
        mark("alternative.me (Fear & Greed)", True, "", len(vals), "https://alternative.me/crypto/fear-and-greed-index/")
        return vals
    except Exception as e:
        mark("alternative.me (Fear & Greed)", False, e)
        return []


def details(ids):
    """Activité de développement (GitHub) et intérêt des utilisateurs CoinGecko, pour les candidats du jour."""
    out, ok = {}, 0
    for cid in ids:
        try:
            d = HTTP.get(f"{CG}/coins/{cid}", {"localization": "false", "tickers": "false", "market_data": "false",
                                               "community_data": "true", "developer_data": "true", "sparkline": "false"},
                         ttl=20 * 3600, tries=2)
        except Exception as e:
            log(f"  détail {cid}: {e}")
            if "429" in str(e):
                break
            continue
        dev = d.get("developer_data") or {}
        out[cid] = {"commits_4w": dev.get("commit_count_4_weeks"), "prs_merged": dev.get("pull_requests_merged"),
                    "stars": dev.get("stars"), "watchlist": d.get("watchlist_portfolio_users"),
                    "votes_up": d.get("sentiment_votes_up_percentage"),
                    "categories": d.get("categories") or []}
        ok += 1
    mark("CoinGecko (développement, intérêt)", ok > 0, f"{ok}/{len(ids)} candidats", ok)
    return out


# ---------------------------------------- instantanés quotidiens (OI, TVL chaînes)
def update_snapshots(deriv, llama, det=None):
    snaps = read_json(SNAP_FILE, {}) or {}
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    prev_watch = (snaps.get(day) or {}).get("watch", {})
    watch = dict(prev_watch)
    watch.update({k: v["watchlist"] for k, v in (det or {}).items() if v.get("watchlist")})
    snaps[day] = {"oi": {s: round(v["oi"]) for s, v in deriv.items()},
                  "chain_tvl": {g: round(v["tvl"]) for g, v in llama.get("chains", {}).items()},
                  "watch": watch}
    for k in sorted(snaps)[:-120]:
        del snaps[k]
    write_json(SNAP_FILE, snaps)
    return snaps


def snapshot_change(snaps, section, key, days):
    if not snaps:
        return None
    dates = sorted(snaps)
    cur = snaps[dates[-1]].get(section, {}).get(key)
    target = (pd.Timestamp(dates[-1]) - pd.Timedelta(days=days)).strftime("%Y-%m-%d")
    past = [d for d in dates if d <= target]
    if not cur or not past:
        return None
    old = snaps[past[-1]].get(section, {}).get(key)
    return cur / old - 1 if old else None


def snapshot_days(snaps):
    return len(snaps or {})
