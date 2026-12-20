# SelfSeed

Ta seedbox, chez toi. Un panneau web sombre et soigné au-dessus de qBittorrent, dans un seul conteneur Docker. Python sans dépendance.

![Synthèse](docs/synthese.jpg)

## Démarrer

```sh
git clone https://github.com/tlacassi/selfseed.git
cd selfseed
cp .env.example .env      # facultatif : chemins, ports, fuseau
docker compose up -d --build
docker compose logs selfseed | grep "compte admin"
```

La dernière commande donne le lien, à usage unique, pour créer le compte admin.

Avec Portainer : **Stacks → Add stack → Repository**, avec l'adresse de ce dépôt, puis les variables ci-dessous.

## Variables

| Variable | Défaut | Rôle |
|---|---|---|
| `CONFIG_PATH` | `./config` | Comptes, réglages, statistiques, état de qBittorrent |
| `DATA_PATH` | `./data` | Fichiers téléchargés |
| `HTTP_PORT` | `8000` | Port du panneau |
| `BT_PORT` | `51413` | Port BitTorrent (TCP et UDP) |
| `TZ` | `Europe/Paris` | Fuseau des plages horaires |
| `PUID` / `PGID` | `1000` | Propriétaire des fichiers |
| `PUBLIC_URL` | vide | Adresse publique, pour des liens d'invitation complets |
| `TRUSTED_IP_HEADER` | vide | En-tête d'adresse du visiteur, derrière un proxy |

## Fonctions

- **Débits** : limites d'envoi et de réception, avec des plages horaires.
- **Stockage** : quota, mise en attente quand il est plein, nettoyage des torrents peu rentables.
- **Statistiques** : dernière heure, aujourd'hui, depuis le début.
- **Recherche** : n'importe quel service Torznab. L'ajout reste manuel.
- **Comptes** : admins et membres, invitations par lien à usage unique.

## Sécurité

- Le panneau parle HTTP. **Sur internet, mets-le derrière un reverse proxy ou un tunnel en HTTPS.**
- `TRUSTED_IP_HEADER` ne doit être réglé que si le panneau n'est joignable que par ce proxy.
- L'interface de qBittorrent reste enfermée dans le conteneur.

Mot de passe oublié par le seul admin :

```sh
docker compose exec -u 1000 selfseed python3 /app/app.py reset NOM
```

## Tests

```sh
for t in tests/test_*.py; do PYTHONPATH=app python3 -B "$t"; done
```

## Usage

Ne partage que des fichiers que tu as le droit de partager, et respecte les lois de ton pays.

## Licence

MIT
