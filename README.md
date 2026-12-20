# SelfSeed

Your own seedbox, at home. A clean dark web panel on top of qBittorrent, in a single Docker container. Python with no dependencies.

![Overview](docs/overview.jpg)

## Features

- **Speed limits** with daily time slots, for example unlimited at night.
- **Storage quota**: downloads wait when it is full, and unprofitable torrents can be cleaned up.
- **Statistics**: last hour, today, since the start.
- **Search** any Torznab service, sorted by popularity or by what a torrent should bring for what it costs.
- **Suggestions**: the panel scans your services on a timer (newest results and, little by little, older ones) and proposes the best torrents within a daily download budget. You tick and add: nothing is added on its own.
- **Custom cards**: show figures from any JSON API, such as your account on a service.
- **Diagnostics**: per-torrent details (seeders, leechers, trackers) with a warning icon explaining what is wrong, health checks, journals, and a one-click report to share when debugging.
- **Accounts**: admins and members, invitations by single-use link, password reset links.
- **Languages**: English (default) and French.

## Quick start

You need Docker with the compose plugin.

```sh
git clone https://github.com/tlacassi/selfseed.git
cd selfseed
./install.sh        # or ./install.sh fr for a French interface
```

The script writes a `.env` file, builds the image, starts the container and prints the link that creates your admin account.

Prefer to do it by hand?

```sh
docker compose up -d --build
docker compose logs selfseed     # the admin link is in there
```

With Portainer: **Stacks → Add stack → Repository**, use this repository URL and add the variables below. Set `CONFIG_PATH` and `DATA_PATH` to absolute paths, deploy, then read the container logs.

## Settings

All optional, set them in `.env` and run `docker compose up -d` again.

| Variable | Default | Purpose |
|---|---|---|
| `UI_LANG` | `en` | Interface language: `en` or `fr` |
| `CONFIG_PATH` | `./config` | Accounts, settings, statistics, qBittorrent state |
| `DATA_PATH` | `./data` | Downloaded files |
| `HTTP_PORT` | `8000` | Panel port |
| `BT_PORT` | `51413` | BitTorrent port (TCP and UDP) |
| `TZ` | `UTC` | Time zone used by the time slots |
| `PUID` / `PGID` | `1000` | Owner of the files |
| `PUBLIC_URL` | empty | Public address, used in invitation links |
| `TRUSTED_IP_HEADER` | empty | Visitor address header, behind a reverse proxy |

## Custom cards

Put JSON files in `CONFIG_PATH/cards/` to add your own cards to the overview page (admins only). Start from [examples/card.json](examples/card.json):

- `url`: an https address returning JSON, read at most every 5 minutes. `token` is sent as `Authorization: Bearer`.
- `value`: a dotted path in the answer, like `transfer.uploaded.total`. With `"format": "ratio"`, use `a / b`.
- `format`: `bytes`, `number`, `text` or `ratio`. `"storage": true` also shows the figure on the storage page.

An admin can replace a card's key from the page. Cards are data, not code, and live outside the repository: `git pull` never touches them.

## Suggestions and the optimised score

For each result the panel estimates:

- **gain**: what you can expect to send. Each leecher downloads the file once and shares it among the seeders plus you, so your share is `leechers / (seeders + 1)`, capped at 3 copies, with a bonus for torrents under 6 hours old.
- **cost**: what counts as downloaded on your account, `size × download factor` (0 for freeleech, or for everything when "site-wide freeleech" is ticked).

It keeps torrents with enough seeders (at least one, and optionally a maximum to stay out of crowded swarms), enough leechers, a size that fits the quota and the maximum size, and an expected ratio (`gain / cost`) above your threshold, then ranks them by `gain − cost`. Labels show freeleech, half price, recent (under 24 h) and few seeders (older than 3 days with 3 seeders or fewer).

Suggestions respect a **daily budget** (what may be downloaded per day), the free space, and, when a custom card shows your account ratio, a **floor** below which only freeleech is proposed. Each scan reads at most 5 pages: the 3 newest (shared with the Search box and reused for 15 minutes) and 2 older ones, going further back every time. Requests to a service are spaced by 6 seconds, and when it answers "too many requests" (HTTP 429 or a rate-limit message) nothing is sent to it for as long as it asks ("Retry in 37 seconds"), or 10 minutes when it does not say; a new refusal soon after doubles the pause, up to 2 hours. The scan interval cannot be shorter than 10 minutes. All of this is set under "Suggestion settings" on the Torrents page.

Optionally, torrents that had no leecher at all for a number of days can be deleted, only once they were seeded for the minimum time.

## Diagnostics

- **Torrents page**: click a torrent for its swarm (seeders and leechers, connected and total), speeds, availability and trackers. Two charts show the leechers in the swarm and your upload speed over the last 24 hours, so you can see when a swarm emptied. A ⛔ / ⚠️ icon appears when something is wrong: a tracker refusing the torrent, nobody downloading it, a crowded swarm, leechers that cannot reach you, a stuck download.
- **Advanced page** (admins): health checks, a button that tests every service key and card, the problems of all torrents, and the panel and qBittorrent journals with filters. The panel journal also notes network status changes and swarms losing most of their leechers.
- **Report**: "Download the report" gives a text (or JSON) file with the system, settings, every torrent with its trackers and problems, and both journals. API keys, tracker addresses, IPs and torrent hashes are removed, so it is safe to attach to a bug report.

## Switching the tracker account

If you move to another account of the same private tracker, you do not need to download again. Save the new key in the service on the Admin page, then open **Advanced → Switch the tracker account**: "Check" shows how many torrents would change, "Switch" replaces the tracker address of each one (the personal key in it) and re-announces, "Undo" puts the old addresses back. The new address is read from one small .torrent file fetched with the new key. The previous addresses are kept in a private file (mode 600) in the config folder, and never appear in the page or in reports. Check your tracker's rules about multiple accounts first.

## Disk use of the history

Everything stays small on its own: traffic is kept per minute for 7 days and per hour after that, swarm snapshots are kept 30 days, the journal file rotates at 512 KB, and Docker logs are capped at 3 × 10 MB.

## Updating

```sh
git pull
docker compose up -d --build
```

Back up `CONFIG_PATH` to keep your accounts, settings and history.

## Security

- The panel speaks plain HTTP. **To reach it from the internet, put it behind a reverse proxy or a tunnel with HTTPS.**
- Only set `TRUSTED_IP_HEADER` if the panel is reachable through that proxy and nothing else.
- The qBittorrent web interface is never exposed outside the container.
- Passwords are hashed (PBKDF2), invitation links are single-use, and failed attempts are rate limited.

Lost the only admin password?

```sh
docker compose exec -u 1000 selfseed python3 /app/app.py reset USERNAME
```

## Development

```sh
for t in tests/test_*.py; do PYTHONPATH=app python3 -B "$t"; done
```

Interface strings are written `{{English text}}` in pages and `t("English text")` in Python. Translations live in [app/i18n.py](app/i18n.py).

## Fair use

Only share files you have the right to share, and follow the laws of your country.

## License

MIT
