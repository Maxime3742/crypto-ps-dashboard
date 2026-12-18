"""Scores explicables (actions et crypto), moteur de risque et règle multi-signaux.
Chaque point attribué est accompagné d'une raison et de la valeur de donnée qui l'a produit."""
import math
from datetime import datetime, timezone

import numpy as np

from . import features as F
from .core import CFG


def _v(x):
    try:
        x = float(x)
        return None if math.isnan(x) or math.isinf(x) else x
    except (TypeError, ValueError):
        return None


def pct(x, d=1):
    return "n.d." if x is None else f"{x * 100:+.{d}f} %"


def ramp(x, lo, hi):
    if x is None:
        return 0.0
    return max(0.0, min(1.0, (x - lo) / (hi - lo)))


class Comp:
    def __init__(self, key, label, mx):
        self.key, self.label, self.max, self.points, self.reasons, self.missing = key, label, mx, 0.0, [], []

    def add(self, pts, reason, source=None, signal=None):
        pts = max(0.0, pts)
        self.points += pts
        if pts >= 0.25 or reason.startswith("✗"):
            self.reasons.append({"text": reason, "points": round(pts, 1), "source": source, "signal": signal})

    def miss(self, what):
        self.missing.append(what)

    def done(self):
        self.points = round(min(self.max, self.points), 1)
        return {"key": self.key, "label": self.label, "max": self.max, "points": self.points,
                "share": round(self.points / self.max, 2) if self.max else 0, "reasons": self.reasons,
                "missing": self.missing}


# --------------------------------------------------------------------------
# Composantes de prix (identiques au backtest) avec leurs raisons
# --------------------------------------------------------------------------
def price_volume_comp(key, label, mx, lv, i, src):
    c = Comp(key, label, mx)
    vr5, vr1, ud, r1 = _v(lv["vol_ratio5"][i]), _v(lv["vol_ratio1"][i]), _v(lv["updown_vol"][i]), _v(lv["ret1"][i])
    if vr5 is None:
        c.miss("historique de volume insuffisant")
    c.add(ramp(vr5, 1.15, 2.5) * 0.45 * mx, f"Volume moyen 5 j à {vr5:.1f}× la normale (50 j)" if vr5 else "", src, "volume_5j")
    if vr1:
        c.add(ramp(vr1, 1.5, 4.0) * (1 if (r1 or 0) > 0 else 0.4) * 0.30 * mx,
              f"Pic de volume du jour : {vr1:.1f}× la médiane 20 j ({'séance en hausse' if (r1 or 0) > 0 else 'séance en baisse'})",
              src, "pic_volume")
    if ud:
        c.add(ramp(ud, 1.1, 2.0) * 0.25 * mx, f"Volume des jours de hausse {ud:.1f}× celui des jours de baisse (20 j)",
              src, "pression_achat")
    return c


def technical_comp(mx, lv, i, src):
    c = Comp("technical", "Structure technique", mx)
    bbp, obv, ud = _v(lv["bb_pct"][i]), _v(lv["obv_slope"][i]), _v(lv["updown_vol"][i])
    b20, b55, tight, vr1 = _v(lv["breakout20"][i]), _v(lv["breakout55"][i]), _v(lv["was_tight"][i]), _v(lv["vol_ratio1"][i])
    a50, s, slope = _v(lv["above50"][i]), _v(lv["sma50_200"][i]), _v(lv["sma50_slope"][i])
    if bbp is None:
        c.miss("moins de 60 jours d'historique")
    if bbp is not None and bbp < 0.5:
        c.add(min(1, (1 - bbp) * 2) * 0.25 * mx if bbp < 0.5 else 0,
              f"Consolidation : bandes de Bollinger dans les {bbp * 100:.0f} % les plus étroites sur 6 mois", src, "consolidation")
    pr = min(1, ramp(obv, 0, 0.35) * 0.6 + ramp(ud, 1.0, 1.8) * 0.4)
    c.add(pr * 0.20 * mx, f"Pression acheteuse : OBV {pct(obv, 0)} du volume 20 j", src, "accumulation")
    brk = min(1, ((b20 or 0) * min(1, ramp(vr1, 1.2, 2.5) * 0.7 + 0.3) + (b55 or 0) * 0.3) * (0.6 + 0.4 * (tight or 0)))
    if b20:
        txt = "Cassure du plus haut 55 j" if b55 else "Cassure du plus haut 20 j"
        txt += f" avec volume {vr1:.1f}×" if vr1 else ""
        txt += " après consolidation" if tight else ""
        c.add(brk * 0.30 * mx, txt, src, "cassure")
    tr = (a50 or 0) * 0.4 + (s or 0) * 0.4 + (0.2 if (slope or 0) > 0 else 0)
    parts = [p for p, ok in (("au-dessus de la moyenne 50 j", a50), ("moyenne 50 j > 200 j", s),
                             ("moyenne 50 j orientée à la hausse", (slope or 0) > 0)) if ok]
    if parts:
        c.add(tr * 0.25 * mx, "Tendance : " + ", ".join(parts), src, "tendance")
    return c


# --------------------------------------------------------------------------
# Risque et validation
# --------------------------------------------------------------------------
def risk_engine(kind, lv, i, extra, vola_median):
    R = CFG["risk"]
    flags = []

    def flag(pen, text, code):
        flags.append({"penalty": pen, "text": text, "code": code})

    r5, r20, rsi, vola = _v(lv["ret5"][i]), _v(lv["ret20"][i]), _v(lv["rsi"][i]), _v(lv["vola20"][i])
    mx5, mx20 = (R["stock_max_ret5"], R["stock_max_ret20"]) if kind == "stock" else (R["crypto_max_ret5"], R["crypto_max_ret20"])
    if (r5 or 0) > mx5 or (r20 or 0) > mx20:
        flag(10, f"Déjà fortement monté ({pct(r5, 0)} sur 5 j, {pct(r20, 0)} sur 20 j) : le mouvement n'est plus précoce", "extension")
    if (rsi or 0) > 78:
        flag(3, f"Suracheté (RSI {rsi:.0f})", "rsi")
    if vola and vola_median and vola > R["vol_multiple"] * vola_median:
        flag(4, f"Volatilité anormale ({vola * 100:.1f} %/j, {vola / vola_median:.1f}× la médiane)", "volatilite")
    if kind == "stock":
        dv = _v(lv["dollar_vol"][i])
        if dv is not None and dv < R["stock_min_dollar_volume"]:
            flag(8, f"Liquidité faible ({dv / 1e6:.1f} M$ échangés par jour)", "liquidite")
    else:
        vol, mcap, fdv = extra.get("volume"), extra.get("mcap"), extra.get("fdv")
        if vol is not None and vol < R["crypto_min_volume"]:
            flag(8, f"Liquidité faible ({vol / 1e6:.2f} M$ sur 24 h)", "liquidite")
        if vol and mcap and vol / mcap > R["crypto_wash_turnover"]:
            flag(6, f"Volume 24 h supérieur à la capitalisation ({vol / mcap:.1f}×) : volume artificiel possible", "wash")
        if mcap and fdv and mcap / fdv < R["crypto_min_circ_ratio"]:
            flag(5, f"Seulement {mcap / fdv * 100:.0f} % de l'offre en circulation : forte dilution à venir possible", "dilution")
        fr = extra.get("funding")
        if fr is not None and fr > R["funding_hot"]:
            flag(4, f"Financement des perpétuels élevé ({fr * 100:.3f} %/8 h) : positions acheteuses surchargées", "funding")
    for e in extra.get("negative_events", [])[:2]:
        flag(8 if e["importance"] >= 3 and e["credibility"] >= 0.6 else 4,
             f"Actualité négative : « {e['title'][:110]} » ({e['source']})", "news_negative")
    pos = extra.get("positive_catalysts", [])
    if pos and all(e["credibility"] < 0.5 for e in pos):
        flag(2, "Catalyseurs positifs rapportés uniquement par des sources peu fiables", "news_unreliable")
    if extra.get("dilution_news"):
        flag(6, "Annonce d'émission ou de dilution récente", "dilution")
    pen = min(CFG["risk"]["max_penalty"], sum(f["penalty"] for f in flags))
    return flags, pen


def contradictions(kind, lv, i, extra):
    out = []
    if _v(lv["above200"][i]) == 0:
        out.append("Le prix reste sous sa moyenne 200 j (tendance de fond baissière)")
    if (_v(lv["ret1"][i]) or 0) < -0.04:
        out.append(f"Dernière séance en forte baisse ({pct(_v(lv['ret1'][i]), 1)})")
    if extra.get("eps_down"):
        out.append("Les analystes abaissent leurs estimations de bénéfice")
    s = extra.get("sentiment7")
    if s is not None and s < -0.15:
        out.append(f"Sentiment des actualités négatif sur 7 j ({s:+.2f})")
    if (extra.get("funding") or 0) < -0.0003 and (_v(lv["ret5"][i]) or 0) < 0:
        out.append("Financement négatif et prix en baisse : les vendeurs à découvert dominent")
    if extra.get("downgrades", 0) > extra.get("upgrades", 0):
        out.append(f"{extra['downgrades']} abaissements d'analystes contre {extra.get('upgrades', 0)} relèvements (30 j)")
    return out


def finalize(comps, flags, pen):
    A = CFG["alerts"]
    raw = sum(c["points"] for c in comps)
    strong = [c["label"] for c in comps if c["share"] >= A["strong_share"]]
    score = max(0.0, raw - pen)
    cap_note = None
    if len(strong) < A["min_strong_for_watch"] and score > A["watch"] - 1:
        score, cap_note = A["watch"] - 1, f"Plafonné à {A['watch'] - 1} : moins de {A['min_strong_for_watch']} familles de signaux fortes"
    elif len(strong) < A["min_strong_for_interesting"] and score > A["interesting"] - 1:
        score, cap_note = A["interesting"] - 1, f"Plafonné à {A['interesting'] - 1} : moins de {A['min_strong_for_interesting']} familles de signaux fortes"
    score = round(min(100.0, score), 1)
    total_missing = sum(1 for c in comps if c["missing"] and c["points"] == 0)
    return {"score": score, "raw": round(raw, 1), "penalty": pen, "strong": strong, "cap_note": cap_note,
            "tier": tier(score), "coverage": round(1 - total_missing / len(comps), 2)}


def tier(score):
    A = CFG["alerts"]
    if score >= A["high"]:
        return "HIGH CONVICTION SETUP"
    if score >= A["interesting"]:
        return "INTERESTING"
    if score >= A["watch"]:
        return "WATCH"
    return None


# --------------------------------------------------------------------------
# ACTIONS
# --------------------------------------------------------------------------
def stock_fundamentals_comp(fd, news, mx):
    c = Comp("fundamentals", "Catalyseurs fondamentaux", mx)
    src = "Yahoo Finance"
    if not fd:
        c.miss("fondamentaux non analysés (hors des candidats du jour)")
    else:
        rg, eg = _v(fd.get("revenueGrowth")), _v(fd.get("earningsGrowth") or fd.get("earningsQuarterlyGrowth"))
        if rg is None:
            c.miss("croissance du chiffre d'affaires")
        c.add(ramp(rg, 0.05, 0.30) * 0.24 * mx, f"Chiffre d'affaires {pct(rg, 0)} sur un an", src, "croissance_ca")
        c.add(ramp(eg, 0.05, 0.40) * 0.20 * mx, f"Bénéfices {pct(eg, 0)} sur un an", src, "croissance_benefices")
        su = _v(fd.get("last_surprise_pct"))
        if su is not None:
            c.add(ramp(su, 2, 15) * 0.20 * mx, f"Derniers résultats {su:+.1f} % au-dessus du consensus" if su > 0
                  else f"✗ Derniers résultats {su:+.1f} % vs consensus", src, "surprise")
        ne = fd.get("next_earnings")
        if ne:
            days = (datetime.fromisoformat(ne.replace("Z", "+00:00")) - datetime.now(timezone.utc)).days
            if 3 <= days <= 30 and ((rg or 0) > 0.05 or (su or 0) > 0):
                c.add(0.12 * mx, f"Résultats attendus dans {days} j, avec des fondamentaux en amélioration", src, "resultats_proches")
    cats = news.get("positive_catalysts", [])
    if cats:
        best = cats[0]
        c.add(min(1, best["impact"] / 2) * 0.24 * mx,
              f"Catalyseur : {', '.join(best['tags']) or 'actualité positive'} — « {best['title'][:100]} » ({best['source']})",
              best["link"], "catalyseur_news")
    return c


def analysts_comp(fd, mx):
    c = Comp("analysts", "Révisions des analystes", mx)
    if not fd:
        c.miss("révisions non analysées (hors candidats)")
        return c
    r0, r1 = _v(fd.get("eps_rev30_0y")), _v(fd.get("eps_rev30_+1y"))
    rev = r0 if r0 is not None else r1
    if rev is None:
        c.miss("tendance des estimations indisponible")
    else:
        c.add(ramp(rev, 0.005, 0.08) * 0.6 * mx, f"Estimation de bénéfice annuel révisée {pct(rev)} en 30 j"
              if rev > 0 else f"✗ Estimation de bénéfice révisée {pct(rev)} en 30 j", "Yahoo Finance", "revisions_bpa")
    up, dn = fd.get("upgrades_30d"), fd.get("downgrades_30d")
    if up is not None:
        net = (up or 0) - (dn or 0)
        c.add(ramp(net, 0, 3) * 0.4 * mx, f"{up} relèvement(s) contre {dn} abaissement(s) de recommandation en 30 j",
              "Yahoo Finance", "relevements")
    return c


def news_comp(news, mx, label="Actualités et sentiment", key="news"):
    c = Comp(key, label, mx)
    s, n7, n14 = news.get("sentiment7"), news.get("count7", 0), news.get("count14", 0)
    if not n14:
        c.miss("aucune actualité trouvée sur 14 j")
        return c
    if s is not None:
        c.add(ramp(s, 0.05, 0.6) * 0.6 * mx, f"Sentiment moyen pondéré par la fiabilité : {s:+.2f} ({n7} articles sur 7 j)",
              "flux RSS", "sentiment")
    if n14 and n7 > (n14 - n7) * 1.5 and n7 >= 3:
        c.add(0.2 * mx, f"Couverture médiatique en hausse ({n7} articles cette semaine contre {n14 - n7} la précédente)",
              "flux RSS", "attention")
    hi = [e for e in news.get("positive_catalysts", []) if e["credibility"] >= 0.8]
    if hi:
        c.add(0.2 * mx, f"Couverture positive par une source fiable ({hi[0]['source']})", hi[0]["link"], "source_fiable")
    return c


def score_stocks(universe, C, V, bench_by_ticker, fund, news_events, news_summ):
    from .news import summarize
    W = CFG["weights"]["stock"]
    sectors = {s["ticker"]: (fund.get(s["ticker"], {}) or {}).get("sector") or s.get("sector") or "Autre" for s in universe}
    f = F.compute(C, V, bench_by_ticker)
    secm = F.sector_momentum(f, sectors)
    lv = {k: v.iloc[-1] for k, v in f.items()}
    lsec = secm.iloc[-1]
    vola_med = _v(lv["vola20"].median())
    meta = {s["ticker"]: s for s in universe}
    out = []
    for t in C.columns:
        if t not in meta:
            continue
        fd = fund.get(t)
        nw = news_summ.get(t) or summarize(news_events, t)
        src = "Yahoo Finance (cours)"
        comps = [price_volume_comp("volume", "Anomalie de volume", W["volume"], lv, t, src).done(),
                 stock_fundamentals_comp(fd, nw, W["fundamentals"]).done(),
                 technical_comp(W["technical"], lv, t, src).done()]
        rs = Comp("relative_strength", "Force relative et secteur", W["relative_strength"])
        r20p, r60p, sp = _v(lv["rs20_pct"][t]), _v(lv["rs60_pct"][t]), _v(lsec.get(t))
        rs.add(ramp(r20p, 0.5, 0.95) * 0.55 * rs.max, f"Surperforme l'indice de {pct(_v(lv['rs20'][t]), 0)} sur 20 j "
               f"(top {100 - (r20p or 0) * 100:.0f} %)", src, "force_relative")
        rs.add(ramp(r60p, 0.5, 0.95) * 0.25 * rs.max, f"Surperformance sur 60 j : {pct(_v(lv['rs60'][t]), 0)}", src, "force_relative_60")
        rs.add((sp or 0) * 0.20 * rs.max, f"Secteur {sectors.get(t)} dans le top {100 - (sp or 0) * 100:.0f} % des secteurs", src, "rotation")
        comps.append(rs.done())
        comps.append(analysts_comp(fd, W["analysts"]).done())
        comps.append(news_comp(nw, W["news"]).done())
        extra = {"negative_events": nw.get("negative_events", []), "positive_catalysts": nw.get("positive_catalysts", []),
                 "sentiment7": nw.get("sentiment7"),
                 "dilution_news": any("Émission / dilution" in e["tags"] for e in nw.get("negative_events", [])),
                 "eps_down": (_v((fd or {}).get("eps_rev30_0y")) or 0) < -0.02,
                 "upgrades": (fd or {}).get("upgrades_30d") or 0, "downgrades": (fd or {}).get("downgrades_30d") or 0}
        flags, pen = risk_engine("stock", lv, t, extra, vola_med)
        fin = finalize(comps, flags, pen)
        m = meta[t]
        out.append({"type": "stock", "id": t, "ticker": t, "name": (fd or {}).get("longName") or m["name"],
                    "sector": sectors.get(t), "region": m["region"], "exchange": "/".join(m["indices"]),
                    "price": _v(C[t].dropna().iloc[-1]), "currency": (fd or {}).get("currency"),
                    "price_date": str(C[t].dropna().index[-1].date()),
                    "mcap": _v((fd or {}).get("marketCap")), "liquidity": _v(lv["dollar_vol"][t]),
                    "chg1": _v(lv["ret1"][t]), "chg5": _v(lv["ret5"][t]), "chg20": _v(lv["ret20"][t]),
                    "components": comps, "risks": flags, "contradictions": contradictions("stock", lv, t, extra),
                    "news": nw.get("latest", [])[:6], "catalysts": nw.get("positive_catalysts", [])[:3],
                    "analyst_actions": (fd or {}).get("analyst_actions", []),
                    "fund_checked": bool(fd), "next_earnings": (fd or {}).get("next_earnings"), **fin})
    return out, f


def prescreen_stocks(C, V, bench_by_ticker, n):
    """Classement rapide sur les seuls prix, pour choisir les candidats à analyser en profondeur."""
    W = CFG["weights"]["stock"]
    f = F.compute(C, V, bench_by_ticker)
    pts = (F.volume_points(f, W["volume"]) + F.technical_points(f, W["technical"])
           + F.rs_points(f, W["relative_strength"])).iloc[-1]
    ext = (f["ret5"].iloc[-1] > CFG["risk"]["stock_max_ret5"]) | (f["ret20"].iloc[-1] > CFG["risk"]["stock_max_ret20"])
    pts[ext] -= 10
    return list(pts.sort_values(ascending=False).head(n).index)


# --------------------------------------------------------------------------
# CRYPTO
# --------------------------------------------------------------------------
def score_crypto(coins, C, V, btc, llama, deriv, snaps, trending, fng, news_summ):
    from .crypto import snapshot_change
    W = CFG["weights"]["crypto"]
    f = F.compute(C, V, btc)
    lv = {k: v.iloc[-1] for k, v in f.items()}
    vola_med = _v(lv["vola20"].median())
    fng_now = fng[0]["value"] if fng else None
    out = []
    for c in coins:
        cid = c["id"]
        if cid not in C.columns:
            continue
        sym = (c.get("symbol") or "").upper()
        nw = news_summ.get(cid, {})
        vol, mcap, fdv = _v(c.get("total_volume")), _v(c.get("market_cap")), _v(c.get("fully_diluted_valuation"))
        src = "CoinGecko"
        # Volume et liquidité
        vc = price_volume_comp("volume_liquidity", "Volume et liquidité", W["volume_liquidity"], lv, cid, src)
        vc.points *= 0.75
        for r in vc.reasons:
            r["points"] = round(r["points"] * 0.75, 1)
        turn = vol / mcap if vol and mcap else None
        if turn is not None and 0.03 <= turn <= 0.6:
            vc.add(0.15 * vc.max, f"Rotation saine : volume 24 h = {turn * 100:.0f} % de la capitalisation", src, "rotation")
        if vol and vol >= 5e6:
            vc.add(ramp(vol, 5e6, 1e8) * 0.10 * vc.max, f"Liquidité : {vol / 1e6:.0f} M$ échangés sur 24 h", src, "liquidite")
        # On-chain (DefiLlama)
        oc = Comp("onchain", "Activité on-chain", W["onchain"])
        p, fe, dx, ch = llama["protocols"].get(cid), llama["fees"].get(cid), llama["dex"].get(cid), llama["chains"].get(cid)
        if p and p.get("tvl_chg_7d") is not None:
            oc.add(ramp(p["tvl_chg_7d"], 0.02, 0.25) * 0.35 * oc.max,
                   f"TVL {pct(p['tvl_chg_7d'], 0)} en 7 j ({p['tvl'] / 1e6:,.0f} M$)", "DefiLlama", "tvl")
        if fe and fe.get("chg30") is not None:
            oc.add(ramp(fe["chg30"], 0.05, 0.6) * 0.35 * oc.max,
                   f"Revenus du protocole {pct(fe['chg30'], 0)} sur 30 j vs les 30 j précédents", "DefiLlama", "revenus")
        if dx and dx.get("chg7") is not None:
            oc.add(ramp(dx["chg7"], 0.05, 0.8) * 0.15 * oc.max, f"Volumes DEX {pct(dx['chg7'], 0)} sur 7 j", "DefiLlama", "dex")
        if ch:
            cc = snapshot_change(snaps, "chain_tvl", cid, 7)
            if cc is not None:
                oc.add(ramp(cc, 0.02, 0.25) * 0.40 * oc.max, f"TVL de la chaîne {ch['chain']} {pct(cc, 0)} en 7 j",
                       "DefiLlama", "tvl_chaine")
            else:
                oc.miss("historique de TVL de la chaîne en cours de constitution")
        if not (p or fe or dx or ch):
            oc.miss("aucune donnée on-chain gratuite pour ce token (flux d'exchanges non couverts)")
        # Catalyseurs et développement
        ca = Comp("catalysts", "Catalyseurs et développement", W["catalysts"])
        cats = nw.get("positive_catalysts", [])
        if cats:
            b = cats[0]
            ca.add(min(1, b["impact"] / 2) * 0.45 * ca.max,
                   f"Catalyseur : {', '.join(b['tags']) or 'actualité positive'} — « {b['title'][:100]} » ({b['source']})",
                   b["link"], "catalyseur_news")
        if fe and fe.get("t30") and mcap:
            rev_y = fe["t30"] * 365 / 30
            ps = mcap / rev_y if rev_y else None
            if ps:
                ca.add(ramp(-math.log10(ps), -math.log10(60), -math.log10(3)) * 0.35 * ca.max,
                       f"Valorisation : P/S {ps:.1f}× ({rev_y / 1e6:.1f} M$ de revenus annualisés)", "DefiLlama + CoinGecko", "ps")
        if fe and (fe.get("chg30") or 0) > 0.1:
            ca.add(0.20 * ca.max, "Revenus en croissance : le protocole gagne plus", "DefiLlama", "croissance_revenus")
        ca.miss("activité de développement (GitHub) non suivie en version gratuite")
        # Flux de capitaux et dérivés
        fl = Comp("flows_derivatives", "Flux et dérivés", W["flows_derivatives"])
        d = deriv.get(sym)
        fr = d.get("funding") if d else None
        if d:
            oi7 = snapshot_change(snaps, "oi", sym, 7)
            r7 = _v(lv["ret20"][cid])
            r7 = _v(c.get("price_change_percentage_7d_in_currency"))
            r7 = r7 / 100 if r7 is not None else None
            if oi7 is not None:
                calm = 1.0 if (r7 or 0) < 0.10 else 0.5
                fl.add(ramp(oi7, 0.05, 0.40) * calm * 0.5 * fl.max,
                       f"Intérêt ouvert {pct(oi7, 0)} en 7 j (prix {pct(r7, 0)}) : capitaux qui entrent", src, "open_interest")
            else:
                fl.miss("historique de l'intérêt ouvert en cours de constitution (7 j nécessaires)")
            if fr is not None:
                if -0.0001 <= fr <= 0.0002:
                    fl.add(0.25 * fl.max, f"Financement neutre ({fr * 100:.4f} %/8 h) : pas de surchauffe", src, "funding")
                elif fr < -0.0001 and (r7 or 0) > 0:
                    fl.add(0.35 * fl.max, f"Financement négatif ({fr * 100:.4f} %/8 h) alors que le prix monte : "
                           "vendeurs à découvert sous pression", src, "squeeze")
            if d["oi"] and mcap:
                fl.add(ramp(d["oi"] / mcap, 0.02, 0.15) * 0.25 * fl.max,
                       f"Marché dérivé actif : intérêt ouvert = {d['oi'] / mcap * 100:.0f} % de la capi ({d['venues']} marchés)",
                       src, "derives_actifs")
        else:
            fl.miss("pas de contrat perpétuel recensé")
        # Sentiment
        se = Comp("sentiment", "Sentiment de marché", W["sentiment"])
        if cid in trending:
            se.add(0.4 * se.max, f"Parmi les recherches tendance sur CoinGecko (n° {trending.index(cid) + 1})", src, "tendance")
        s7 = nw.get("sentiment7")
        if s7 is not None:
            se.add(ramp(s7, 0.05, 0.6) * 0.4 * se.max, f"Sentiment des actualités {s7:+.2f} ({nw.get('count7', 0)} articles 7 j)",
                   "flux RSS", "sentiment")
        if fng_now is not None and 20 <= fng_now <= 60 and (_v(lv["rs20_pct"][cid]) or 0) > 0.6:
            se.add(0.2 * se.max, f"Résiste dans un marché prudent (Fear & Greed {fng_now})", "alternative.me", "regime")
        comps = [vc.done(), oc.done(), technical_comp(W["technical"], lv, cid, src).done(), ca.done(), fl.done(), se.done()]
        extra = {"volume": vol, "mcap": mcap, "fdv": fdv, "funding": fr,
                 "negative_events": nw.get("negative_events", []), "positive_catalysts": cats,
                 "sentiment7": s7}
        flags, pen = risk_engine("crypto", lv, cid, extra, vola_med)
        fin = finalize(comps, flags, pen)
        out.append({"type": "crypto", "id": cid, "ticker": sym, "name": c.get("name"),
                    "sector": (p or {}).get("category") or ("Chaîne L1/L2" if ch else "Autre"), "region": "Crypto",
                    "exchange": "CoinGecko", "price": _v(c.get("current_price")), "currency": "USD",
                    "price_date": c.get("last_updated"), "mcap": mcap, "fdv": fdv, "liquidity": vol,
                    "chg1": (_v(c.get("price_change_percentage_24h_in_currency")) or 0) / 100,
                    "chg5": (_v(c.get("price_change_percentage_7d_in_currency")) or 0) / 100,
                    "chg20": (_v(c.get("price_change_percentage_30d_in_currency")) or 0) / 100,
                    "rank": c.get("market_cap_rank"),
                    "components": comps, "risks": flags,
                    "contradictions": contradictions("crypto", lv, cid, extra),
                    "news": nw.get("latest", [])[:6], "catalysts": cats[:3], **fin})
    return out, f
