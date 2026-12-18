"""Génère les fichiers JSON du tableau de bord et copie l'interface web."""
import shutil

import numpy as np

from .core import ROOT, SITE, SOURCES, iso, write_json

LIST_KEYS = ("type", "id", "ticker", "name", "sector", "region", "exchange", "price", "currency", "mcap",
             "liquidity", "chg1", "chg5", "chg20", "score", "tier", "is_new", "new_signals", "prev_score",
             "coverage", "penalty", "rank", "fund_checked")


def _hist(series_pair, days=200):
    c, v = series_pair
    c = c.dropna().tail(days)
    v = v.reindex(c.index)
    return [[str(d.date()), round(float(p), 6), None if not np.isfinite(x) else round(float(x))]
            for d, p, x in zip(c.index, c.values, v.values)]


def build(assets, histories, events, alert_hist, bt, fng, state):
    SITE.mkdir(parents=True, exist_ok=True)
    for f in (ROOT / "web").iterdir():
        if f.is_file():
            shutil.copy(f, SITE / f.name)
    (SITE / "assets").mkdir(exist_ok=True)
    for a in assets:
        comps_small = [{"key": c["key"], "label": c["label"], "points": c["points"], "max": c["max"]} for c in a["components"]]
        a["components_small"] = comps_small
        a["top_reasons"] = [r["text"] for c in sorted(a["components"], key=lambda c: -c["points"])
                            for r in c["reasons"] if r["points"] > 0][:3]
        a["risk_count"] = len(a["risks"])
        detail = dict(a)
        detail["history"] = _hist(histories[f"{a['type']}:{a['id']}"]) if f"{a['type']}:{a['id']}" in histories else []
        write_json(SITE / "assets" / f"{a['type']}_{a['id'].replace('^', '_').replace('/', '_')}.json", detail)
    lst = [{**{k: a.get(k) for k in LIST_KEYS}, "components": a["components_small"], "top_reasons": a["top_reasons"],
            "risk_count": a["risk_count"], "risks_short": [f["text"] for f in a["risks"]][:2]} for a in assets]
    write_json(SITE / "summary.json", {
        "generated_at": iso(), "assets": lst, "fear_greed": fng[:30], "state": state,
        "sources": SOURCES, "counts": {
            "stock": sum(1 for a in assets if a["type"] == "stock"),
            "crypto": sum(1 for a in assets if a["type"] == "crypto"),
            "alerts": sum(1 for a in assets if a["tier"]), "new": sum(1 for a in assets if a.get("is_new"))}})
    write_json(SITE / "news.json", events[:400])
    write_json(SITE / "alerts.json", sorted(alert_hist, key=lambda e: e["ts"], reverse=True)[:500])
    write_json(SITE / "backtest.json", bt)
