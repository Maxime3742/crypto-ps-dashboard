# Système de détection précoce — actions et crypto

Plateforme de **recherche** qui cherche, toutes les heures, des actions (États-Unis et Europe) et des cryptos
montrant une combinaison inhabituelle de signaux positifs **avant** un éventuel grand mouvement.
Aucun compte de courtage n'est connecté, aucun ordre réel n'est passé.

- Tableau de bord : `https://maxime3742.github.io/crypto-ps-dashboard/`
- Ancien tableau P/S : `…/ps.html`

## Architecture

| Module | Fichier | Rôle |
|---|---|---|
| Scanner actions | `edsys/stocks.py` | Univers (S&P 500, Nasdaq-100, CAC 40, DAX, FTSE 100, AEX, IBEX, FTSE MIB, SMI), cours Yahoo Finance, fondamentaux, résultats, révisions d'analystes |
| Scanner crypto | `edsys/crypto.py` | Top 250 CoinGecko, historique, dérivés (intérêt ouvert, financement), tendances, TVL/revenus/DEX DefiLlama, Fear & Greed |
| Veille d'actualités | `edsys/news.py` | Flux RSS, classement par importance, fiabilité de la source et impact |
| Moteur de détection | `edsys/features.py`, `edsys/scoring.py` | Indicateurs datés, scores explicables (chaque point a sa raison et sa source) |
| Risque et validation | `edsys/scoring.py` | Liquidité, volatilité, dilution, hausse déjà faite, volume suspect, actualités négatives, règle multi-signaux |
| Alertes | `edsys/alerts.py` | WATCH 50–64, INTERESTING 65–79, HIGH CONVICTION 80–100, historique dans `data/alerts_history.jsonl` |
| Backtest | `edsys/backtest.py` | Rendements 1/3/7/14/30 j, précision, faux positifs, MAE/MFE, vs indice, coûts, walk-forward, recherche avant les grosses hausses |
| Tableau de bord | `edsys/dashboard.py`, `web/` | Page statique publiée sur GitHub Pages |

Tous les poids et seuils sont dans `config.yaml`.

## Fonctionnement automatique

`.github/workflows/update.yml` tourne toutes les heures :
crypto et actualités à chaque passage, actions une fois par jour (> 20 h), backtest tous les 3 jours.
Les données lourdes sont conservées dans le cache GitHub Actions ; l'historique des alertes est versionné dans `data/`.

Lancer à la main : onglet **Actions** → workflow → **Run workflow** (`auto`, `all`, `crypto`, `stocks`, `backtest`).

Recommandé : secret `COINGECKO_DEMO_KEY` (clé Demo gratuite CoinGecko) pour éviter les blocages.

## Limites (version gratuite)

- Pas de flux d'exchanges on-chain, de déblocages de tokens ni d'activité GitHub.
- Actualités classées par mots-clés, pas par une IA.
- Backtest sur la partie prix/volume/force relative seulement (pas d'historique daté gratuit pour le reste),
  avec biais du survivant (composition actuelle des indices).
- Données gratuites parfois en retard ou incomplètes ; rien n'est inventé : une donnée manquante vaut 0 et l'indique.

Outil de recherche, pas un conseil d'investissement.
