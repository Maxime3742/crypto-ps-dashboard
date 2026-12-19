"""Veille d'actualités : flux RSS gratuits, classement par mots-clés (importance, crédibilité, impact).
Pas d'IA payante : chaque classement cite les mots qui l'ont déclenché."""
import hashlib
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree as ET

from .core import HTTP, STORE, iso, log, mark, read_json, write_json

NEWS_FILE = STORE / "news" / "events.json"
CRYPTO_FEEDS = {
    "CoinDesk": "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "Cointelegraph": "https://cointelegraph.com/rss",
    "Decrypt": "https://decrypt.co/feed",
    "The Block": "https://www.theblock.co/rss.xml",
    "Bitcoin Magazine": "https://bitcoinmagazine.com/.rss/full/",
}
YAHOO = "https://feeds.finance.yahoo.com/rss/2.0/headline"
GNEWS = "https://news.google.com/rss/search"

# (expression, poids de sentiment, importance 1-3, étiquette)
RULES = [
    (r"\b(acquir|acquisition|to buy|takeover|merger)\w*", 0.6, 3, "Rachat / fusion"),
    (r"\b(wins?|awarded|secures?|lands?)\b.{0,40}\b(contract|deal|order)s?", 0.8, 3, "Contrat"),
    (r"\b(contract|order) (worth|valued)", 0.7, 3, "Contrat"),
    (r"\bpartner(ship|s|ing)?\b|\bcollaborat\w+|\bteams up\b|\balliance\b", 0.5, 2, "Partenariat"),
    (r"\b(raises?|lifts?|boosts?|ups) (its )?(full[- ]year |annual )?(guidance|outlook|forecast)", 0.9, 3, "Prévisions relevées"),
    (r"\b(cuts?|lowers?|slashes?) (its )?(guidance|outlook|forecast)", -0.9, 3, "Prévisions abaissées"),
    (r"\bbeats?\b.{0,30}\b(estimates|expectations|forecasts)\b|\btops? (estimates|expectations)", 0.7, 3, "Résultats au-dessus"),
    (r"\bmiss(es|ed)?\b.{0,30}\b(estimates|expectations)\b", -0.7, 3, "Résultats en dessous"),
    (r"\b(record|strong|surging) (revenue|sales|profit|earnings|quarter)", 0.6, 2, "Résultats solides"),
    (r"\bfda\b.{0,30}\b(approv|clear)\w*|\bapproval\b", 0.8, 3, "Approbation"),
    (r"\b(launch|unveil|introduc|debut|roll(s|ed)? out)\w*", 0.4, 2, "Lancement produit"),
    (r"\bbreakthrough\b|\bfirst[- ]ever\b", 0.5, 2, "Percée technologique"),
    (r"\b(upgrade[sd]?)\b.{0,25}\b(to )?(buy|outperform|overweight)", 0.6, 2, "Relèvement analyste"),
    (r"\bdowngrade[sd]?\b", -0.6, 2, "Abaissement analyste"),
    (r"\b(buyback|repurchase)\w*", 0.5, 2, "Rachat d'actions / tokens"),
    (r"\bdividend (hike|increase|raise)", 0.4, 1, "Dividende relevé"),
    (r"\b(etf)\b.{0,30}\b(approv|launch|filing|files)\w*", 0.6, 3, "ETF"),
    (r"\b(mainnet|testnet|upgrade|hard fork|airdrop)\b", 0.4, 2, "Évolution du protocole"),
    (r"\b(lists?|listing|listed)\b.{0,25}\b(binance|coinbase|kraken|upbit|robinhood|okx|bybit)", 0.7, 3, "Listing"),
    (r"\b(delist)\w*", -0.8, 3, "Retrait de cotation"),
    (r"\b(hack|exploit|drain|breach|stolen|attack)\w*", -0.9, 3, "Piratage / faille"),
    (r"\b(lawsuit|sued|sues|probe|investigation|subpoena|charged|fraud|indict)\w*", -0.7, 3, "Juridique / enquête"),
    (r"\b(sec|doj|cftc)\b.{0,20}\b(sues|charges|probe|action)", -0.8, 3, "Régulateur"),
    (r"\b(offering|dilut|share sale|convertible notes?|raises? \$)\w*", -0.5, 2, "Émission / dilution"),
    (r"\b(token unlock|unlocks?)\b", -0.4, 2, "Déblocage de tokens"),
    (r"\b(bankrupt|insolven|chapter 11|default)\w*", -1.0, 3, "Faillite"),
    (r"\b(recall|halt|suspend)\w*", -0.5, 2, "Rappel / suspension"),
    (r"\b(layoffs?|job cuts)\b", -0.2, 1, "Licenciements"),
    (r"\b(insider|director|ceo|cfo)\b.{0,30}\b(buys?|bought|purchases?|purchased)\b", 0.4, 2, "Achat d'initié"),
    (r"\b(raises?|lifts?|boosts?) (its )?(revenue|sales) (guidance|forecast|outlook)", 0.9, 3, "Prévisions de CA relevées"),
    (r"\b(regulat|approv|license|licence)\w*", 0.2, 1, "Réglementation"),
    (r"\b(plunge|plummet|tumble|crash|slump|sink)\w*", -0.4, 1, "Chute"),
    (r"\b(soar|surge|jump|rall(y|ies)|skyrocket)\w*", 0.3, 1, "Envolée (déjà en cours)"),
]
RULES = [(re.compile(p, re.I), w, imp, tag) for p, w, imp, tag in RULES]

CRED = {"reuters": 0.95, "bloomberg": 0.95, "wall street journal": 0.95, "wsj": 0.95, "financial times": 0.95,
        "associated press": 0.9, "cnbc": 0.85, "barron": 0.85, "marketwatch": 0.8, "business wire": 0.85,
        "globenewswire": 0.8, "pr newswire": 0.8, "les echos": 0.85, "handelsblatt": 0.85, "investing.com": 0.6,
        "coindesk": 0.8, "the block": 0.8, "decrypt": 0.7, "cointelegraph": 0.65, "bitcoin magazine": 0.6,
        "yahoo": 0.7, "seeking alpha": 0.55, "motley fool": 0.5, "benzinga": 0.6, "zacks": 0.55,
        "insidermonkey": 0.35, "u.today": 0.35, "coingape": 0.35, "newsbtc": 0.35, "crypto.news": 0.4}


def credibility(source):
    s = (source or "").lower()
    for k, v in CRED.items():
        if k in s:
            return v
    return 0.45


AMOUNT = re.compile(r"(\$|US\$|€|£|EUR ?|USD ?)\s?(\d+(?:[.,]\d+)?)\s?(billion|bn|million|mln|mn|m|b)\b", re.I)


def amount(title):
    """Montant annoncé dans le titre (ex. « $500 million »), en unités de la devise citée."""
    m = AMOUNT.search(title)
    if not m:
        return None, None
    v = float(m.group(2).replace(",", "."))
    unit = m.group(3).lower()
    v *= 1e9 if unit in ("billion", "bn", "b") else 1e6
    cur = {"$": "USD", "us$": "USD", "usd": "USD", "€": "EUR", "eur": "EUR", "£": "GBP"}.get(m.group(1).strip().lower(), "USD")
    return v, cur


def classify(title):
    hits, sent, imp = [], 0.0, 0
    for rx, w, i, tag in RULES:
        if rx.search(title):
            hits.append(tag)
            sent += w
            imp = max(imp, i)
    sent = max(-1.0, min(1.0, sent))
    return sent, imp or 1, sorted(set(hits))


def _parse_rss(xml, default_source):
    items = []
    try:
        root = ET.fromstring(xml.encode("utf-8") if isinstance(xml, str) else xml)
    except ET.ParseError:
        return items
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        src_el = it.find("source")
        source = (src_el.text if src_el is not None and src_el.text else default_source).strip()
        pub = it.findtext("pubDate")
        try:
            dt = parsedate_to_datetime(pub).astimezone(timezone.utc) if pub else None
        except (TypeError, ValueError):
            dt = None
        if title and link and dt:
            items.append({"title": title, "link": link, "source": source, "published": dt})
    return items


def _event(item, asset_type, asset_id, symbol, mcap=None):
    sent, imp, tags = classify(item["title"])
    cred = credibility(item["source"])
    size = 1.0 if not mcap else (1.3 if mcap < 2e9 else 1.0 if mcap < 5e10 else 0.7)
    return {"id": hashlib.sha1((item["link"] + str(asset_id)).encode()).hexdigest()[:16],
            "asset_type": asset_type, "asset_id": asset_id, "symbol": symbol,
            "title": item["title"], "link": item["link"], "source": item["source"],
            "published": iso(item["published"]), "sentiment": round(sent, 2), "importance": imp,
            "credibility": cred, "impact": round(abs(sent) * imp * cred * size, 2), "tags": tags,
            "amount": amount(item["title"])[0], "amount_cur": amount(item["title"])[1]}


def stock_news(stocks):
    """stocks : liste de dicts {ticker, name, region, mcap}"""
    events, ok, fail = [], 0, 0
    for s in stocks:
        items = []
        try:
            xml = HTTP.get(YAHOO, {"s": s["ticker"], "region": "US", "lang": "en-US"}, kind="text", ttl=3 * 3600, tries=2)
            items = _parse_rss(xml, "Yahoo Finance")
        except Exception:
            pass
        if not items:
            try:
                q = f'"{s["name"]}" stock' if s.get("region") == "EU" else f'{s["ticker"]} stock'
                xml = HTTP.get(GNEWS, {"q": q + " when:14d", "hl": "en-US", "gl": "US", "ceid": "US:en"},
                               kind="text", ttl=3 * 3600)
                items = _parse_rss(xml, "Google News")
            except Exception:
                fail += 1
                continue
        ok += 1
        for it in items[:15]:
            events.append(_event(it, "stock", s["ticker"], s["ticker"], s.get("mcap")))
    mark("Actualités actions (Yahoo / Google News RSS)", ok > 0, f"{ok} actions couvertes, {fail} échecs",
         len(events), "https://finance.yahoo.com")
    return events


STOP_SYMBOLS = {"ONE", "TON", "NEAR", "GAS", "OM", "S", "SUN", "MOVE", "ME", "IO", "AI", "IT", "BIG", "USD", "ETH2",
                "PEOPLE", "RARE", "HIGH", "SAFE", "GAME", "TRUMP", "JUP"}


def crypto_news(coins):
    raw, ok = [], 0
    for name, url in CRYPTO_FEEDS.items():
        try:
            raw += _parse_rss(HTTP.get(url, kind="text", ttl=1800, tries=1), name)
            ok += 1
        except Exception as e:
            log(f"  flux {name}: {e}")
    pats = []
    for c in coins[:250]:
        nm = re.escape(c["name"])
        sym = (c.get("symbol") or "").upper()
        p = rf"\b{nm}\b"
        if len(sym) >= 3 and sym not in STOP_SYMBOLS:
            p += rf"|\${re.escape(sym)}\b|\b{re.escape(sym)}\b"
        pats.append((re.compile(p, re.I if len(c["name"]) > 4 else 0), c))
    events = []
    for it in raw:
        for rx, c in pats:
            if rx.search(it["title"]):
                events.append(_event(it, "crypto", c["id"], (c.get("symbol") or "").upper(), c.get("market_cap")))
    mark("Actualités crypto (CoinDesk, Cointelegraph, Decrypt, The Block…)", ok > 0,
         f"{ok}/{len(CRYPTO_FEEDS)} flux, {len(raw)} articles", len(events))
    return events


def merge_store(new_events, keep_days=21):
    old = read_json(NEWS_FILE, []) or []
    cutoff = iso(datetime.now(timezone.utc) - timedelta(days=keep_days))
    by = {e["id"]: e for e in old if e["published"] >= cutoff}
    for e in new_events:
        by[e["id"]] = e
    events = sorted(by.values(), key=lambda e: e["published"], reverse=True)
    write_json(NEWS_FILE, events)
    return events


def summarize(events, asset_id, days=7, now=None):
    now = now or datetime.now(timezone.utc)
    cut = iso(now - timedelta(days=days))
    cut14 = iso(now - timedelta(days=14))
    ev = [e for e in events if e["asset_id"] == asset_id]
    recent = [e for e in ev if e["published"] >= cut]
    recent14 = [e for e in ev if e["published"] >= cut14]
    w = sum(e["credibility"] for e in recent) or 0
    sent = sum(e["sentiment"] * e["credibility"] for e in recent) / w if w else None
    pos_cat = [e for e in recent14 if e["sentiment"] >= 0.4 and e["importance"] >= 2
               and not any(t.startswith("Envolée") for t in e["tags"])]
    neg_cat = [e for e in recent14 if e["sentiment"] <= -0.5 and e["importance"] >= 2]
    return {"count7": len(recent), "count14": len(recent14), "sentiment7": sent,
            "positive_catalysts": sorted(pos_cat, key=lambda e: -e["impact"])[:5],
            "negative_events": sorted(neg_cat, key=lambda e: -e["impact"])[:5],
            "latest": sorted(ev, key=lambda e: e["published"], reverse=True)[:8]}
