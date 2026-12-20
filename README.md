# Seedbox

Une seedbox auto-hébergée, simple et propre : un panneau web au-dessus de qBittorrent. Python sans dépendance, thème sombre.

## Fonctions

- **Débits** : limites d'envoi et de réception, avec des plages horaires (par exemple illimité la nuit).
- **Stockage** : quota, mise en attente quand il est plein, nettoyage des torrents peu rentables.
- **Statistiques** : dernière heure, aujourd'hui, depuis le début.
- **Recherche** : n'importe quel service Torznab, triés par popularité ou par ratio espéré. L'ajout reste manuel.
- **Accès** : un seul compte, créé par un lien à usage unique, avec blocage après plusieurs essais ratés.

## Installation

Sur une Debian 12 (machine, VM ou conteneur LXC), en root :

```sh
git clone https://github.com/tlacassi/seedbox.git
cd seedbox
TZ_NAME=Europe/Paris sh install.sh
```

Les fichiers vont dans `/data` : montes-y le volume de ton choix avant l'installation. Le script affiche à la fin le lien pour créer ton compte.

## Réseau

- Le panneau écoute en HTTP sur le port 80. **Ne l'expose pas tel quel sur internet** : mets-le derrière un reverse proxy ou un tunnel en HTTPS.
- Derrière un proxy, indique l'en-tête qui porte l'adresse du visiteur, pour que le blocage se fasse par visiteur : `Environment=TRUSTED_IP_HEADER=X-Real-IP` dans le service systemd (`CF-Connecting-IP` avec Cloudflare). Uniquement si le panneau n'est joignable que par ce proxy.
- Ouvrir le port 51413 (TCP et UDP) améliore l'envoi, sans être obligatoire.
- L'interface de qBittorrent reste limitée à la machine elle-même.

## Tests

```sh
for t in tests/test_*.py; do PYTHONPATH=. python3 -B "$t"; done
```

## Usage

Ne partage que des fichiers que tu as le droit de partager, et respecte les lois de ton pays.

## Licence

MIT
