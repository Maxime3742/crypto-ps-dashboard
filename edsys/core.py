"""Outils communs : configuration, HTTP avec cache et limites, fraîcheur des sources."""
import hashlib
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import requests
import yaml

ROOT = Path(__file__).resolve().parent.parent
STORE = Path(os.environ.get("EDSYS_STORE", ROOT / ".store"))   # données lourdes (cache Actions)
DATA = Path(os.environ.get("EDSYS_DATA", ROOT / "data"))                  # données légères versionnées
SITE = Path(os.environ.get("EDSYS_SITE", ROOT / "_site"))
for p in (STORE, DATA):
    p.mkdir(parents=True, exist_ok=True)

CFG = yaml.safe_load(open(ROOT / "config.yaml", encoding="utf-8"))


def now_utc():
    return datetime.now(timezone.utc)


def iso(dt=None):
    return (dt or now_utc()).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(*a):
    print(f"[{now_utc():%H:%M:%S}]", *a, flush=True)


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _clean(o):
    if isinstance(o, float):
        return None if o != o or o in (float("inf"), float("-inf")) else o
    if isinstance(o, dict):
        return {str(k): _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    try:
        import numpy as np
        if isinstance(o, np.floating):
            return _clean(float(o))
    except ImportError:
        pass
    return o


def write_json(path, obj):
    obj = _clean(obj)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, default=_default, separators=(",", ":"), allow_nan=False)
    tmp.replace(path)


def _default(o):
    try:
        import numpy as np
        if isinstance(o, (np.integer,)):
            return int(o)
        if isinstance(o, (np.floating,)):
            return None if np.isnan(o) else float(o)
        if isinstance(o, (np.bool_,)):
            return bool(o)
    except ImportError:
        pass
    if isinstance(o, datetime):
        return iso(o)
    if isinstance(o, set):
        return sorted(o)
    return str(o)


# --------------------------------------------------------------------------
# Fraîcheur et état des sources (affichés dans le tableau de bord)
# --------------------------------------------------------------------------
SOURCES_FILE = STORE / "sources.json"
SOURCES = read_json(SOURCES_FILE, {}) or {}


def mark(name, ok, detail="", count=None, url=""):
    prev = SOURCES.get(name, {})
    SOURCES[name] = {
        "ok": bool(ok),
        "detail": str(detail)[:300],
        "count": count,
        "url": url or prev.get("url", ""),
        "checked_at": iso(),
        "fetched_at": iso() if ok else prev.get("fetched_at"),
    }
    write_json(SOURCES_FILE, SOURCES)


# --------------------------------------------------------------------------
# HTTP : cache disque, intervalle minimal par hôte, reprise sur 429/5xx
# --------------------------------------------------------------------------
class Http:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = ("Mozilla/5.0 (X11; Linux x86_64) "
                                        "edsys-research/1.0 (+https://github.com)")
        self.last = {}
        self.intervals = {"api.coingecko.com": 6.5 if not os.environ.get("COINGECKO_DEMO_KEY") else 2.2,
                          "feeds.finance.yahoo.com": 0.6, "news.google.com": 1.5,
                          "en.wikipedia.org": 0.5}

    def get(self, url, params=None, headers=None, ttl=0, kind="json", tries=5, timeout=40):
        key = hashlib.sha1((url + json.dumps(params or {}, sort_keys=True)).encode()).hexdigest()
        cpath = STORE / "http" / (key + (".json" if kind == "json" else ".txt"))
        if ttl and cpath.exists() and time.time() - cpath.stat().st_mtime < ttl:
            txt = cpath.read_text(encoding="utf-8")
            return json.loads(txt) if kind == "json" else txt
        host = urlparse(url).netloc
        h = dict(headers or {})
        if host == "api.coingecko.com" and os.environ.get("COINGECKO_DEMO_KEY"):
            h["x-cg-demo-api-key"] = os.environ["COINGECKO_DEMO_KEY"]
        err = None
        for attempt in range(tries):
            gap = self.intervals.get(host, 0.2) - (time.time() - self.last.get(host, 0))
            if gap > 0:
                time.sleep(gap)
            self.last[host] = time.time()
            try:
                r = self.s.get(url, params=params, headers=h, timeout=timeout)
            except requests.RequestException as e:
                err = e
                time.sleep(3 * (attempt + 1))
                continue
            if r.status_code == 429 or r.status_code >= 500:
                wait = float(r.headers.get("Retry-After") or 0) or 15 * (attempt + 1)
                log(f"  {host} {r.status_code}, pause {wait:.0f} s")
                time.sleep(min(wait, 90))
                err = requests.HTTPError(f"{r.status_code} {url}")
                continue
            r.raise_for_status()
            cpath.parent.mkdir(parents=True, exist_ok=True)
            cpath.write_text(r.text, encoding="utf-8")
            return r.json() if kind == "json" else r.text
        raise err or RuntimeError(url)


HTTP = Http()
