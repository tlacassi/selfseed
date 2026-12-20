"""Torznab search services. Never adds anything on its own."""
import email.utils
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
        try:
            pub = email.utils.parsedate_to_datetime(item.findtext("pubDate") or "").timestamp()
        except (TypeError, ValueError):
            pub = None
        items.append({
            "id": hashlib.sha256(url.encode()).hexdigest()[:16],
            "title": item.findtext("title", "?"),
            "size": int(item.findtext("size") or first("size")),
            "seeders": seeders,
            "leechers": max(int(first("peers")) - seeders, 0) if "peers" in attrs else int(first("leechers")),
            "freeleech": float(first("downloadvolumefactor", "1")),  # 0 = free
            "bonus": float(first("uploadvolumefactor", "1")),
            "pub": pub,
            "infohash": first("infohash", "").lower(),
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


def page(service, offset):
    """One page of 100 results, `offset` results back in time."""
    joiner = "&" if "?" in service["url"] else "?"
    query = urllib.parse.urlencode({"t": "search", "limit": 100, "offset": offset, "apikey": service["key"]})
    return parse_items(fetch(service["url"] + joiner + query, host_of(service)))


GB = 1000**3
RULES = {"min_leechers": 2, "max_size_gb": 15.0, "min_expected": 1.5, "freeleech_all": False}


def estimate(i, rules=RULES, now=None):
    """What taking this torrent should bring, in bytes.

    gain: what you can expect to send. Each leecher downloads the file once and
    shares it among the seeders plus you, so your share is leechers / (seeders + 1),
    capped at 3 copies. Recent torrents still attract leechers, so they get a bonus.
    cost: what counts as downloaded on your account (0 when freeleech).
    """
    size, leech, seed = i["size"], i["leechers"], i["seeders"]
    factor = 0.0 if rules.get("freeleech_all") else max(i.get("freeleech", 1.0), 0.0)
    age = None if not i.get("pub") else max(0.0, ((now or time.time()) - i["pub"]) / 3600)
    share = min(leech / (seed + 1), 3.0)
    if age is not None and age < 6:
        share *= 1.3
    gain = size * share * max(i.get("bonus", 1.0), 0.0)
    cost = size * factor
    kinds = []
    if factor == 0:
        kinds.append("freeleech")
    elif factor < 1:
        kinds.append("half")
    if age is not None and age < 24:
        kinds.append("new")
    if age is not None and age >= 72 and seed <= 3 and leech >= 1:
        kinds.append("rare")
    return {"gain": gain, "cost": cost, "expected": round(gain / cost, 2) if cost else None,
            "age_h": None if age is None else round(age, 1), "kinds": kinds,
            # Ranked by what it should add to your account: sent minus counted as downloaded.
            # The filters already demand a good expected ratio, so big losers never get here.
            "score": gain - cost}


def worth_it(i, est, rules, room):
    """Filters: someone to download from, enough demand, a sensible size, a good expected ratio."""
    return (i["seeders"] >= 1 and i["leechers"] >= rules["min_leechers"]
            and 300_000_000 <= i["size"] <= min(rules["max_size_gb"] * GB, room)
            and (est["expected"] is None or est["expected"] >= rules["min_expected"]))


def rank(items, mode, max_bytes, rules=None, now=None):
    rules = {**RULES, **(rules or {})}
    if mode == "popular":
        ordered = [(i, estimate(i, rules, now)) for i in
                   sorted(items, key=lambda i: (-(i["seeders"] + i["leechers"]), -i["leechers"]))]
    else:
        scored = [(i, estimate(i, rules, now)) for i in items]
        ordered = sorted([x for x in scored if worth_it(x[0], x[1], rules, max_bytes)], key=lambda x: -x[1]["score"])
    return [public_item(i, est) for i, est in ordered[:50]]


def public_item(i, est):
    """What the page may see: never the download address."""
    return {**{k: v for k, v in i.items() if k not in ("url", "infohash")},
            **{k: v for k, v in est.items() if k != "score"},
            "per_seeder": round(i["leechers"] / (i["seeders"] + 1), 1)}


def download(service, item):
    url = item["url"]
    if "apikey=" not in url:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode({"apikey": service["key"]})
    body = fetch(url, host_of(service))
    if not body.startswith(b"d"):
        raise ValueError(t("The service did not return a torrent file."))
    return body


def torrent(service, item_id):
    for item in find(service):
        if item["id"] == item_id:
            return item["title"], download(service, item)
    raise ValueError(t("This result is no longer listed, please refresh."))
