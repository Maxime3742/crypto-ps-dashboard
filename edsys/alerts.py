"""Alertes WATCH / INTERESTING / HIGH CONVICTION SETUP : classements de recherche,
pas des probabilités ni des recommandations d'achat."""
import json
from datetime import datetime, timedelta, timezone

from .core import CFG, DATA, STORE, iso, read_json, write_json

HIST = DATA / "alerts_history.jsonl"
LAST = STORE / "last_signals.json"
ORDER = {None: 0, "WATCH": 1, "INTERESTING": 2, "HIGH CONVICTION SETUP": 3}


def _signals(a):
    return {r["signal"] for c in a["components"] for r in c["reasons"] if r.get("signal") and r["points"] > 0}


def load_history(days=90):
    if not HIST.exists():
        return []
    cut = iso(datetime.now(timezone.utc) - timedelta(days=days))
    out = []
    for line in HIST.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
            if e["ts"] >= cut:
                out.append(e)
        except (json.JSONDecodeError, KeyError):
            pass
    return out


def process(assets, similar):
    """Marque les nouveaux signaux, crée les alertes, ajoute l'historique. similar : fn(asset) -> stats backtest."""
    last = read_json(LAST, {}) or {}
    hist = load_history()
    cut = iso(datetime.now(timezone.utc) - timedelta(days=CFG["alerts"]["dedupe_days"]))
    recent_best = {}
    for e in hist:
        if e["ts"] >= cut:
            k = f"{e['type']}:{e['id']}"
            recent_best[k] = max(recent_best.get(k, 0), ORDER.get(e["tier"], 0))
    new_alerts, new_last = [], {}
    ts = iso()
    for a in assets:
        k = f"{a['type']}:{a['id']}"
        sig = _signals(a)
        prev = set(last.get(k, {}).get("signals", []))
        a["new_signals"] = sorted(sig - prev) if k in last else []
        a["prev_score"] = last.get(k, {}).get("score")
        new_last[k] = {"signals": sorted(sig), "score": a["score"], "tier": a["tier"]}
        a["is_new"] = bool(a["tier"]) and ORDER[a["tier"]] > recent_best.get(k, 0)
        if a["tier"]:
            a["similar"] = similar(a)
        if a["is_new"]:
            rec = {"ts": ts, "type": a["type"], "id": a["id"], "ticker": a["ticker"], "name": a["name"],
                   "tier": a["tier"], "score": a["score"], "price": a["price"], "currency": a.get("currency"),
                   "price_date": a.get("price_date"),
                   "scores": {c["key"]: c["points"] for c in a["components"]},
                   "reasons": [r["text"] for c in a["components"] for r in c["reasons"] if r["points"] > 0][:8],
                   "risks": [f["text"] for f in a["risks"]], "new_signals": a["new_signals"]}
            new_alerts.append(rec)
    if new_alerts:
        with open(HIST, "a", encoding="utf-8") as f:
            for r in new_alerts:
                f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
    write_json(LAST, new_last)
    return new_alerts, load_history()


def evaluate_history(hist, price_of):
    """Performance réelle des alertes passées (suivi en continu, pas un backtest)."""
    out = []
    for e in hist:
        p_now = price_of(e["type"], e["id"])
        perf = p_now / e["price"] - 1 if p_now and e.get("price") else None
        out.append({**e, "price_now": p_now, "perf": perf})
    return out
