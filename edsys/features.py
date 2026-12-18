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


def technical_points(f, mx):
    squeeze = (1 - f["bb_pct"]).where(f["bb_pct"] < 0.5, 0).fillna(0) * 2       # bande étroite
    squeeze = clip01(squeeze)
    pressure = clip01(ramp(f["obv_slope"], 0.0, 0.35).fillna(0) * 0.6 + ramp(f["updown_vol"], 1.0, 1.8).fillna(0) * 0.4)
    brk = (f["breakout20"] * clip01(ramp(f["vol_ratio1"], 1.2, 2.5).fillna(0) * 0.7 + 0.3)
           + f["breakout55"] * 0.3) * (0.6 + 0.4 * f["was_tight"])
    brk = clip01(brk)
    trend = (f["above50"].fillna(0) * 0.4 + f["sma50_200"].fillna(0) * 0.4
             + (f["sma50_slope"] > 0).astype(float) * 0.2)
    return (squeeze * 0.25 + pressure * 0.20 + brk * 0.30 + trend * 0.25) * mx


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
