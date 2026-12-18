# Tableau de bord P/S crypto

Un bot GitHub Actions relance `crypto_ps_dashboard.py` toutes les heures et publie la page sur GitHub Pages.

- Page : `https://<ton-pseudo>.github.io/<nom-du-depot>/`
- Données brutes : même adresse + `index.csv`
- Lancer à la main : onglet **Actions** → « Mise a jour du tableau de bord » → **Run workflow**

## Réglages (une seule fois)

1. **Settings → Pages → Source : GitHub Actions**
2. Recommandé : crée une clé « Demo » gratuite sur coingecko.com (Developer Dashboard), puis **Settings → Secrets and variables → Actions → New repository secret**, nom `COINGECKO_DEMO_KEY`.

## À savoir

- Sur un dépôt public, GitHub met en pause les tâches programmées après 60 jours sans activité. Il envoie un e-mail ; un clic sur « Enable workflow » dans l'onglet Actions les relance.
- Sources : DefiLlama (revenus) et CoinGecko (marché). Outil de tri, pas un conseil d'investissement.
