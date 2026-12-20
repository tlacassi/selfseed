"""Torznab search services. Never adds anything on its own."""
import hashlib
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from i18n import t

PAGES = 10  # of 100 results: ranking covers the latest 1000 uploads
cache = {}  # (service, key) -> (time, results)


def fetch(url, host):
    """Only contacts the service host, over https. The URL never shows up in errors."""
    parts = urllib.parse.urlparse(url)
    if parts.scheme != "https" or parts.hostname != host:
        raise ValueError(t("Unexpected address, nothing was downloaded."))
    req = urllib.request.Request(url, headers={"User-Agent": "seedbox-panel/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.read(10_000_000)
    except urllib.error.HTTPError as e:
        body = e.read(10_000)
        if body.lstrip().startswith((b"<?xml", b"<error")):
            return body  # Torznab explains itself in XML, e.g. an invalid key
        raise ValueError(t("{} is not responding ({}).").format(host, e.code)) from None
    except OSError as e:
        raise ValueError(t("{} is not responding ({}).").format(host, getattr(e, "code", "network"))) from None


def host_of(service):
    return urllib.parse.urlparse(service["url"]).hostname


def clean(raw, old=None):
    """Validates a service typed in the page. An empty key keeps the old one."""
    old = old or {}
    name = str(raw.get("name", "")).strip()
    url = str(raw.get("url", "")).strip()
    parts = urllib.parse.urlparse(url)
    if not 1 <= len(name) <= 40:
        raise ValueError(t("Give the service a name."))
    if parts.scheme != "https" or not parts.hostname or len(url) > 300:
        raise ValueError(t("The Torznab address must start with https://"))
    # An old key is never sent to a new address.
    keep = old if old and host_of(old) == parts.hostname else {}
    service = {"id": old.get("id") or re.sub(r"[^a-z0-9]", "", name.lower())[:12] + hashlib.sha256(
        f"{name}{time.time()}".encode()).hexdigest()[:4], "name": name, "url": url}
    service["key"] = str(raw.get("key", "")).strip() or keep.get("key", "")
    if len(service["key"]) > 200:
        raise ValueError(t("Key too long."))
    if not service["key"]:
        raise ValueError(t("The API key is required."))
    return service


def public(service):
    """What the page may see: never the keys."""
    return {"id": service["id"], "name": service["name"], "url": service["url"]}


def parse_xml(body):
    page = t("This address returns a web page, not a Torznab feed. It usually ends with /api or /api/torznab.")
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        if body.lstrip()[:200].lower().startswith((b"<!doctype html", b"<html")):
            raise ValueError(page) from None
        raise ValueError(t("Unreadable response.")) from None
    if root.tag.lower().endswith("html"):
        raise ValueError(page)
    if root.tag == "error":
        raise ValueError(t("The service says:") + " " + root.get("description", "error"))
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
            "freeleech": float(first("downloadvolumefactor", "1")),  # 0 = free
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
        # New uploads shift the pages, so a few duplicates do not stop the reading.
        if len(results) < 100 or not new:
            break
    items = list(found.values())
    cache[tag] = (time.time(), items)
    return items


def check(service):
    """One small search, to know whether the key is still accepted."""
    joiner = "&" if "?" in service["url"] else "?"
    query = urllib.parse.urlencode({"t": "search", "limit": 1, "apikey": service["key"]})
    parse_items(fetch(service["url"] + joiner + query, host_of(service)))


def score(i):
    """Expected ratio: leechers to serve per seeder (you included).

    Below 10 leechers the figure is less reliable, so it is discounted. Freeleech
    does not count as download and an upload bonus counts several times.
    """
    sure = min(i["leechers"], 10) / 10
    volume = min(i["size"] / 1000**3, 20) ** 0.5  # bigger = more to upload, within reason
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
                raise ValueError(t("The service did not return a torrent file."))
            return item["title"], body
    raise ValueError(t("This result is no longer listed, please refresh."))
