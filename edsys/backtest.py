"""Backtest walk-forward et recherche historique sur les composantes testables (prix, volume,
force relative). Les fondamentaux, actualités, on-chain et dérivés n'ont pas d'historique daté
gratuit : ils sont exclus du backtest, ce qui est indiqué partout dans les résultats."""
import numpy as np
import pandas as pd

from . import features as F
from .core import CFG, iso, log

B = CFG["backtest"]


def partial_score(kind, f, sectors=None):
    if kind == "stock":
        W = CFG["weights"]["stock"]
        sp = F.sector_momentum(f, sectors) if sectors else None
        pts = (F.volume_points(f, W["volume"]) + F.technical_points(f, W["technical"])
               + F.rs_points(f, W["relative_strength"], sp))
        mx = W["volume"] + W["technical"] + W["relative_strength"]
        ext = (f["ret5"] > CFG["risk"]["stock_max_ret5"]) | (f["ret20"] > CFG["risk"]["stock_max_ret20"])
    else:
        W = CFG["weights"]["crypto"]
        pts = F.crypto_volume_points(f, W["volume_liquidity"] * 0.75) + F.crypto_technical_points(f, W["technical"])
        mx = W["volume_liquidity"] * 0.75 + W["technical"]
        pen = F.crypto_extension_penalty(f, CFG["risk"])
        return ((pts - pen) / mx * 100).clip(lower=0)
    score = pts / mx * 100
    score = score - ext.astype(float) * 10 / mx * 100
    return score.clip(lower=0)


def _rows(kind):
    return {h: (B["stock_rows"][h] if kind == "stock" else h) for h in B["horizons_days"]}


def _signals(score, thr, cooldown):
    """Premier franchissement du seuil, puis pause de `cooldown` lignes par actif."""
    above = (score >= thr).values
    sig = np.zeros_like(above, dtype=bool)
    last = np.full(above.shape[1], -10 ** 9)
    for i in range(above.shape[0]):
        hit = above[i] & (i - last > cooldown)
        sig[i] = hit
        last[hit] = i
    return sig


def evaluate(kind, C, score, bench, thr, idx_from=0, idx_to=None):
    """Entrée à la clôture J+1 (le signal est connu à la clôture J) pour éviter toute anticipation."""
    cost = B["cost_stock"] if kind == "stock" else B["cost_crypto"]
    rows = _rows(kind)
    sig = _signals(score, thr, B["cooldown_rows"])
    Cv = C.values
    n, m = Cv.shape
    idx_to = n if idx_to is None else idx_to
    if isinstance(bench, pd.DataFrame):
        b = bench.reindex(index=C.index, columns=C.columns).ffill().values
    elif bench is not None:
        b = np.repeat(bench.reindex(C.index).ffill().values[:, None], m, axis=1)
    else:
        b = None
    res = []
    for i in range(max(idx_from, 1), min(idx_to, n - 2)):
        cols = np.where(sig[i])[0]
        for j in cols:
            e = Cv[i + 1, j]
            if not np.isfinite(e) or e <= 0:
                continue
            rec = {"i": i, "j": j, "score": float(score.values[i, j])}
            for h, r in rows.items():
                k = i + 1 + r
                if k >= n:
                    rec[f"r{h}"] = np.nan
                    continue
                path = Cv[i + 2:k + 1, j] / e - 1
                rec[f"r{h}"] = Cv[k, j] / e - 1 - cost
                rec[f"mfe{h}"] = np.nanmax(path) if len(path) else np.nan
                rec[f"mae{h}"] = np.nanmin(path) if len(path) else np.nan
                rec[f"b{h}"] = (b[k, j] / b[i + 1, j] - 1) if b is not None and np.isfinite(b[i + 1, j]) else np.nan
            res.append(rec)
    return pd.DataFrame(res)


def metrics(df):
    out = {"signals": int(len(df))}
    if df.empty:
        return out
    for h in B["horizons_days"]:
        r = df[f"r{h}"].dropna()
        if r.empty:
            continue
        bm = df.loc[r.index, f"b{h}"]
        ex = r - bm.fillna(0)
        out[str(h)] = {"n": int(len(r)), "precision": float((ex > 0).mean()), "false_positive": float((r < 0).mean()),
                       "avg": float(r.mean()), "median": float(r.median()), "avg_excess": float(ex.mean()),
                       "bench_avg": float(bm.mean()) if bm.notna().any() else None,
                       "mae": float(df.loc[r.index, f"mae{h}"].mean()), "mfe": float(df.loc[r.index, f"mfe{h}"].mean())}
    return out


def walk_forward(kind, C, score, bench):
    n = len(C)
    tr, te = B["train_rows"], B["test_rows"]
    if kind == "crypto":
        tr, te = min(tr, 180), min(te, 45)
    folds, oos = [], []
    start = tr
    while start + 20 < n:
        best, best_val = None, -np.inf
        for thr in B["thresholds"]:
            d = evaluate(kind, C, score, bench, thr, start - tr, start - 30)
            if len(d) < 25:
                continue
            v = (d["r14"] - d["b14"].fillna(0)).mean()
            if v > best_val:
                best, best_val = thr, v
        if best is None:
            best = 65
        d = evaluate(kind, C, score, bench, best, start, min(n, start + te))
        folds.append({"from": str(C.index[start].date()), "to": str(C.index[min(n, start + te) - 1].date()),
                      "threshold": best, "train_excess14": None if best_val == -np.inf else float(best_val),
                      "test": metrics(d)})
        oos.append(d)
        start += te
    allo = pd.concat(oos) if oos else pd.DataFrame()
    return folds, metrics(allo)


def research(kind, C, f, score):
    """Que voyait-on 30, 14, 7 et 3 jours avant les grosses hausses ? Et chez les faux départs ?"""
    big = B["big_move_stock"] if kind == "stock" else B["big_move_crypto"]
    h = 21 if kind == "stock" else 30
    fwd = C.shift(-h) / C - 1
    lags = {30: 21, 14: 10, 7: 5, 3: 3} if kind == "stock" else {30: 30, 14: 14, 7: 7, 3: 3}
    feats = {"score": score, "vol_ratio5": f["vol_ratio5"], "obv_slope": f["obv_slope"], "bb_pct": f["bb_pct"],
             "rs20_pct": f["rs20_pct"], "ret20": f["ret20"], "updown_vol": f["updown_vol"], "above50": f["above50"]}
    starts = (fwd > big) & ~(fwd.shift(1) > big)       # premier jour d'une grosse hausse
    fails = (fwd < -0.05) & (score.shift(lags[7]) >= 55)
    table = {}
    for name, fr in feats.items():
        row = {}
        for lag, r in lags.items():
            sh = fr.shift(r)
            w = sh.values[starts.values]
            l = sh.values[fails.values]
            w, l = w[np.isfinite(w)], l[np.isfinite(l)]
            row[str(lag)] = {"winners": float(np.median(w)) if len(w) else None,
                             "failures": float(np.median(l)) if len(l) else None}
        table[name] = row
    # pouvoir discriminant à J-7 : (médiane gagnants - médiane échecs) / écart-type global
    disc = {}
    for name, fr in feats.items():
        sh = fr.shift(lags[7])
        allv = sh.values[np.isfinite(sh.values)]
        w = table[name]["7"]["winners"]
        l = table[name]["7"]["failures"]
        if w is not None and l is not None and len(allv) and np.std(allv) > 0:
            disc[name] = (w - l) / float(np.std(allv))
    return {"events": int(starts.values.sum()), "failures": int(fails.values.sum()), "lags": list(map(str, lags)),
            "table": table, "discrimination": disc,
            "definition": f"Grosse hausse : +{big * 100:.0f} % en {30} jours. Faux départ : score ≥ 55 une semaine "
                          f"avant puis -5 % sur 30 jours."}


def run(kind, C, f, bench, sectors=None):
    log(f"Backtest {kind} : {C.shape[1]} actifs × {C.shape[0]} jours")
    score = partial_score(kind, f, sectors)
    by_tier = {}
    for name, lo in (("WATCH", 50), ("INTERESTING", 65), ("HIGH CONVICTION SETUP", 80)):
        by_tier[name] = metrics(evaluate(kind, C, score, bench, lo))
    folds, oos = walk_forward(kind, C, score, bench)
    res = research(kind, C, f, score)
    return {"kind": kind, "computed_at": iso(), "assets": int(C.shape[1]),
            "period": [str(C.index[0].date()), str(C.index[-1].date())],
            "by_tier": by_tier, "walk_forward": {"folds": folds, "out_of_sample": oos}, "research": res,
            "cost": B["cost_stock"] if kind == "stock" else B["cost_crypto"],
            "caveats": ["Score partiel : seules les composantes prix, volume et force relative sont testées "
                        "(pas d'historique daté gratuit pour les fondamentaux, actualités, on-chain et dérivés).",
                        "Biais du survivant : l'univers testé est la composition actuelle des indices / le top actuel "
                        "des cryptos, ce qui flatte les résultats.",
                        "Entrée au cours de clôture du lendemain du signal, coûts estimés déduits."]}


def similar_stats(bt, kind, score):
    """Comparaison historique pour une alerte : performances des signaux de même niveau."""
    if not bt or kind not in bt:
        return None
    tiers = bt[kind]["by_tier"]
    name = "HIGH CONVICTION SETUP" if score >= 80 else "INTERESTING" if score >= 65 else "WATCH"
    m = tiers.get(name, {})
    h14 = m.get("14")
    if not h14:
        return None
    return {"tier": name, "signals": m.get("signals"), "median14": h14["median"], "precision14": h14["precision"],
            "mae14": h14["mae"], "note": "Signaux historiques de même niveau (score partiel prix/volume), après coûts"}
