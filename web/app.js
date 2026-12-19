{
const $ = s => document.querySelector(s);
const view = $('#view');
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const money = (v, cur) => v == null ? 'n.d.' : (v >= 1e12 ? (v/1e12).toFixed(2)+' T' : v >= 1e9 ? (v/1e9).toFixed(2)+' Md' : v >= 1e6 ? (v/1e6).toFixed(1)+' M' : v >= 1e3 ? (v/1e3).toFixed(0)+' k' : v.toFixed(0)) + (cur === 'USD' || !cur ? ' $' : ' ' + cur);
const price = (v, cur) => v == null ? 'n.d.' : (v >= 100 ? v.toFixed(2) : v >= 1 ? v.toFixed(3) : v.toPrecision(3)) + (cur && cur !== 'USD' ? ' ' + cur : ' $');
const pct = (v, d = 1) => v == null ? '<span class="muted">n.d.</span>' : `<span class="${v >= 0 ? 'up' : 'down'}">${v >= 0 ? '+' : ''}${(v*100).toFixed(d)} %</span>`;
const pctTxt = (v, d = 1) => v == null ? 'n.d.' : `${v >= 0 ? '+' : ''}${(v*100).toFixed(d)} %`;
const TIER_FR = {'WATCH': 'À surveiller', 'INTERESTING': 'Configuration intéressante', 'HIGH CONVICTION SETUP': 'Signaux multiples très forts'};
const tierTag = t => t ? `<span class="tier t-${t.split(' ')[0]}" title="${esc(t)}">${esc(TIER_FR[t] || t)}</span>` : '';
const ago = iso => { if (!iso) return 'jamais'; const m = (Date.now() - Date.parse(iso)) / 6e4; return m < 90 ? `il y a ${Math.round(m)} min` : m < 2880 ? `il y a ${Math.round(m/60)} h` : `il y a ${Math.round(m/1440)} j`; };
const fileId = a => `${a.type}_${String(a.id).replace(/\^/g,'_').replace(/\//g,'_')}`;
const link = a => `#asset:${a.type}:${encodeURIComponent(a.id)}`;
const cache = {};
async function get(name) {
  if (!cache[name]) cache[name] = fetch(name + '?v=' + Math.floor(Date.now() / 6e5)).then(r => { if (!r.ok) throw new Error(name); return r.json(); });
  return cache[name];
}
let S = null;
const filt = {};

function mini(comps) {
  return `<span class="mini" title="${esc(comps.map(c => `${c.label} ${c.points}/${c.max}`).join(' · '))}">` +
    comps.map(c => `<i style="flex:${c.max}"><b style="width:${(c.points / c.max * 100).toFixed(0)}%"></b></i>`).join('') + '</span>';
}

function table(rows, opts = {}) {
  const cols = [
    ['name', 'Actif', a => `<b>${esc(a.ticker)}</b>${a.is_new ? '<span class="new">NOUVEAU</span>' : ''}<small>${esc(a.name)} · ${esc(a.sector || '')}</small>`],
    ['score', 'Score', a => `<span class="score">${a.score.toFixed(0)}</span> ${tierTag(a.tier)}`],
    ['components', 'Détail', a => mini(a.components), 'hide-s'],
    ['price', 'Prix', a => price(a.price, a.currency)],
    ['chg1', a0 => a0 === 'crypto' ? '24 h' : '1 j', a => pct(a.chg1)],
    ['chg5', a0 => a0 === 'crypto' ? '7 j' : '5 j', a => pct(a.chg5), 'hide-s'],
    ['mcap', 'Capi.', a => money(a.mcap, a.currency), 'hide-s'],
    ['risk_count', 'Risques', a => a.risk_count ? `<span class="down">${a.risk_count}</span>` : '<span class="muted">0</span>'],
  ];
  const key = opts.sort || 'score';
  return `<div class="card scroll"><table><thead><tr>${cols.map(c => `<th class="${c[0] === 'name' ? 'l' : ''} ${c[3] || ''}" data-k="${c[0]}">${typeof c[1] === 'function' ? c[1](opts.kind) : c[1]}</th>`).join('')}</tr></thead>
  <tbody>${rows.map(a => `<tr data-h="${link(a)}">${cols.map(c => `<td class="${c[3] || ''}">${c[2](a)}</td>`).join('')}</tr>`).join('') || `<tr><td colspan="8" class="muted">Aucun actif ne correspond.</td></tr>`}</tbody></table></div>`;
}

function bindRows(root = view) {
  root.querySelectorAll('tr[data-h]').forEach(tr => tr.onclick = () => location.hash = tr.dataset.h);
}

// ------------------------------------------------------------------ vues
async function overview() {
  const A = S.assets;
  const st = A.filter(a => a.type === 'stock').sort((a, b) => b.score - a.score).slice(0, 20);
  const cr = A.filter(a => a.type === 'crypto').sort((a, b) => b.score - a.score).slice(0, 20);
  const nw = A.filter(a => a.is_new).sort((a, b) => b.score - a.score);
  const fg = S.fear_greed?.[0];
  const hc = A.filter(a => a.tier === 'HIGH CONVICTION SETUP').length, it = A.filter(a => a.tier === 'INTERESTING').length, wa = A.filter(a => a.tier === 'WATCH').length;
  const bad = Object.values(S.sources).filter(s => !s.ok).length;
  view.innerHTML = `
  <section class="hero"><h1>${hc + it ? `${hc + it} configurations à étudier aujourd'hui` : 'Aucune configuration forte pour l\'instant'}</h1>
  <p class="muted">${S.counts.stock} actions (États-Unis et Europe) et ${S.counts.crypto} cryptos analysées. Mise à jour ${ago(S.generated_at)}.</p></section>
  <section class="kpis">
    <div class="kpi"><b style="color:var(--hi)">${hc}</b><span>Signaux multiples très forts (80+)</span></div>
    <div class="kpi"><b style="color:var(--warn)">${it}</b><span>Configurations intéressantes (65–79)</span></div>
    <div class="kpi"><b style="color:#9db8ff">${wa}</b><span>À surveiller (50–64)</span></div>
    <div class="kpi"><b class="up">${nw.length}</b><span>Nouvelles détections</span></div>
    <div class="kpi"><b>${fg ? fg.value : 'n.d.'}</b><span>Fear &amp; Greed crypto${fg ? ' · ' + esc(fg.label) : ''}</span></div>
    <div class="kpi"><b class="${bad ? 'down' : 'up'}">${bad ? bad + ' en échec' : 'OK'}</b><span><a href="#sources">Sources de données</a></span></div>
  </section>
  <div class="warnbox">Les seuils 50, 65 et 80 sont des hypothèses de départ, à calibrer avec le backtest. Un score de 85 ne veut pas dire 85 % de chances de hausse : c'est un nombre de signaux concordants.</div>
  ${nw.length ? `<h2>Nouvelles détections</h2><div class="grid3">${nw.slice(0, 9).map(card).join('')}</div>` : ''}
  <div class="grid2"><div><h2>Top 20 actions</h2>${table(st, {kind: 'stock'})}</div><div><h2>Top 20 crypto</h2>${table(cr, {kind: 'crypto'})}</div></div>`;
  bindRows();
}

function card(a) {
  return `<a class="card" href="${link(a)}" style="display:block;color:inherit;text-decoration:none">
    <div style="display:flex;justify-content:space-between;gap:8px;align-items:start"><div><b>${esc(a.ticker)}</b> <span class="muted small">${esc(a.name)}</span></div><span class="score">${a.score.toFixed(0)}</span></div>
    <div style="margin:6px 0">${tierTag(a.tier)} <span class="small muted">${a.type === 'crypto' ? 'Crypto' : esc(a.region)} · ${pctTxt(a.chg1)} ${a.type === 'crypto' ? '24 h' : '1 j'}</span></div>
    <ul class="r">${a.top_reasons.map(r => `<li>${esc(r)}</li>`).join('')}</ul>
    ${a.risks_short.length ? `<div class="small down" style="margin-top:6px">⚠ ${esc(a.risks_short[0])}</div>` : ''}</a>`;
}

function listView(kind) {
  const all = S.assets.filter(a => a.type === kind);
  const f = filt[kind] ||= {q: '', score: 0, mcap: 0, liq: 0, sector: '', exch: '', tier: '', sort: 'score', dir: -1};
  const sectors = [...new Set(all.map(a => a.sector).filter(Boolean))].sort();
  const exch = [...new Set(all.flatMap(a => (a.exchange || '').split('/')).filter(Boolean))].sort();
  view.innerHTML = `<section class="hero"><h1>${kind === 'stock' ? 'Actions' : 'Crypto'}</h1><p class="muted">${all.length} actifs notés. Clique sur un en-tête pour trier, sur une ligne pour l'analyse.</p></section>
  <div class="filters">
    <label>Recherche<input id="f-q" value="${esc(f.q)}" placeholder="Nom ou symbole"></label>
    <label>Score min<input id="f-score" type="number" min="0" max="100" value="${f.score || ''}"></label>
    <label>Niveau<select id="f-tier"><option value="">Tous</option>${['WATCH', 'INTERESTING', 'HIGH CONVICTION SETUP'].map(t => `<option value="${t}" ${f.tier === t ? 'selected' : ''}>${TIER_FR[t]}</option>`).join('')}</select></label>
    <label>Capi. min (M)<input id="f-mcap" type="number" min="0" value="${f.mcap || ''}"></label>
    <label>Liquidité min (M/j)<input id="f-liq" type="number" min="0" step="0.5" value="${f.liq || ''}"></label>
    <label>Secteur<select id="f-sector"><option value="">Tous</option>${sectors.map(s => `<option ${f.sector === s ? 'selected' : ''}>${esc(s)}</option>`).join('')}</select></label>
    ${kind === 'stock' ? `<label>Indice<select id="f-exch"><option value="">Tous</option>${exch.map(s => `<option ${f.exch === s ? 'selected' : ''}>${esc(s)}</option>`).join('')}</select></label>` : ''}
  </div><div id="tbl"></div>`;
  const draw = () => {
    let r = all.filter(a => (!f.q || (a.name + ' ' + a.ticker).toLowerCase().includes(f.q.toLowerCase())) && a.score >= (f.score || 0)
      && (!f.tier || a.tier === f.tier) && (a.mcap || 0) >= (f.mcap || 0) * 1e6 && (a.liquidity || 0) >= (f.liq || 0) * 1e6
      && (!f.sector || a.sector === f.sector) && (!f.exch || (a.exchange || '').split('/').includes(f.exch)));
    r.sort((a, b) => { const x = a[f.sort], y = b[f.sort]; if (x == null) return 1; if (y == null) return -1; return (typeof x === 'string' ? x.localeCompare(y) : x - y) * f.dir; });
    $('#tbl').innerHTML = table(r.slice(0, 300), {kind}) + (r.length > 300 ? `<p class="muted small">300 premiers sur ${r.length}.</p>` : '');
    $('#tbl').querySelectorAll('th').forEach(th => th.onclick = () => { const k = th.dataset.k === 'components' ? 'score' : th.dataset.k; f.dir = f.sort === k ? -f.dir : -1; f.sort = k; draw(); });
    bindRows($('#tbl'));
  };
  [['q', 'q'], ['score', 'score', 1], ['tier', 'tier'], ['mcap', 'mcap', 1], ['liq', 'liq', 1], ['sector', 'sector'], ['exch', 'exch']].forEach(([id, k, num]) => {
    const el = $('#f-' + id); if (el) el.addEventListener('input', () => { f[k] = num ? +el.value || 0 : el.value; draw(); });
  });
  draw();
}

let chart;
async function assetView(type, id) {
  view.innerHTML = '<p class="muted pad">Chargement…</p>';
  let a;
  try { a = await get(`assets/${fileId({type, id})}.json`); } catch { view.innerHTML = '<p class="pad">Actif introuvable dans la dernière mise à jour.</p>'; return; }
  const comps = a.components;
  view.innerHTML = `
  <div class="asset-head"><div><p class="muted small"><a href="#${type === 'stock' ? 'stocks' : 'crypto'}">← ${type === 'stock' ? 'Actions' : 'Crypto'}</a> · ${esc(a.sector || '')} · ${esc(a.exchange || '')}</p>
    <h1>${esc(a.name)} <span class="muted">${esc(a.ticker)}</span></h1>
    <p>${price(a.price, a.currency)} · ${pct(a.chg1)} ${type === 'crypto' ? '24 h' : '1 j'} · ${pct(a.chg5)} ${type === 'crypto' ? '7 j' : '5 j'} · ${pct(a.chg20)} ${type === 'crypto' ? '30 j' : '20 j'}
    <span class="muted small">· cours du ${esc(String(a.price_date || '').slice(0, 16).replace('T', ' '))}</span></p></div>
    <div style="text-align:right"><div class="big">${a.score.toFixed(0)}<span class="muted" style="font-size:20px">/100</span></div>${tierTag(a.tier) || '<span class="muted small">Sous le seuil d\'alerte</span>'}
    <div class="small muted">Brut ${a.raw} − risques ${a.penalty} · couverture des données ${(a.coverage * 100).toFixed(0)} %</div></div></div>
  ${a.cap_note ? `<div class="warnbox">${esc(a.cap_note)} (aucun indicateur isolé ne suffit).</div>` : ''}
  ${a.new_signals?.length ? `<p>Nouveaux signaux depuis le dernier passage : ${a.new_signals.map(s => `<span class="chip">${esc(s.replace(/_/g, ' '))}</span>`).join('')}</p>` : ''}
  <div class="card"><h3>Prix et volume (200 derniers jours)</h3><div class="chartbox"><canvas id="ch"></canvas></div></div>
  <div class="grid2" style="margin-top:16px">
    <div class="card"><h3>Pourquoi ce score</h3>${comps.map(c => `<div class="comp"><b>${esc(c.label)}</b><span style="text-align:right">${c.points} / ${c.max}</span><div class="track"><b style="width:${c.points / c.max * 100}%"></b></div></div>
      <ul class="r">${c.reasons.filter(r => r.text).map(r => `<li>${esc(r.text)} <span class="muted small">(+${r.points}${r.source ? ' · ' + (String(r.source).startsWith('http') ? `<a href="${esc(r.source)}" target="_blank" rel="noopener">source</a>` : esc(r.source)) : ''})</span></li>`).join('')}
      ${c.missing.map(m => `<li class="muted">Donnée manquante : ${esc(m)}</li>`).join('')}</ul>`).join('')}</div>
    <div>
      <div class="card"><h3>Risques détectés</h3>${a.risks.length ? a.risks.map(f => `<div class="flag">${esc(f.text)} <span class="muted small">(−${f.penalty})</span></div>`).join('') : '<p class="muted">Aucun risque majeur détecté par les règles.</p>'}
      <h3 style="margin-top:14px">Signaux contradictoires</h3>${a.contradictions.length ? a.contradictions.map(t => `<div class="con">${esc(t)}</div>`).join('') : '<p class="muted">Aucun.</p>'}</div>
      ${a.similar ? `<div class="card" style="margin-top:16px"><h3>Comparaison historique</h3><p>Sur le backtest, les ${a.similar.signals} signaux de niveau « ${esc(TIER_FR[a.similar.tier] || a.similar.tier)} » ont donné une performance médiane de <b>${pctTxt(a.similar.median14)}</b> à 14 jours, ont battu l'indice dans <b>${(a.similar.precision14 * 100).toFixed(0)} %</b> des cas, avec une baisse moyenne maximale de ${pctTxt(a.similar.mae14)} en cours de route.</p><p class="muted small">${esc(a.similar.note)}. Les performances passées ne préjugent pas des futures.</p></div>` : ''}
      ${a.catalysts?.length ? `<div class="card" style="margin-top:16px"><h3>Catalyseurs</h3>${a.catalysts.map(newsItem).join('')}</div>` : ''}
      ${a.analyst_actions?.length ? `<div class="card" style="margin-top:16px"><h3>Actions d'analystes (30 j)</h3>${a.analyst_actions.map(x => `<div class="small">${esc(x.date.slice(0, 10))} · ${esc(x.firm)} : ${esc(x.action)} ${esc(x.from)} → ${esc(x.to)}</div>`).join('')}</div>` : ''}
      ${a.next_earnings ? `<p class="muted small">Prochains résultats : ${esc(a.next_earnings.slice(0, 10))}</p>` : ''}
      <div class="card" style="margin-top:16px"><h3>Actualités</h3>${a.news?.length ? a.news.map(newsItem).join('') : '<p class="muted">Aucune actualité récente trouvée.</p>'}</div>
    </div></div>`;
  if (!window.Chart || !a.history?.length) $('#ch').closest('.card').innerHTML = '<h3>Prix et volume</h3><p class="muted">Graphique indisponible.</p>';
  if (window.Chart && a.history?.length) {
    const h = a.history;
    chart?.destroy();
    chart = new Chart($('#ch'), {data: {labels: h.map(x => x[0]), datasets: [
      {type: 'line', label: 'Prix', data: h.map(x => x[1]), borderColor: '#5b8cff', borderWidth: 2, pointRadius: 0, yAxisID: 'y', tension: .15},
      {type: 'bar', label: 'Volume', data: h.map(x => x[2]), backgroundColor: 'rgba(141,153,181,.28)', yAxisID: 'v'}]},
      options: {maintainAspectRatio: false, interaction: {mode: 'index', intersect: false}, plugins: {legend: {labels: {color: '#8d99b5'}}},
        scales: {x: {ticks: {color: '#8d99b5', maxTicksLimit: 8}, grid: {color: '#1b2540'}}, y: {position: 'right', ticks: {color: '#8d99b5'}, grid: {color: '#1b2540'}},
          v: {position: 'left', display: false, max: Math.max(...h.map(x => x[2] || 0)) * 3.5}}}});
  }
}

function newsItem(e) {
  return `<div class="news"><a href="${esc(e.link)}" target="_blank" rel="noopener">${esc(e.title)}</a>
  <div class="small muted">${esc(e.source)} · ${esc(e.published.slice(0, 16).replace('T', ' '))} · ${e.sentiment > 0 ? '<span class="up">positif</span>' : e.sentiment < 0 ? '<span class="down">négatif</span>' : 'neutre'} · importance ${e.importance}/3 · fiabilité ${(e.credibility * 100).toFixed(0)} %
  ${e.tags.map(t => `<span class="chip">${esc(t)}</span>`).join('')}</div></div>`;
}

async function newsView() {
  const N = await get('news.json');
  const f = filt.news ||= {type: '', s: '', q: ''};
  view.innerHTML = `<section class="hero"><h1>Actualités</h1><p class="muted">Classées par mots-clés : importance (1 à 3), fiabilité de la source et impact potentiel. Chaque étiquette indique la règle déclenchée.</p></section>
  <div class="filters"><label>Recherche<input id="n-q" value="${esc(f.q)}"></label><label>Type<select id="n-type"><option value="">Tous</option><option value="stock">Actions</option><option value="crypto">Crypto</option></select></label>
  <label>Tonalité<select id="n-s"><option value="">Toutes</option><option value="pos">Positive</option><option value="neg">Négative</option><option value="imp">Importance 3</option></select></label></div><div class="card" id="nl"></div>`;
  const draw = () => {
    const r = N.filter(e => (!f.type || e.asset_type === f.type) && (!f.q || (e.title + e.symbol).toLowerCase().includes(f.q.toLowerCase()))
      && (!f.s || (f.s === 'pos' ? e.sentiment > 0 : f.s === 'neg' ? e.sentiment < 0 : e.importance === 3)));
    $('#nl').innerHTML = r.slice(0, 150).map(e => `<div><a class="chip" href="#asset:${e.asset_type}:${encodeURIComponent(e.asset_id)}">${esc(e.symbol)}</a></div>${newsItem(e)}`).join('') || '<p class="muted">Aucune actualité.</p>';
  };
  $('#n-type').value = f.type; $('#n-s').value = f.s;
  ['q', 'type', 's'].forEach(k => $('#n-' + k).addEventListener('input', e => { f[k] = e.target.value; draw(); }));
  draw();
}

async function alertsView() {
  const H = await get('alerts.json');
  view.innerHTML = `<section class="hero"><h1>Historique des alertes</h1><p class="muted">Chaque alerte est enregistrée avec son prix et son heure. La performance depuis l'alerte est mesurée au dernier prix connu (suivi réel, sans coûts).</p></section>
  <div class="card scroll"><table><thead><tr><th class="l">Date</th><th class="l">Actif</th><th>Niveau</th><th>Score</th><th>Prix à l'alerte</th><th>Depuis</th><th class="l hide-s">Raisons</th></tr></thead><tbody>
  ${H.map(e => `<tr data-h="#asset:${e.type}:${encodeURIComponent(e.id)}"><td class="l">${esc(e.ts.slice(0, 16).replace('T', ' '))}</td><td class="l"><b>${esc(e.ticker)}</b><small>${esc(e.name)}</small></td><td>${tierTag(e.tier)}</td><td>${e.score.toFixed(0)}</td><td>${price(e.price, e.currency)}</td><td>${pct(e.perf)}</td><td class="l hide-s"><small style="max-width:420px">${esc((e.reasons || []).slice(0, 2).join(' · '))}</small></td></tr>`).join('') || '<tr><td colspan="7" class="muted">Aucune alerte pour l\'instant.</td></tr>'}
  </tbody></table></div>`;
  bindRows();
}

async function backtestView() {
  const B = await get('backtest.json');
  const hz = ['1', '3', '7', '14', '30'];
  const block = (k, b) => !b ? `<div class="card"><h3>${k === 'stock' ? 'Actions' : 'Crypto'}</h3><p class="muted">Pas encore calculé (il faut assez d'historique ; le backtest tourne tous les 3 jours).</p></div>` : `
  <h2>${k === 'stock' ? 'Actions' : 'Crypto'} <span class="muted small">${b.assets} actifs · ${esc(b.period[0])} → ${esc(b.period[1])} · coûts ${(b.cost * 100).toFixed(1)} % aller-retour · calculé ${ago(b.computed_at)}</span></h2>
  ${b.caveats.map(c => `<div class="warnbox">${esc(c)}</div>`).join('')}
  <div class="card scroll"><h3>Performance des signaux par niveau</h3><table><thead><tr><th class="l">Niveau</th><th>Signaux</th>${hz.map(h => `<th>${h} j : moy. / préc.</th>`).join('')}</tr></thead><tbody>
  ${Object.entries(b.by_tier).map(([t, m]) => `<tr><td class="l">${tierTag(t)}</td><td>${m.signals}</td>${hz.map(h => m[h] ? `<td>${pct(m[h].avg)} / ${(m[h].precision * 100).toFixed(0)} %</td>` : '<td class="muted">–</td>').join('')}</tr>`).join('')}
  </tbody></table><p class="muted small">Moyenne après coûts / précision = part des signaux qui battent l'indice de référence.</p></div>
  <div class="card scroll" style="margin-top:14px"><h3>Détail à 14 jours</h3><table><thead><tr><th class="l">Niveau</th><th>Précision</th><th>Faux positifs</th><th>Moyenne</th><th>Médiane</th><th>vs indice</th><th>Pire baisse moy.</th><th>Meilleure hausse moy.</th></tr></thead><tbody>
  ${Object.entries(b.by_tier).map(([t, m]) => m['14'] ? `<tr><td class="l">${tierTag(t)}</td><td>${(m['14'].precision * 100).toFixed(0)} %</td><td>${(m['14'].false_positive * 100).toFixed(0)} %</td><td>${pct(m['14'].avg)}</td><td>${pct(m['14'].median)}</td><td>${pct(m['14'].avg_excess)}</td><td>${pct(m['14'].mae)}</td><td>${pct(m['14'].mfe)}</td></tr>` : '').join('')}
  </tbody></table><p class="muted small">Faux positif = signal suivi d'une perte après coûts.</p></div>
  <div class="card scroll" style="margin-top:14px"><h3>Validation walk-forward (hors échantillon)</h3>
  <p class="small muted">Le seuil est choisi sur une période passée, puis testé sur la période suivante, jamais vue.</p>
  ${b.walk_forward.out_of_sample['14'] ? `<p>Hors échantillon, à 14 jours : ${b.walk_forward.out_of_sample.signals} signaux, précision <b>${(b.walk_forward.out_of_sample['14'].precision * 100).toFixed(0)} %</b>, moyenne ${pct(b.walk_forward.out_of_sample['14'].avg)}, écart à l'indice ${pct(b.walk_forward.out_of_sample['14'].avg_excess)}.</p>` : '<p class="muted">Pas assez de signaux hors échantillon.</p>'}
  <table><thead><tr><th class="l">Période testée</th><th>Seuil retenu</th><th>Signaux</th><th>Précision 14 j</th><th>Moyenne 14 j</th></tr></thead><tbody>
  ${b.walk_forward.folds.map(f => `<tr><td class="l">${esc(f.from)} → ${esc(f.to)}</td><td>${f.threshold}</td><td>${f.test.signals}</td><td>${f.test['14'] ? (f.test['14'].precision * 100).toFixed(0) + ' %' : '–'}</td><td>${f.test['14'] ? pct(f.test['14'].avg) : '–'}</td></tr>`).join('')}
  </tbody></table></div>
  <div class="card scroll" style="margin-top:14px"><h3>Recherche : avant les grosses hausses</h3><p class="small muted">${esc(b.research.definition)} ${b.research.events} hausses et ${b.research.failures} faux départs étudiés. Valeurs médianes.</p>
  <table><thead><tr><th class="l">Indicateur</th>${b.research.lags.map(l => `<th>J−${l} gagnants / échecs</th>`).join('')}<th>Pouvoir discriminant</th></tr></thead><tbody>
  ${Object.entries(b.research.table).map(([n, row]) => `<tr><td class="l">${esc(n)}</td>${b.research.lags.map(l => `<td>${fmt(row[l].winners)} / ${fmt(row[l].failures)}</td>`).join('')}<td>${b.research.discrimination[n] == null ? '–' : `<b class="${b.research.discrimination[n] > 0 ? 'up' : 'down'}">${b.research.discrimination[n].toFixed(2)}</b>`}</td></tr>`).join('')}
  </tbody></table><p class="muted small">Pouvoir discriminant : écart entre gagnants et faux départs à J−7, en écarts-types. Positif = l'indicateur était plus élevé avant les vraies hausses ; il mérite plus de poids dans config.yaml.</p></div>`;
  view.innerHTML = `<section class="hero"><h1>Backtest et recherche historique</h1><p class="muted">Signal connu à la clôture, entrée à la clôture du lendemain, coûts déduits, données strictement datées.</p></section>${block('stock', B.stock)}${block('crypto', B.crypto)}`;
}
const fmt = v => v == null ? '–' : Math.abs(v) >= 10 ? v.toFixed(0) : v.toFixed(2);

function sourcesView() {
  const s = Object.entries(S.sources).sort();
  view.innerHTML = `<section class="hero"><h1>Sources et fraîcheur des données</h1><p class="muted">Dernier passage complet ${ago(S.generated_at)} (${S.state.run_seconds || '?'} s). Aucune donnée manquante n'est inventée : un composant sans données vaut 0 et l'indique.</p></section>
  <div class="card scroll"><table><thead><tr><th class="l">Source</th><th>État</th><th>Dernière réussite</th><th>Éléments</th><th class="l">Détail</th></tr></thead><tbody>
  ${s.map(([n, v]) => `<tr><td class="l">${v.url ? `<a href="${esc(v.url)}" target="_blank" rel="noopener">${esc(n)}</a>` : esc(n)}</td><td class="${v.ok ? 'ok' : 'ko'}">${v.ok ? 'OK' : 'Échec'}</td><td>${ago(v.fetched_at)}</td><td>${v.count ?? '–'}</td><td class="l"><small style="max-width:420px;white-space:normal">${esc(v.detail)}</small></td></tr>`).join('')}
  </tbody></table></div>
  <h2>Méthode</h2><div class="grid2">
  <div class="card"><h3>Actions (100 points)</h3><p class="small">Volume inhabituel 20 · Catalyseur fondamental 25 (résultats vs attentes, croissance et accélération du CA, marges, contrats rapportés au CA, partenariats, autorisations, produits, achats d'initiés) · Structure technique 20 (sortie de couloir avec volume 2–5×, RSI 50–70, moyenne 20 j reprise, moyenne 50 j, MACD, cassure de résistance, compression puis expansion) · Force relative et secteur 15 · Révisions des prévisions 10 · Sentiment et actualités 10.</p></div>
  <div class="card"><h3>Crypto (100 points)</h3><p class="small">Volume et liquidité 15 · On-chain 20 (TVL, revenus, volumes DEX) · Structure technique 20 · Catalyseurs et développement 20 (actualités, P/S, commits GitHub) · Flux et dérivés 15 (intérêt ouvert compté seulement si le marché est sain, financement) · Sentiment 10 (intérêt en hausse sans emballement). Non couverts en gratuit : adresses actives, flux des exchanges, baleines, calendrier des déblocages.</p></div>
  <div class="card"><h3>Règles de validation</h3><p class="small">Moins de 3 familles de signaux fortes : score plafonné à 64. Moins de 2 : plafonné à 49. Les risques (petite capitalisation, liquidité, écart achat-vente, actions en circulation en hausse, émission, dilution des tokens, hausse déjà faite, annonces non vérifiées, manipulation possible, financement surchauffé) retirent jusqu'à 30 points.</p></div>
  <div class="card"><h3>Limites</h3><p class="small">Données gratuites, parfois en retard ou incomplètes. Les cours européens sont en devise locale (pence pour Londres). Classement par mots-clés, pas par IA. Outil de recherche, pas un conseil d'investissement.</p></div></div>`;
}

// ------------------------------------------------------------------ routeur
async function route() {
  const h = decodeURIComponent(location.hash.slice(1)) || 'overview';
  document.querySelectorAll('#nav a').forEach(a => a.classList.toggle('on', a.getAttribute('href') === '#' + h.split(':')[0]));
  window.scrollTo(0, 0);
  try {
    if (!S) { S = await get('summary.json'); $('#gen').textContent = `Données générées le ${new Date(S.generated_at).toLocaleString('fr-FR')}.`; }
    if (h.startsWith('asset:')) { const [, t, ...rest] = h.split(':'); return assetView(t, rest.join(':')); }
    ({overview, stocks: () => listView('stock'), crypto: () => listView('crypto'), news: newsView, alerts: alertsView, backtest: backtestView, sources: sourcesView}[h] || overview)();
  } catch (e) {
    view.innerHTML = `<p class="pad">Les données ne sont pas encore disponibles (${esc(e.message)}). Le premier passage du bot peut prendre quelques minutes.</p>`;
  }
}
addEventListener('hashchange', route);
route();
}
