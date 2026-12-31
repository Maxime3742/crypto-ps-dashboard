"""Indicateurs calculés sur des panneaux (dates × actifs), uniquement avec les données passées.
Les mêmes fonctions servent au score en direct (dernière ligne) et au backtest (toutes les lignes) :
le score est donc historiquement testable sans biais d'anticipation."""
import numpy as np
import pandas as pd


def clip01(x):
    return x.clip(lower=0, upper=1)


def ramp(x, lo, hi):
    """0 sous lo, 1 au-dessus de hi, linéaire entre les deux."""
    return clip01((x - lo) / (hi - lo))


def compute(C, V, bench=None):
    """C, V : prix de clôture et volumes. bench : série de référence (indice ou BTC) ou dict par colonne."""
    C = C.astype(float)
    V = V.astype(float).where(V > 0)
    r1 = C.pct_change(fill_method=None)
    f = {}
    f["ret1"] = r1
    f["ret5"] = C / C.shift(5) - 1
    f["ret20"] = C / C.shift(20) - 1
    f["ret60"] = C / C.shift(60) - 1
    medv20 = V.shift(1).rolling(20, min_periods=10).median()
    f["vol_ratio1"] = V / medv20
    f["vol_ratio5"] = V.rolling(5, min_periods=3).mean() / V.shift(5).rolling(50, min_periods=20).mean()
    up = V.where(r1 > 0, 0).rolling(20, min_periods=10).sum()
    dn = V.where(r1 < 0, 0).rolling(20, min_periods=10).sum()
    f["updown_vol"] = up / dn.replace(0, np.nan)
    obv = (np.sign(r1).fillna(0) * V.fillna(0)).cumsum()
    f["obv_slope"] = (obv - obv.shift(20)) / V.rolling(20, min_periods=10).sum()
    sma20 = C.rolling(20, min_periods=15).mean()
    sd20 = C.rolling(20, min_periods=15).std()
    bw = 4 * sd20 / sma20
    f["bb_width"] = bw
    f["bb_pct"] = bw.rolling(120, min_periods=60).rank(pct=True)
    f["range20"] = (C.rolling(20, min_periods=15).max() - C.rolling(20, min_periods=15).min()) / C
    f["breakout20"] = (C > C.shift(1).rolling(20, min_periods=15).max()).astype(float)
    f["breakout55"] = (C > C.shift(1).rolling(55, min_periods=40).max()).astype(float)
    # Consolidation récente : la bande était étroite dans les 10 jours précédant le jour J
    f["was_tight"] = (f["bb_pct"].shift(1).rolling(10, min_periods=5).min() < 0.3).astype(float)
    sma50 = C.rolling(50, min_periods=40).mean()
    sma200 = C.rolling(200, min_periods=120).mean()
    f["above50"] = (C > sma50).astype(float)
    f["sma50_200"] = (sma50 > sma200).astype(float).where(sma200.notna())
    f["sma50_slope"] = sma50 / sma50.shift(10) - 1
    f["above200"] = (C > sma200).astype(float).where(sma200.notna())
    gain = r1.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-r1.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    f["rsi"] = 100 - 100 / (1 + gain / loss.replace(0, np.nan))
    f["vola20"] = r1.rolling(20, min_periods=15).std()
    f["dist_high252"] = C / C.rolling(252, min_periods=60).max() - 1
    f["dollar_vol"] = (C * V).rolling(20, min_periods=10).median()
    # Moyenne 20 j : le prix repasse au-dessus (dans les 5 derniers jours)
    sma20 = C.rolling(20, min_periods=15).mean()
    f["above20"] = (C > sma20).astype(float)
    fresh20 = ((C > sma20) & (C.shift(1) <= sma20.shift(1))).astype(float)
    f["cross20"] = fresh20.rolling(5, min_periods=1).max() * f["above20"]
    # MACD (12, 26, 9) : croisement haussier dans les 5 derniers jours
    macd = C.ewm(span=12, adjust=False).mean() - C.ewm(span=26, adjust=False).mean()
    sig = macd.ewm(span=9, adjust=False).mean()
    xup = ((macd > sig) & (macd.shift(1) <= sig.shift(1))).astype(float)
    f["macd_cross"] = xup.rolling(5, min_periods=1).max() * (macd > sig).astype(float)
    f["macd_hist"] = (macd - sig) / C
    # RSI dans la zone 50–70 (élan sans surchauffe)
    rsi = f["rsi"]
    f["rsi_zone"] = (((rsi >= 50) & (rsi <= 70)).astype(float)
                     + (((rsi >= 45) & (rsi < 50)) | ((rsi > 70) & (rsi <= 75))).astype(float) * 0.5).where(rsi.notna())
    # Volatilité : compression puis expansion
    f["bb_expand"] = ((bw / bw.shift(5) > 1.15) & (f["was_tight"] > 0)).astype(float)
    # Configuration préférée : plusieurs semaines dans un couloir étroit, puis départ avec
    # un volume 2× à 5× la normale, sans avoir encore explosé.
    hi40 = C.shift(1).rolling(40, min_periods=30).max()
    lo40 = C.shift(1).rolling(40, min_periods=30).min()
    f["range40"] = hi40 / lo40 - 1
    f["early_breakout"] = (((f["range40"] <= 0.25) & (C >= hi40 * 0.98) & (f["ret5"] > 0)
                            & (f["ret20"] < 0.25)).astype(float)
                           * ramp(f["vol_ratio5"].combine(f["vol_ratio1"], np.fmax), 1.8, 3.0))
    # --- Signaux "avant la hausse" (utilisés par la notation crypto) ---
    # Position du prix dans son couloir de 40 j (0 = bas, 1 = haut)
    f["pos40"] = ((C - lo40) / (hi40 - lo40).replace(0, np.nan)).clip(lower=0, upper=1.2)
    # Fraîcheur : 1 tant que le prix n'a pas encore bougé, 0 une fois la hausse faite
    f["fresh"] = (1 - np.fmax(ramp(f["ret5"], 0.08, 0.25), ramp(f["ret20"], 0.15, 0.45))).where(f["ret20"].notna())
    # Prix "plat" sur 20 j : -15 % à +10 %
    flat20 = (1 - ramp(f["ret20"], 0.06, 0.18)) * (1 - ramp(-f["ret20"], 0.15, 0.30))
    # Accumulation discrète : on achète (OBV, volume des jours de hausse) sans que le prix ait monté
    acc = clip01(ramp(f["obv_slope"], 0.05, 0.35) * 0.6 + ramp(f["updown_vol"], 1.1, 1.8) * 0.4)
    f["quiet_accum"] = acc * flat20
    # Volume qui monte alors que le prix reste calme sur 5 j
    f["vol_build"] = ramp(f["vol_ratio5"], 1.2, 2.5) * (1 - ramp(f["ret5"].abs(), 0.05, 0.15))
    # Ressort comprimé : couloir étroit, prix dans le haut du couloir, pas encore sorti
    f["coil"] = (ramp(-f["range40"], -0.45, -0.20) * ramp(f["pos40"], 0.55, 0.85)
                 * (C < hi40 * 1.03).astype(float) * flat20)
    # RSI neutre (40–60) : ni survente, ni élan déjà lancé
    f["rsi_neutral"] = (((rsi >= 42) & (rsi <= 60)).astype(float)
                        + (((rsi >= 36) & (rsi < 42)) | ((rsi > 60) & (rsi <= 66))).astype(float) * 0.5).where(rsi.notna())
    # Pas de tendance de fond baissière (moyenne 50 j qui ne plonge pas)
    f["base_ok"] = (f["sma50_slope"] > -0.03).astype(float).where(f["sma50_slope"].notna())
    if bench is not None:
        if isinstance(bench, dict):
            b20 = pd.DataFrame({c: bench[c] / bench[c].shift(20) - 1 for c in C.columns}).reindex(C.index)
            b60 = pd.DataFrame({c: bench[c] / bench[c].shift(60) - 1 for c in C.columns}).reindex(C.index)
        else:
            b = bench.reindex(C.index).ffill()
            b20 = pd.DataFrame({c: b / b.shift(20) - 1 for c in C.columns})
            b60 = pd.DataFrame({c: b / b.shift(60) - 1 for c in C.columns})
        f["rs20"] = f["ret20"] - b20
        f["rs60"] = f["ret60"] - b60
    else:
        f["rs20"] = f["ret20"] - f["ret20"].median(axis=1).values[:, None]
        f["rs60"] = f["ret60"] - f["ret60"].median(axis=1).values[:, None]
    f["rs20_pct"] = f["rs20"].rank(axis=1, pct=True)
    f["rs60_pct"] = f["rs60"].rank(axis=1, pct=True)
    return f


# --------------------------------------------------------------------------
# Composantes calculables à partir des prix et volumes (vectorisées)
# Chaque fonction renvoie (points, détails) ; points sur [0, max].
# --------------------------------------------------------------------------
def volume_points(f, mx):
    a = ramp(f["vol_ratio5"], 1.15, 2.5) * 0.45
    spike = ramp(f["vol_ratio1"], 1.5, 4.0) * np.where(f["ret1"] > 0, 1.0, 0.4)
    b = pd.DataFrame(spike, index=f["ret1"].index, columns=f["ret1"].columns) * 0.30
    c = ramp(f["updown_vol"], 1.1, 2.0) * 0.25
    return ((a.fillna(0) + b.fillna(0) + c.fillna(0)) * mx)


TECH_W = {"squeeze": 0.10, "pressure": 0.10, "breakout": 0.15, "trend": 0.15, "rsi": 0.10, "macd": 0.10,
          "expansion": 0.05, "early": 0.25}


def technical_points(f, mx):
    squeeze = clip01((1 - f["bb_pct"]).where(f["bb_pct"] < 0.5, 0).fillna(0) * 2)       # bande étroite
    pressure = clip01(ramp(f["obv_slope"], 0.0, 0.35).fillna(0) * 0.6 + ramp(f["updown_vol"], 1.0, 1.8).fillna(0) * 0.4)
    brk = (f["breakout20"] * clip01(ramp(f["vol_ratio1"], 1.2, 2.5).fillna(0) * 0.7 + 0.3)
           + f["breakout55"] * 0.3) * (0.6 + 0.4 * f["was_tight"])
    brk = clip01(brk)
    trend = clip01(f["cross20"].fillna(0) * 0.3 + f["above20"].fillna(0) * 0.15 + f["above50"].fillna(0) * 0.25
                   + f["sma50_200"].fillna(0) * 0.15 + (f["sma50_slope"] > 0).astype(float) * 0.15)
    W = TECH_W
    return (squeeze * W["squeeze"] + pressure * W["pressure"] + brk * W["breakout"] + trend * W["trend"]
            + f["rsi_zone"].fillna(0) * W["rsi"] + f["macd_cross"].fillna(0) * W["macd"]
            + f["bb_expand"].fillna(0) * W["expansion"] + f["early_breakout"].fillna(0) * W["early"]) * mx


# Notation crypto orientée "avant la hausse" : on récompense l'accumulation, la compression et
# le volume qui monte sans le prix ; les signaux de tendance déjà lancée pèsent peu.
CRYPTO_TECH_W = {"accum": 0.25, "coil": 0.20, "squeeze": 0.15, "early": 0.20, "rsi": 0.10, "base": 0.05, "macd": 0.05}
CRYPTO_VOL_W = {"build": 0.50, "pressure": 0.30, "spike": 0.20}


def crypto_volume_points(f, mx):
    W = CRYPTO_VOL_W
    fresh = f["fresh"].fillna(0)
    spike = ramp(f["vol_ratio1"], 1.5, 4.0).fillna(0) * fresh
    press = ramp(f["updown_vol"], 1.1, 2.0).fillna(0) * fresh
    return (f["vol_build"].fillna(0) * W["build"] + press * W["pressure"] + spike * W["spike"]) * mx


def crypto_technical_points(f, mx):
    W = CRYPTO_TECH_W
    squeeze = clip01((1 - f["bb_pct"]).where(f["bb_pct"] < 0.5, 0).fillna(0) * 2)
    fresh = f["fresh"].fillna(0)
    return (f["quiet_accum"].fillna(0) * W["accum"] + f["coil"].fillna(0) * W["coil"] + squeeze * W["squeeze"]
            + f["early_breakout"].fillna(0) * fresh * W["early"] + f["rsi_neutral"].fillna(0) * W["rsi"]
            + f["base_ok"].fillna(0) * W["base"] + f["macd_cross"].fillna(0) * fresh * W["macd"]) * mx


def crypto_extension_penalty(f, R):
    """Pénalité progressive : commence dès +10 % sur 5 j ou +20 % sur 20 j, maximale vers +30 % / +60 %."""
    return np.fmax(ramp(f["ret5"], R["crypto_ext_ret5_lo"], R["crypto_ext_ret5_hi"]),
                   ramp(f["ret20"], R["crypto_ext_ret20_lo"], R["crypto_ext_ret20_hi"])).fillna(0) * R["crypto_ext_penalty"]


def rs_points(f, mx, sector_pct=None):
    a = ramp(f["rs20_pct"], 0.5, 0.95).fillna(0) * 0.55
    b = ramp(f["rs60_pct"], 0.5, 0.95).fillna(0) * 0.25
    c = (sector_pct.fillna(0) if sector_pct is not None else ramp(f["rs20_pct"], 0.5, 1).fillna(0)) * 0.20
    return (a + b + c) * mx


def sector_momentum(f, sectors):
    """Percentile du rendement relatif médian du secteur, attribué à chaque action."""
    rs = f["rs20"]
    groups = {}
    for t in rs.columns:
        groups.setdefault(sectors.get(t) or "Autre", []).append(t)
    med = pd.DataFrame({s: rs[ts].median(axis=1) for s, ts in groups.items()})
    pct = med.rank(axis=1, pct=True)
    return pd.DataFrame({t: pct[sectors.get(t) or "Autre"] for t in rs.columns})


def last(f):
    """Valeurs de la dernière ligne de chaque indicateur : dict indicateur -> Series(actif)."""
    return {k: v.iloc[-1] for k, v in f.items()}
