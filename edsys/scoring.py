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
    W = F.TECH_W
    c = Comp("technical", "Structure technique", mx)
    g = lambda k: _v(lv[k][i])
    bbp, obv, ud = g("bb_pct"), g("obv_slope"), g("updown_vol")
    b20, b55, tight, vr1, vr5 = g("breakout20"), g("breakout55"), g("was_tight"), g("vol_ratio1"), g("vol_ratio5")
    if bbp is None:
        c.miss("moins de 60 jours d'historique")
    early, rng40, r20 = g("early_breakout"), g("range40"), g("ret20")
    if early:
        vr = max(vr5 or 0, vr1 or 0)
        c.add(early * W["early"] * mx, f"★ Configuration recherchée : {rng40 * 100:.0f} % d'amplitude sur 8 semaines, le prix sort "
              f"du haut du couloir avec un volume {vr:.1f}× la normale, sans avoir encore explosé ({pct(r20, 0)} sur 20 j)",
              src, "sortie_de_couloir")
    if bbp is not None and bbp < 0.5:
        c.add(min(1, (1 - bbp) * 2) * W["squeeze"] * mx,
              f"Compression : bandes de Bollinger parmi les {bbp * 100:.0f} % les plus étroites sur 6 mois", src, "consolidation")
    if g("bb_expand"):
        c.add(W["expansion"] * mx, "Expansion de volatilité après compression", src, "expansion")
    pr = min(1, ramp(obv, 0, 0.35) * 0.6 + ramp(ud, 1.0, 1.8) * 0.4)
    c.add(pr * W["pressure"] * mx, f"Pression acheteuse : OBV {pct(obv, 0)} du volume 20 j", src, "accumulation")
    brk = min(1, ((b20 or 0) * min(1, ramp(vr1, 1.2, 2.5) * 0.7 + 0.3) + (b55 or 0) * 0.3) * (0.6 + 0.4 * (tight or 0)))
    if b20:
        txt = "Franchissement de la résistance 55 j" if b55 else "Franchissement de la résistance 20 j"
        txt += f" avec volume {vr1:.1f}×" if vr1 else ""
        c.add(brk * W["breakout"] * mx, txt, src, "cassure")
    x20, a20, a50, s, slope = g("cross20"), g("above20"), g("above50"), g("sma50_200"), g("sma50_slope")
    tr = min(1, (x20 or 0) * 0.3 + (a20 or 0) * 0.15 + (a50 or 0) * 0.25 + (s or 0) * 0.15 + (0.15 if (slope or 0) > 0 else 0))
    parts = [p for p, ok in (("repasse au-dessus de la moyenne 20 j", x20), ("au-dessus de la moyenne 20 j", a20 and not x20),
                             ("au-dessus de la moyenne 50 j", a50), ("moyenne 50 j > 200 j", s),
                             ("moyenne 50 j orientée à la hausse", (slope or 0) > 0)) if ok]
    if parts:
        c.add(tr * W["trend"] * mx, "Tendance : " + ", ".join(parts), src, "tendance")
    rz, rsi = g("rsi_zone"), g("rsi")
    if rz:
        c.add(rz * W["rsi"] * mx, f"RSI {rsi:.0f} : élan positif sans surchauffe (zone 50–70)", src, "rsi")
    if g("macd_cross"):
        c.add(W["macd"] * mx, "Croisement haussier du MACD (5 derniers jours)", src, "macd")
    return c


def crypto_volume_comp(mx, lv, i, src):
    """Version crypto : le volume compte surtout quand il monte AVANT le prix."""
    W = F.CRYPTO_VOL_W
    c = Comp("volume_liquidity", "Volume et liquidité", mx)
    g = lambda k: _v(lv[k][i])
    vr5, vr1, ud, r5, fresh, build = g("vol_ratio5"), g("vol_ratio1"), g("updown_vol"), g("ret5"), g("fresh"), g("vol_build")
    if vr5 is None:
        c.miss("historique de volume insuffisant")
    if build:
        c.add(build * W["build"] * mx, f"Volume 5 j à {vr5:.1f}× la normale alors que le prix bouge peu ({pct(r5, 0)} sur 5 j) : "
              "intérêt qui monte avant le prix", src, "volume_avant_prix")
    elif vr5 and vr5 > 1.5 and (r5 or 0) > 0.15:
        c.add(0, f"✗ Volume {vr5:.1f}× la normale, mais le prix a déjà pris {pct(r5, 0)} sur 5 j : non compté", src)
    if ud and fresh:
        c.add(ramp(ud, 1.1, 2.0) * fresh * W["pressure"] * mx,
              f"Volume des jours de hausse {ud:.1f}× celui des jours de baisse (20 j)", src, "pression_achat")
    if vr1 and fresh:
        c.add(ramp(vr1, 1.5, 4.0) * fresh * W["spike"] * mx, f"Pic de volume du jour : {vr1:.1f}× la médiane 20 j", src, "pic_volume")
    return c


def crypto_technical_comp(mx, lv, i, src):
    """Version crypto : accumulation, compression et couloir, plutôt que tendance déjà lancée."""
    W = F.CRYPTO_TECH_W
    c = Comp("technical", "Structure technique", mx)
    g = lambda k: _v(lv[k][i])
    bbp, obv, ud, r20, rng40, pos = g("bb_pct"), g("obv_slope"), g("updown_vol"), g("ret20"), g("range40"), g("pos40")
    fresh = g("fresh") or 0
    if bbp is None:
        c.miss("moins de 60 jours d'historique")
    qa = g("quiet_accum")
    if qa:
        c.add(qa * W["accum"] * mx, f"★ Accumulation discrète : OBV {pct(obv, 0)} du volume 20 j"
              + (f", volume acheteur {ud:.1f}× le vendeur" if ud else "") + f", alors que le prix est à {pct(r20, 0)} sur 20 j",
              src, "accumulation_discrete")
    elif (obv or 0) > 0.15 and (r20 or 0) > 0.2:
        c.add(0, f"✗ Achats nets (OBV {pct(obv, 0)}), mais le prix a déjà pris {pct(r20, 0)} sur 20 j : non compté", src)
    co = g("coil")
    if co:
        c.add(co * W["coil"] * mx, f"★ Ressort comprimé : {rng40 * 100:.0f} % d'amplitude sur 8 semaines, prix dans le haut "
              f"du couloir ({pos * 100:.0f} %) sans en être sorti", src, "couloir")
    if bbp is not None and bbp < 0.5:
        c.add(min(1, (1 - bbp) * 2) * W["squeeze"] * mx,
              f"Compression : bandes de Bollinger parmi les {bbp * 100:.0f} % les plus étroites sur 6 mois", src, "consolidation")
    early = g("early_breakout")
    if early and fresh:
        vr = max(g("vol_ratio5") or 0, g("vol_ratio1") or 0)
        c.add(early * fresh * W["early"] * mx, f"Sortie de couloir tout juste amorcée avec un volume {vr:.1f}× la normale "
              f"({pct(r20, 0)} sur 20 j)", src, "sortie_de_couloir")
    rn, rsi = g("rsi_neutral"), g("rsi")
    if rn:
        c.add(rn * W["rsi"] * mx, f"RSI {rsi:.0f} : neutre, l'élan n'a pas encore démarré", src, "rsi")
    if g("base_ok"):
        c.add(W["base"] * mx, "Pas de tendance de fond baissière (moyenne 50 j stable ou en hausse)", src, "base")
    if g("macd_cross") and fresh:
        c.add(fresh * W["macd"] * mx, "Croisement haussier du MACD (5 derniers jours)", src, "macd")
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
    if kind == "crypto":
        ep = max(ramp(r5, R["crypto_ext_ret5_lo"], R["crypto_ext_ret5_hi"]),
                 ramp(r20, R["crypto_ext_ret20_lo"], R["crypto_ext_ret20_hi"])) * R["crypto_ext_penalty"]
        if ep >= 1:
            flag(round(ep, 1), f"Déjà monté ({pct(r5, 0)} sur 5 j, {pct(r20, 0)} sur 20 j) : on arrive après le départ", "extension")
    elif (r5 or 0) > mx5 or (r20 or 0) > mx20:
        flag(10, f"Déjà fortement monté ({pct(r5, 0)} sur 5 j, {pct(r20, 0)} sur 20 j) : le mouvement n'est plus précoce", "extension")
    if (rsi or 0) > 78:
        flag(3, f"Suracheté (RSI {rsi:.0f})", "rsi")
    if vola and vola_median and vola > R["vol_multiple"] * vola_median:
        flag(4, f"Volatilité anormale ({vola * 100:.1f} %/j, {vola / vola_median:.1f}× la médiane)", "volatilite")
    low_liq = False
    if kind == "stock":
        dv = _v(lv["dollar_vol"][i])
        if dv is not None and dv < R["stock_min_dollar_volume"]:
            low_liq = True
            flag(8, f"Liquidité faible ({dv / 1e6:.1f} M échangés par jour)", "liquidite")
        mc = extra.get("mcap")
        if mc is not None and mc < R["stock_min_mcap"]:
            flag(5, f"Capitalisation faible ({mc / 1e6:.0f} M)", "petite_capi")
        sp = extra.get("spread")
        if sp is not None and sp > R["stock_max_spread"]:
            flag(4, f"Écart achat-vente important ({sp * 100:.1f} %)", "spread")
        sg = extra.get("shares_growth")
        if sg is not None and sg > R["stock_max_share_growth"]:
            flag(6, f"Nombre d'actions en circulation {pct(sg, 0)} ({extra.get('shares_basis', '')}) : dilution", "dilution_actions")
    else:
        vol, mcap, fdv = extra.get("volume"), extra.get("mcap"), extra.get("fdv")
        if vol is not None and vol < R["crypto_min_volume"]:
            low_liq = True
            flag(8, f"Liquidité faible ({vol / 1e6:.2f} M$ sur 24 h)", "liquidite")
        if mcap is not None and mcap < R["crypto_min_mcap"]:
            flag(5, f"Capitalisation faible ({mcap / 1e6:.0f} M$)", "petite_capi")
        if vol and mcap and vol / mcap > R["crypto_wash_turnover"]:
            flag(6, f"Volume 24 h supérieur à la capitalisation ({vol / mcap:.1f}×) : volume artificiel possible", "wash")
        if mcap and fdv and mcap / fdv < R["crypto_min_circ_ratio"]:
            flag(5, f"Seulement {mcap / fdv * 100:.0f} % de l'offre en circulation : forte dilution à venir possible", "dilution")
        fr = extra.get("funding")
        if fr is not None and fr > R["funding_hot"]:
            flag(4, f"Financement des perpétuels élevé ({fr * 100:.3f} %/8 h) : positions acheteuses surchargées", "funding")
    liq = _v(lv["dollar_vol"][i]) if kind == "stock" else extra.get("volume")
    floor = R["stock_min_dollar_volume"] if kind == "stock" else R["crypto_min_volume"]
    if (r20 or 0) > 1.0 and (low_liq or (liq is not None and liq < 5 * floor)):
        flag(8, f"Hausse de {pct(r20, 0)} en 20 j sur un actif peu liquide : manipulation possible", "manipulation")
    elif (r5 or 0) > mx5 and not extra.get("positive_catalysts") and low_liq:
        flag(4, "Forte hausse sans actualité ni liquidité pour l'expliquer", "manipulation")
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
FX = {"USD": 1.0, "EUR": 1.08, "GBP": 1.27, "GBp": 0.0127, "CHF": 1.13}   # ordre de grandeur, pour comparer un contrat au CA


def contract_ratio(event, fd):
    """Taille d'une annonce rapportée au chiffre d'affaires annuel : un contrat de 500 M$ pour 100 M$ de CA = 5×."""
    amt, rev = event.get("amount"), _v((fd or {}).get("totalRevenue"))
    if not amt or not rev:
        return None
    a_usd = amt * FX.get(event.get("amount_cur") or "USD", 1.0)
    r_usd = rev * FX.get((fd or {}).get("currency") or "USD", 1.0)
    return a_usd / r_usd if r_usd else None


def stock_fundamentals_comp(fd, news, mx):
    c = Comp("fundamentals", "Catalyseurs fondamentaux", mx)
    src = "Yahoo Finance"
    if not fd:
        c.miss("fondamentaux non analysés (hors des candidats du jour)")
    else:
        su = _v(fd.get("last_surprise_pct"))
        if su is not None:
            c.add(ramp(su, 2, 15) * 0.15 * mx, f"Derniers résultats {su:+.1f} % au-dessus du consensus" if su > 0
                  else f"✗ Derniers résultats {su:+.1f} % vs consensus", src, "surprise")
        else:
            c.miss("surprise des derniers résultats")
        rg = _v(fd.get("rev_yoy_q")) if fd.get("rev_yoy_q") is not None else _v(fd.get("revenueGrowth"))
        if rg is None:
            c.miss("croissance du chiffre d'affaires")
        c.add(ramp(rg, 0.05, 0.30) * 0.12 * mx, f"Chiffre d'affaires {pct(rg, 0)} sur un an", src, "croissance_ca")
        acc = _v(fd.get("rev_accel"))
        if acc is not None:
            c.add(ramp(acc, 0.01, 0.10) * 0.10 * mx, f"Croissance du CA qui accélère ({pct(acc, 1)} {fd.get('accel_basis', '')})"
                  if acc > 0 else "", src, "acceleration_ca")
        mc = _v(fd.get("op_margin_chg"))
        if mc is not None:
            c.add(ramp(mc, 0.005, 0.05) * 0.10 * mx, f"Marge opérationnelle en amélioration : {mc * 100:+.1f} pt "
                  f"({fd.get('margin_basis', '')}, à {fd['op_margin'] * 100:.1f} %)" if mc > 0 else "", src, "marges")
        eg = _v(fd.get("earningsGrowth") or fd.get("earningsQuarterlyGrowth"))
        c.add(ramp(eg, 0.05, 0.40) * 0.08 * mx, f"Bénéfices {pct(eg, 0)} sur un an", src, "croissance_benefices")
        ne = fd.get("next_earnings")
        if ne:
            days = (datetime.fromisoformat(ne.replace("Z", "+00:00")) - datetime.now(timezone.utc)).days
            if 3 <= days <= 30 and ((rg or 0) > 0.05 or (su or 0) > 0):
                c.add(0.05 * mx, f"Résultats attendus dans {days} j, avec des fondamentaux en amélioration", src, "resultats_proches")
        nb, ns, nn = fd.get("insider_buys_6m"), fd.get("insider_sells_6m"), _v(fd.get("insider_net_shares_6m"))
        if nb and nn and nn > 0 and nb >= 2:
            c.add(0.08 * mx, f"Achats d'initiés : {nb} achats contre {ns or 0} ventes sur 6 mois (signal à interpréter avec prudence)",
                  src, "inities")
    cats = news.get("positive_catalysts", [])
    if cats:
        scored = []
        for e in cats:
            r = contract_ratio(e, fd)
            scored.append((max(min(1, e["impact"] / 2), ramp(r, 0.02, 0.5) if r else 0), r, e))
        val, r, best = max(scored, key=lambda x: (x[0], x[1] or 0))
        txt = f"Catalyseur : {', '.join(best['tags']) or 'actualité positive'} — « {best['title'][:100]} » ({best['source']})"
        if r:
            txt += (f". Montant annoncé ≈ {r:.1f}× le chiffre d'affaires annuel" if r >= 1
                    else f". Montant annoncé ≈ {r * 100:.0f} % du chiffre d'affaires annuel")
        c.add(val * 0.32 * mx, txt, best["link"], "catalyseur_news" if not r or r < 0.2 else "contrat_majeur")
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
               f"(top {max(1, 100 - (r20p or 0) * 100):.0f} %)", src, "force_relative")
        rs.add(ramp(r60p, 0.5, 0.95) * 0.25 * rs.max, f"Surperformance sur 60 j : {pct(_v(lv['rs60'][t]), 0)}", src, "force_relative_60")
        rs.add((sp or 0) * 0.20 * rs.max, f"Secteur {sectors.get(t)} parmi les {max(1, 100 - (sp or 0) * 100):.0f} % de secteurs les plus forts", src, "rotation")
        comps.append(rs.done())
        comps.append(analysts_comp(fd, W["analysts"]).done())
        comps.append(news_comp(nw, W["news"]).done())
        extra = {"negative_events": nw.get("negative_events", []), "positive_catalysts": nw.get("positive_catalysts", []),
                 "sentiment7": nw.get("sentiment7"),
                 "dilution_news": any("Émission / dilution" in e["tags"] for e in nw.get("negative_events", [])),
                 "eps_down": (_v((fd or {}).get("eps_rev30_0y")) or 0) < -0.02,
                 "upgrades": (fd or {}).get("upgrades_30d") or 0, "downgrades": (fd or {}).get("downgrades_30d") or 0,
                 "mcap": _v((fd or {}).get("marketCap")), "spread": _v((fd or {}).get("spread_pct")),
                 "shares_growth": _v((fd or {}).get("shares_growth")), "shares_basis": (fd or {}).get("shares_basis")}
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
def score_crypto(coins, C, V, btc, llama, deriv, snaps, trending, fng, news_summ, det=None):
    det = det or {}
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
        vc = crypto_volume_comp(W["volume_liquidity"] * 0.75, lv, cid, src)
        vc.max = W["volume_liquidity"]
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
            oc.miss("aucune donnée on-chain gratuite pour ce token")
        oc.miss("adresses actives, flux nets des exchanges et achats des baleines : non disponibles en gratuit")
        # Catalyseurs et développement
        ca = Comp("catalysts", "Catalyseurs et développement", W["catalysts"])
        cats = nw.get("positive_catalysts", [])
        if cats:
            b = cats[0]
            ca.add(min(1, b["impact"] / 2) * 0.40 * ca.max,
                   f"Catalyseur : {', '.join(b['tags']) or 'actualité positive'} — « {b['title'][:100]} » ({b['source']})",
                   b["link"], "catalyseur_news")
        if fe and fe.get("t30") and mcap:
            rev_y = fe["t30"] * 365 / 30
            ps = mcap / rev_y if rev_y else None
            if ps:
                ca.add(ramp(-math.log10(ps), -math.log10(60), -math.log10(3)) * 0.25 * ca.max,
                       f"Valorisation : P/S {ps:.1f}× ({rev_y / 1e6:.1f} M$ de revenus annualisés)", "DefiLlama + CoinGecko", "ps")
        if fe and (fe.get("chg30") or 0) > 0.1:
            ca.add(0.15 * ca.max, "Revenus en croissance : le protocole gagne plus", "DefiLlama", "croissance_revenus")
        dd = det.get(cid)
        if dd and dd.get("commits_4w") is not None:
            cm = dd["commits_4w"]
            ca.add(ramp(cm, 10, 120) * 0.20 * ca.max, f"Développement actif : {cm} commits sur 4 semaines (GitHub)",
                   "CoinGecko (GitHub)", "developpement")
        elif dd:
            ca.miss("pas de dépôt GitHub public suivi")
        else:
            ca.miss("activité de développement non vérifiée (hors candidats du jour)")
        ca.miss("calendrier des déblocages de tokens : non disponible en gratuit (dilution estimée via capi/FDV)")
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
                # L'intérêt ouvert seul ne dit rien du sens du prix : il ne compte que si le marché est sain
                healthy = (fr is None or fr <= CFG["risk"]["funding_hot"]) and (r7 or 0) > -0.05
                calm = 1.0 if (r7 or 0) < 0.10 else 0.5
                if healthy:
                    fl.add(ramp(oi7, 0.05, 0.40) * calm * 0.5 * fl.max,
                           f"Intérêt ouvert {pct(oi7, 0)} en 7 j avec un marché sain (prix {pct(r7, 0)}, financement non surchargé)",
                           src, "open_interest")
                elif oi7 > 0.05:
                    fl.add(0, f"✗ Intérêt ouvert {pct(oi7, 0)} mais marché malsain (prix {pct(r7, 0)} ou financement surchargé) : non compté",
                           src)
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
        se = Comp("sentiment", "Sentiment et marché global", W["sentiment"])
        r7s = _v(c.get("price_change_percentage_7d_in_currency"))
        euphoric = (r7s or 0) > 40
        wg = snapshot_change(snaps, "watch", cid, 7)
        if cid in trending:
            if (r7s or 0) > CFG["risk"]["crypto_trending_max_7d"] * 100:
                se.add(0, f"✗ Tendance sur CoinGecko, mais déjà {r7s:+.0f} % en 7 j : les gens regardent parce que ça a monté, non compté", src)
            elif euphoric:
                se.add(0, f"✗ Tendance sur CoinGecko mais déjà +{r7s:.0f} % en 7 j : emballement, non compté", src)
            else:
                se.add(0.3 * se.max, f"Parmi les recherches tendance sur CoinGecko (n° {trending.index(cid) + 1})", src, "tendance")
        s7 = nw.get("sentiment7")
        if s7 is not None:
            se.add(ramp(s7, 0.05, 0.6) * 0.3 * se.max, f"Sentiment des actualités {s7:+.2f} ({nw.get('count7', 0)} articles 7 j)",
                   "flux RSS", "sentiment")
        if wg is not None:
            if 0.01 <= wg <= 0.25:
                se.add(ramp(wg, 0.01, 0.08) * 0.2 * se.max, f"Intérêt en hausse sans emballement : {pct(wg, 1)} d'utilisateurs "
                       "le suivent sur CoinGecko en 7 j", src, "interet")
            elif wg > 0.25:
                se.add(0, f"✗ Intérêt en forte hausse ({pct(wg, 0)} en 7 j) : emballement possible, non compté", src)
        else:
            se.miss("évolution de l'intérêt des utilisateurs en cours de constitution (7 j nécessaires)")
        if fng_now is not None and 20 <= fng_now <= 60 and (_v(lv["rs20_pct"][cid]) or 0) > 0.6 \
                and (_v(lv["ret20"][cid]) or 0) < 0.15:
            se.add(0.2 * se.max, f"Résiste dans un marché prudent (Fear & Greed {fng_now})", "alternative.me", "regime")
        comps = [vc.done(), oc.done(), crypto_technical_comp(W["technical"], lv, cid, src).done(), ca.done(), fl.done(), se.done()]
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
