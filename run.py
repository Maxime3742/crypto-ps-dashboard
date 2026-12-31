#!/usr/bin/env python3
"""Système de détection précoce — orchestrateur.

    python run.py                 # mode auto : crypto + news à chaque passage, actions si > 20 h, backtest si > 72 h
    python run.py --tasks all     # tout forcer
    python run.py --tasks crypto,build

Recherche uniquement : aucun compte de courtage, aucun ordre réel.
"""
import argparse
import time
import traceback

import pandas as pd

from edsys import alerts, backtest, crypto, news, stocks
from edsys.core import CFG, DATA, STORE, iso, log, mark, read_json, write_json
from edsys.dashboard import build
from edsys.scoring import prescreen_stocks, score_crypto, score_stocks

STATE = DATA / "state.json"


def due(state, key, hours):
    return time.time() - state.get(key, 0) > hours * 3600


def step(name, fn, *a, default=None, **k):
    t = time.time()
    try:
        r = fn(*a, **k)
        log(f"✓ {name} ({time.time() - t:.0f} s)")
        return r
    except Exception as e:
        log(f"✗ {name} : {e}")
        traceback.print_exc()
        return default


def run_crypto():
    coins = crypto.markets()
    crypto.update_histories(coins)
    C, V, M = crypto.crypto_panels(coins)
    llama = step("DefiLlama", crypto.defillama, default={"protocols": {}, "chains": {}, "fees": {}, "dex": {}})
    deriv = step("Dérivés", crypto.derivatives, default={})
    det = {}
    if not C.empty:
        from edsys import features as F
        f = F.compute(C, V, C["bitcoin"] if "bitcoin" in C else None)
        W = CFG["weights"]["crypto"]
        pts = (F.crypto_volume_points(f, W["volume_liquidity"]) + F.crypto_technical_points(f, W["technical"])
               - F.crypto_extension_penalty(f, CFG["risk"])).iloc[-1]
        top_mc = [c["id"] for c in coins[:25]]
        cands = list(dict.fromkeys(list(pts.sort_values(ascending=False).head(35).index) + top_mc))
        det = step("Développement et intérêt", crypto.details, cands, default={})
    snaps = crypto.update_snapshots(deriv, llama, det)
    trend = step("Tendances", crypto.trending, default=[])
    fng = step("Fear & Greed", crypto.fear_greed, default=[])
    ev = step("Actualités crypto", news.crypto_news, coins, default=[])
    return {"coins": coins, "C": C, "V": V, "llama": llama, "deriv": deriv, "snaps": snaps, "det": det,
            "trend": trend, "fng": fng, "news": ev}


def run_stocks(state, force):
    universe = stocks.build_universe(force=force)
    tickers = [s["ticker"] for s in universe]
    fresh = force or due(state, "stocks", CFG["schedule_hours"]["stocks"])
    if fresh:
        frames = stocks.download_prices(tickers)
        state["stocks"] = time.time()
    else:
        p = stocks.load_prices()
        if not p:
            frames = stocks.download_prices(tickers)
            state["stocks"] = time.time()
        else:
            frames = p["frames"]
    C, V, H, L = stocks.panels(frames, tickers)
    C = C.dropna(how="all")
    V = V.reindex(C.index)
    region = {s["ticker"]: s["region"] for s in universe}
    bench = {t: frames[stocks.BENCH[region[t]]]["Close"] if stocks.BENCH[region[t]] in frames else C.median(axis=1)
             for t in C.columns}
    cand_file = STORE / "stock_candidates.json"
    if fresh or not cand_file.exists():
        cands = prescreen_stocks(C, V, bench, CFG["universe"]["stock_fundamentals_top"])
        write_json(cand_file, cands)
        fund = stocks.collect_fundamentals(cands)
    else:
        cands = read_json(cand_file, [])
        fund = stocks.cached_fundamentals(cands)
    mc = {t: (fund.get(t) or {}).get("marketCap") for t in cands}
    meta = {s["ticker"]: s for s in universe}
    news_list = [{"ticker": t, "name": meta[t]["name"], "region": meta[t]["region"], "mcap": mc.get(t)}
                 for t in cands[:CFG["universe"]["stock_news_top"]] if t in meta]
    ev = step("Actualités actions", news.stock_news, news_list, default=[])
    return {"universe": universe, "C": C, "V": V, "bench": bench, "fund": fund, "news": ev, "frames": frames}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", default="auto")
    a = ap.parse_args()
    tasks = set(a.tasks.split(","))
    force_all = "all" in tasks
    state = read_json(STATE, {}) or {}
    t0 = time.time()

    cr = step("Crypto", run_crypto) if (tasks & {"auto", "all", "crypto"}) else None
    st = step("Actions", run_stocks, state, force_all or "stocks" in tasks) if (tasks & {"auto", "all", "stocks"}) else None

    all_news = news.merge_store((cr or {}).get("news", []) + (st or {}).get("news", []))
    summ = {}
    for e in all_news:
        summ.setdefault(e["asset_id"], None)
    summ = {k: news.summarize(all_news, k) for k in summ}

    bt_file = STORE / "backtest.json"
    bt = read_json(bt_file, {}) or {}
    assets, histories = [], {}
    if cr and not cr["C"].empty:
        btc = cr["C"]["bitcoin"] if "bitcoin" in cr["C"] else None
        res = step("Score crypto", score_crypto, cr["coins"], cr["C"], cr["V"], btc, cr["llama"], cr["deriv"],
                   cr["snaps"], cr["trend"], cr["fng"], summ, cr["det"])
        if res:
            assets += res[0]
            for cid in cr["C"].columns:
                histories[f"crypto:{cid}"] = (cr["C"][cid], cr["V"][cid])
            if force_all or "backtest" in tasks or due(state, "bt_crypto", CFG["schedule_hours"]["backtest"]):
                r = step("Backtest crypto", backtest.run, "crypto", cr["C"], res[1], btc)
                if r:
                    bt["crypto"] = r
                    state["bt_crypto"] = time.time()
    if st and not st["C"].empty:
        res = step("Score actions", score_stocks, st["universe"], st["C"], st["V"], st["bench"], st["fund"],
                   all_news, summ)
        if res:
            assets += res[0]
            for t in st["C"].columns:
                histories[f"stock:{t}"] = (st["C"][t], st["V"][t])
            if force_all or "backtest" in tasks or due(state, "bt_stocks", CFG["schedule_hours"]["backtest"]):
                sectors = {s["ticker"]: s.get("sector") or "Autre" for s in st["universe"]}
                bpanel = pd.DataFrame(st["bench"]).reindex(st["C"].index)
                r = step("Backtest actions", backtest.run, "stock", st["C"], res[1], bpanel, sectors)
                if r:
                    bt["stock"] = r
                    state["bt_stocks"] = time.time()
    write_json(bt_file, bt)

    new, hist = alerts.process(assets, lambda x: backtest.similar_stats(bt, x["type"], x["score"]))
    log(f"{len(new)} nouvelle(s) alerte(s), {len(assets)} actifs notés")
    price = {f"{x['type']}:{x['id']}": x["price"] for x in assets}
    hist = alerts.evaluate_history(hist, lambda t, i: price.get(f"{t}:{i}"))
    state["last_run"] = iso()
    state["run_seconds"] = round(time.time() - t0)
    write_json(STATE, state)
    build(assets, histories, all_news, hist, bt, (cr or {}).get("fng", []), state)
    log(f"Terminé en {time.time() - t0:.0f} s")


if __name__ == "__main__":
    main()
