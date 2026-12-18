#!/usr/bin/env python3
"""
Tableau de bord P/S crypto
==========================
Récupère les revenus des protocoles (DefiLlama) et leur capitalisation
(CoinGecko), calcule le ratio P/S (capitalisation / revenus annuels) et
génère une page HTML triable : ps_dashboard.html.

Aucune installation nécessaire : Python 3.8+ suffit (bibliothèque standard).

Utilisation :
    python3 crypto_ps_dashboard.py
    python3 crypto_ps_dashboard.py --min-revenue 500000 --max-ps 20
    python3 crypto_ps_dashboard.py --cg-key TA_CLE_DEMO_COINGECKO   (facultatif)

Options :
    --min-revenue  Revenus annuels minimum en $ (défaut : 100 000)
    --min-mcap     Capitalisation minimum en $ (défaut : 1 000 000)
    --max-ps       Masquer les tokens au-dessus de ce P/S (défaut : aucun)
    --cg-key       Clé « Demo » CoinGecko gratuite, utile si tu es limité
    --out          Nom du fichier HTML (défaut : ps_dashboard.html)
    --no-open      Ne pas ouvrir la page automatiquement

Sources :
    https://api.llama.fi            (revenus des protocoles, gratuit)
    https://api.coingecko.com       (prix et capitalisations, gratuit)

Ceci est un outil de tri, pas un conseil d'investissement.
"""

import argparse
import csv
import html
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime

UA = {"User-Agent": "ps-dashboard/1.0", "Accept": "application/json"}

LLAMA_REVENUE = ("https://api.llama.fi/overview/fees?excludeTotalDataChart=true"
                 "&excludeTotalDataChartBreakdown=true&dataType=dailyRevenue")
LLAMA_PROTOCOLS = "https://api.llama.fi/lite/protocols2"
LLAMA_PROTOCOLS_FALLBACK = "https://api.llama.fi/protocols"
CG_MARKETS = "https://api.coingecko.com/api/v3/coins/markets"


# --------------------------------------------------------------------------
# Réseau
# --------------------------------------------------------------------------
def get_json(url, headers=None, tries=4):
    h = dict(UA)
    if headers:
        h.update(headers)
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers=h)
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < tries - 1:
                wait = 20 * (attempt + 1)
                print(f"  Limite atteinte, pause de {wait} s…")
                time.sleep(wait)
                continue
            raise
        except urllib.error.URLError:
            if attempt < tries - 1:
                time.sleep(3)
                continue
            raise


def gid_of(p):
    return p.get("gecko_id") or p.get("geckoId") or p.get("geckoID")


# --------------------------------------------------------------------------
# Données
# --------------------------------------------------------------------------
def load_revenues():
    """Revenus des protocoles sur 30 j, annualisés."""
    print("1/3  Revenus des protocoles (DefiLlama)…")
    data = get_json(LLAMA_REVENUE)
    out = []
    for p in data.get("protocols", []):
        r30 = p.get("total30d")
        if not r30 or r30 <= 0:
            continue
        out.append({
            "id": str(p.get("defillamaId") or p.get("id") or ""),
            "name": p.get("displayName") or p.get("name") or "?",
            "slug": (p.get("slug") or "").lower(),
            "category": p.get("category") or "",
            "chains": p.get("chains") or [],
            "parent": p.get("parentProtocol") or "",
            "gecko_id": gid_of(p),
            "rev30": float(r30),
            "rev_year": float(r30) * 365 / 30,
            "rev_change_30d": p.get("change_30dover30d"),
        })
    print(f"     {len(out)} protocoles avec des revenus")
    return out


def load_gecko_map():
    """Relie les protocoles DefiLlama à leur identifiant CoinGecko."""
    print("2/3  Correspondance protocole → token…")
    by_id, by_name, by_slug = {}, {}, {}

    def add(p):
        g = gid_of(p)
        if not g:
            return
        for key in (p.get("defillamaId"), p.get("id")):
            if key:
                by_id[str(key)] = g
        if p.get("name"):
            by_name[p["name"].lower()] = g
        if p.get("slug"):
            by_slug[p["slug"].lower()] = g

    try:
        data = get_json(LLAMA_PROTOCOLS)
        for p in data.get("protocols", []):
            add(p)
        for p in data.get("parentProtocols", []):
            add(p)
    except Exception as e:  # repli sur l'ancienne route
        print(f"     (route lite indisponible : {e}, repli)")
    if len(by_id) < 50:
        for p in get_json(LLAMA_PROTOCOLS_FALLBACK):
            add(p)
    return by_id, by_name, by_slug


def group_by_token(revs, maps):
    by_id, by_name, by_slug = maps
    tokens = {}
    for r in revs:
        g = (r["gecko_id"] or by_id.get(r["id"]) or by_slug.get(r["slug"])
             or by_name.get(r["name"].lower()) or by_id.get(r["parent"]))
        if not g:
            continue
        t = tokens.setdefault(g, {"gecko_id": g, "rev_year": 0.0,
                                  "protocols": [], "category": r["category"],
                                  "chains": set()})
        t["rev_year"] += r["rev_year"]
        t["protocols"].append(r["name"])
        t["chains"].update(r["chains"])
    print(f"     {len(tokens)} tokens reliés à un protocole rentable")
    return tokens


def load_markets(ids, key=None):
    print("3/3  Prix et capitalisations (CoinGecko)…")
    headers = {"x-cg-demo-api-key": key} if key else None
    out = {}
    ids = sorted(ids)
    for i in range(0, len(ids), 100):
        chunk = ids[i:i + 100]
        q = urllib.parse.urlencode({
            "vs_currency": "usd", "ids": ",".join(chunk), "per_page": 250,
            "price_change_percentage": "24h,7d",
        })
        for c in get_json(f"{CG_MARKETS}?{q}", headers):
            out[c["id"]] = c
        print(f"     {min(i + 100, len(ids))}/{len(ids)}")
        time.sleep(2.5)  # reste sous la limite gratuite
    return out


def build_rows(tokens, markets, min_rev, min_mcap, max_ps):
    rows = []
    for g, t in tokens.items():
        m = markets.get(g)
        if not m:
            continue
        mcap = m.get("market_cap") or 0
        fdv = m.get("fully_diluted_valuation") or 0
        rev = t["rev_year"]
        if rev < min_rev or mcap < min_mcap:
            continue
        ps = mcap / rev if rev else None
        if max_ps and ps and ps > max_ps:
            continue
        rows.append({
            "symbol": (m.get("symbol") or "").upper(),
            "name": m.get("name") or g,
            "gecko_id": g,
            "category": t["category"],
            "chains": ", ".join(sorted(t["chains"])[:4]),
            "protocols": ", ".join(sorted(set(t["protocols"]))[:4]),
            "price": m.get("current_price"),
            "mcap": mcap,
            "fdv": fdv,
            "rev_year": rev,
            "ps": ps,
            "ps_fdv": fdv / rev if fdv and rev else None,
            "chg24": m.get("price_change_percentage_24h_in_currency")
                     or m.get("price_change_percentage_24h"),
            "chg7": m.get("price_change_percentage_7d_in_currency"),
            "volume": m.get("total_volume"),
        })
    rows.sort(key=lambda r: r["ps"] if r["ps"] is not None else 1e18)
    return rows


# --------------------------------------------------------------------------
# Sortie
# --------------------------------------------------------------------------
def write_csv(rows, path):
    if not rows:
        return
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


PAGE = r"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Tableau de bord P/S crypto</title>
<style>
:root{color-scheme:light dark;--bg:light-dark(#fff,#0f1115);--card:light-dark(#f5f6f8,#181b21);--ink:light-dark(#14171c,#e9ecf1);--mute:light-dark(#66707d,#97a0ad);--line:light-dark(#e3e6ea,#262a32);--acc:#2f6bff;--up:#14a05a;--down:#e0483b;--warn:#d98a00}
*{box-sizing:border-box;min-width:0}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
header{padding:28px 20px 8px;max-width:1240px;margin:auto}
h1{font-size:30px;line-height:1.1;margin:0 0 6px}
.sub{color:var(--mute);margin:0}
.kpis,.ctl,main{max-width:1240px;margin:auto;padding:12px 20px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px}
.kpi{background:var(--card);border-radius:12px;padding:14px}
.kpi b{display:block;font-size:24px}
.kpi span{color:var(--mute);font-size:13px}
.ctl{display:flex;flex-wrap:wrap;gap:10px;align-items:end}
.ctl label{display:flex;flex-direction:column;font-size:13px;color:var(--mute);gap:4px}
input,select{font:16px system-ui;padding:8px 10px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--ink);min-height:44px}
.scroll{overflow-x:auto;border:1px solid var(--line);border-radius:12px}
table{border-collapse:collapse;width:100%;font-size:14px}
th,td{padding:10px 12px;text-align:right;white-space:nowrap;border-bottom:1px solid var(--line)}
th{position:sticky;top:0;background:var(--card);cursor:pointer;user-select:none;font-weight:600}
th:first-child,td:first-child,th:nth-child(2),td:nth-child(2){text-align:left}
td small{color:var(--mute);display:block;font-size:12px}
.up{color:var(--up)}.down{color:var(--down)}
.ps{font-weight:700;padding:3px 8px;border-radius:6px}
.ps.lo{background:color-mix(in srgb,var(--up) 18%,transparent)}
.ps.mid{background:color-mix(in srgb,var(--warn) 18%,transparent)}
.ps.hi{background:color-mix(in srgb,var(--down) 18%,transparent)}
footer{max-width:1240px;margin:auto;padding:16px 20px 40px;color:var(--mute);font-size:13px}
a{color:var(--acc)}
</style></head><body>
<header><h1>Tableau de bord P/S crypto</h1>
<p class="sub">Capitalisation ÷ revenus annuels (30 derniers jours × 12,2). Généré le __DATE__.</p></header>
<section class="kpis" id="kpis"></section>
<section class="ctl">
<label>Recherche<input id="q" placeholder="Nom ou symbole"></label>
<label>P/S max<input id="maxps" type="number" min="0" step="1" placeholder="ex. 20"></label>
<label>Capi. min (M$)<input id="minmc" type="number" min="0" step="1" placeholder="ex. 10"></label>
<label>Catégorie<select id="cat"><option value="">Toutes</option></select></label>
</section>
<main><div class="scroll"><table><thead><tr>
<th data-k="symbol">Token</th><th data-k="category">Catégorie</th><th data-k="mcap">Capi.</th>
<th data-k="rev_year">Revenus/an</th><th data-k="ps">P/S</th><th data-k="ps_fdv">P/S (FDV)</th>
<th data-k="chg24">24 h</th><th data-k="chg7">7 j</th><th data-k="volume">Volume 24 h</th>
</tr></thead><tbody id="tb"></tbody></table></div></main>
<footer>Sources : <a href="https://defillama.com/fees">DefiLlama</a> (revenus) et <a href="https://www.coingecko.com">CoinGecko</a> (marché).
Un P/S bas ne veut pas dire que les revenus reviennent aux détenteurs du token : vérifie les rachats, le burn et la répartition des frais.
Outil de tri, pas un conseil d'investissement.</footer>
<script>
{
const rows=__DATA__;
const $=i=>document.getElementById(i);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const money=v=>v==null?'–':v>=1e9?(v/1e9).toFixed(2)+' Md$':v>=1e6?(v/1e6).toFixed(1)+' M$':v>=1e3?(v/1e3).toFixed(0)+' k$':v.toFixed(0)+' $';
const x=v=>v==null?'–':(v<10?v.toFixed(1):v.toFixed(0))+'×';
const pct=v=>v==null?'–':`<span class="${v>=0?'up':'down'}">${v>=0?'+':''}${v.toFixed(1)} %</span>`;
const cls=v=>v==null?'':v<5?'lo':v<30?'mid':'hi';
let key='ps',dir=1;
[...new Set(rows.map(r=>r.category).filter(Boolean))].sort().forEach(c=>$('cat').insertAdjacentHTML('beforeend',`<option>${esc(c)}</option>`));
function draw(){
  const q=$('q').value.toLowerCase(),mp=+$('maxps').value||0,mm=(+$('minmc').value||0)*1e6,cat=$('cat').value;
  const f=rows.filter(r=>(!q||(r.name+' '+r.symbol).toLowerCase().includes(q))&&(!mp||(r.ps!=null&&r.ps<=mp))&&r.mcap>=mm&&(!cat||r.category===cat));
  f.sort((a,b)=>{const A=a[key],B=b[key];if(A==null)return 1;if(B==null)return -1;return(typeof A==='string'?A.localeCompare(B):A-B)*dir});
  $('tb').innerHTML=f.map(r=>`<tr><td><b>${esc(r.symbol)}</b><small>${esc(r.name)}</small></td><td>${esc(r.category)}<small>${esc(r.chains)}</small></td><td>${money(r.mcap)}</td><td>${money(r.rev_year)}</td><td><span class="ps ${cls(r.ps)}">${x(r.ps)}</span></td><td>${x(r.ps_fdv)}</td><td>${pct(r.chg24)}</td><td>${pct(r.chg7)}</td><td>${money(r.volume)}</td></tr>`).join('');
  const ps=f.map(r=>r.ps).filter(v=>v!=null).sort((a,b)=>a-b);
  const med=ps.length?ps[Math.floor(ps.length/2)]:null;
  $('kpis').innerHTML=[[f.length,'tokens affichés'],[f.filter(r=>r.ps!=null&&r.ps<5).length,'avec un P/S sous 5×'],[x(med),'P/S médian'],[f.filter(r=>(r.chg24||0)>10).length,'en hausse de plus de 10 % sur 24 h']].map(([v,l])=>`<div class="kpi"><b>${v}</b><span>${l}</span></div>`).join('');
}
document.querySelectorAll('th').forEach(th=>th.addEventListener('click',()=>{const k=th.dataset.k;dir=key===k?-dir:1;key=k;draw()}));
['q','maxps','minmc','cat'].forEach(i=>$(i).addEventListener('input',draw));
draw();
}
</script></body></html>"""


def write_html(rows, path):
    data = json.dumps(rows, ensure_ascii=False).replace("</", "<\\/")
    page = (PAGE.replace("__DATA__", data)
                .replace("__DATE__", html.escape(datetime.now().strftime("%d/%m/%Y à %H:%M"))))
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)


# --------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="Tableau de bord P/S crypto")
    ap.add_argument("--min-revenue", type=float, default=100_000)
    ap.add_argument("--min-mcap", type=float, default=1_000_000)
    ap.add_argument("--max-ps", type=float, default=0)
    ap.add_argument("--cg-key", default=os.environ.get("COINGECKO_DEMO_KEY"))
    ap.add_argument("--out", default="ps_dashboard.html")
    ap.add_argument("--no-open", action="store_true")
    a = ap.parse_args()

    try:
        revs = load_revenues()
        tokens = group_by_token(revs, load_gecko_map())
        markets = load_markets(tokens.keys(), a.cg_key)
    except urllib.error.HTTPError as e:
        sys.exit(f"Erreur HTTP {e.code} sur {e.url}. Réessaie dans une minute"
                 " (ou ajoute --cg-key si CoinGecko te limite).")
    except urllib.error.URLError as e:
        sys.exit(f"Pas de connexion : {e.reason}")

    rows = build_rows(tokens, markets, a.min_revenue, a.min_mcap, a.max_ps)
    write_html(rows, a.out)
    write_csv(rows, os.path.splitext(a.out)[0] + ".csv")
    print(f"\n{len(rows)} tokens → {os.path.abspath(a.out)} (+ .csv)")
    print("Les 10 P/S les plus bas :")
    for r in rows[:10]:
        print(f"  {r['symbol']:<8} P/S {r['ps']:>6.1f}×   capi {r['mcap']/1e6:>8.1f} M$"
              f"   revenus {r['rev_year']/1e6:>7.1f} M$/an")
    if not a.no_open:
        webbrowser.open("file://" + os.path.abspath(a.out))


if __name__ == "__main__":
    main()
