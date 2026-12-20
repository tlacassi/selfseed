"""Services de recherche Torznab. N'ajoute jamais rien tout seul."""
import hashlib
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

PAGES = 10  # de 100 résultats : le classement porte sur les 1000 derniers ajouts
cache = {}  # (service, clé) -> (heure, résultats)


def fetch(url, host):
    """Ne contacte que l'hôte du service, en https. L'adresse n'apparaît jamais dans les erreurs."""
    parts = urllib.parse.urlparse(url)
    if parts.scheme != "https" or parts.hostname != host:
        raise ValueError("Adresse inattendue, rien n'a été téléchargé.")
    req = urllib.request.Request(url, headers={"User-Agent": "seedbox-panel/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read(10_000_000)
    except OSError as e:
        raise ValueError(f"{host} ne répond pas ({getattr(e, 'code', 'réseau')}).") from None


def host_of(service):
    return urllib.parse.urlparse(service["url"]).hostname


def clean(raw, old=None):
    """Valide un service saisi dans la page. Une clé laissée vide garde l'ancienne."""
    old = old or {}
    name = str(raw.get("name", "")).strip()
    url = str(raw.get("url", "")).strip()
    parts = urllib.parse.urlparse(url)
    if not 1 <= len(name) <= 40:
        raise ValueError("Donne un nom au service.")
    if parts.scheme != "https" or not parts.hostname or len(url) > 300:
        raise ValueError("L'adresse Torznab doit commencer par https://")
    # Une ancienne clé n'est jamais envoyée à une nouvelle adresse.
    keep = old if old and host_of(old) == parts.hostname else {}
    service = {"id": old.get("id") or re.sub(r"[^a-z0-9]", "", name.lower())[:12] + hashlib.sha256(
        f"{name}{time.time()}".encode()).hexdigest()[:4], "name": name, "url": url}
    service["key"] = str(raw.get("key", "")).strip() or keep.get("key", "")
    if len(service["key"]) > 200:
        raise ValueError("Clé trop longue.")
    if not service["key"]:
        raise ValueError("La clé API est obligatoire.")
    return service


def public(service):
    """Ce que la page a le droit de voir : jamais les clés."""
    return {"id": service["id"], "name": service["name"], "url": service["url"]}


def parse_xml(body):
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        raise ValueError("Réponse illisible.") from None
    if root.tag == "error":
        raise ValueError("Le service répond : " + root.get("description", "erreur"))
    return root


def parse_items(body):
    items = []
    for item in parse_xml(body).iter("item"):
        attrs = {}
        for e in item:
            if e.tag.endswith("}attr"):
                attrs.setdefault(e.get("name"), []).append(e.get("value"))
        enclosure = item.find("enclosure")
        url = enclosure.get("url") if enclosure is not None else item.findtext("link")
        if not url:
            continue
        first = lambda name, default="0": attrs.get(name, [default])[0] or default
        seeders = int(first("seeders"))
        items.append({
            "id": hashlib.sha256(url.encode()).hexdigest()[:16],
            "title": item.findtext("title", "?"),
            "size": int(item.findtext("size") or first("size")),
            "seeders": seeders,
            "leechers": max(int(first("peers")) - seeders, 0) if "peers" in attrs else int(first("leechers")),
            "freeleech": float(first("downloadvolumefactor", "1")),  # 0 = gratuit
            "bonus": float(first("uploadvolumefactor", "1")),
            "url": url,
        })
    return items


def find(service, force=False):
    tag = (service["id"], service["url"], service["key"])
    if not force and tag in cache and time.time() - cache[tag][0] < 900:
        return cache[tag][1]
    found = {}
    joiner = "&" if "?" in service["url"] else "?"
    for page in range(PAGES):
        query = urllib.parse.urlencode({"t": "search", "limit": 100, "offset": page * 100, "apikey": service["key"]})
        results = parse_items(fetch(service["url"] + joiner + query, host_of(service)))
        new = [i for i in results if i["id"] not in found]
        found.update((i["id"], i) for i in new)
        # Les nouveaux ajouts décalent les pages : quelques doublons n'arrêtent pas la lecture.
        if len(results) < 100 or not new:
            break
    items = list(found.values())
    cache[tag] = (time.time(), items)
    return items


def score(i):
    """Ratio espéré : leechers à servir par seeder (moi compris).

    Sous 10 leechers, le chiffre est moins fiable, on le rabaisse. Un freeleech
    ne compte pas en téléchargement et un bonus d'envoi compte plusieurs fois.
    """
    sure = min(i["leechers"], 10) / 10
    volume = min(i["size"] / 1000**3, 20) ** 0.5  # plus gros = plus à envoyer, sans excès
    return i["leechers"] / (i["seeders"] + 1) * sure * volume * i["bonus"] / max(i["freeleech"], 0.2)


def rank(items, mode, max_bytes):
    if mode == "popular":
        ordered = sorted(items, key=lambda i: (-(i["seeders"] + i["leechers"]), -i["leechers"]))
    else:
        useful = [i for i in items if i["leechers"] >= 2 and 500_000_000 <= i["size"] <= max_bytes]
        ordered = sorted(useful, key=lambda i: (-score(i), -i["leechers"]))
    return [{**{k: v for k, v in i.items() if k != "url"},
             "per_seeder": round(i["leechers"] / (i["seeders"] + 1), 1)} for i in ordered[:50]]


def torrent(service, item_id):
    for item in find(service):
        if item["id"] == item_id:
            url = item["url"]
            if "apikey=" not in url:
                url += ("&" if "?" in url else "?") + urllib.parse.urlencode({"apikey": service["key"]})
            body = fetch(url, host_of(service))
            if not body.startswith(b"d"):
                raise ValueError("Le service n'a pas renvoyé un fichier torrent.")
            return item["title"], body
    raise ValueError("Ce résultat n'est plus dans la liste, actualise.")
