"""Suggestions: the services are scanned on a timer and the best torrents are proposed.

Nothing is ever added from here: a person reads the list, ticks and adds.
Each scan reads the newest results plus a few older pages, going further back
every time, so older torrents with few seeders are found too.
"""
import threading
import time

import services

DEEP_PAGES = 5      # older pages read per scan
MAX_DEPTH = 500     # pages back (about 50 000 results) before starting again from the newest
KEEP_HOURS = 72     # a torrent not seen again for this long leaves the catalogue
SHOWN = 30

lock = threading.Lock()
catalog = {}        # (service id, item id) -> item, with "service" and "seen"
cursor = {}         # service id -> next older page to read
state = {"last": 0, "error": "", "running": False}


def keep(item):
    """Only torrents someone can be downloaded from and someone wants stay in the catalogue."""
    return item["seeders"] >= 1 and item["leechers"] >= 1


def scan(service_list, now=None):
    now = now or time.time()
    errors = []
    state["running"] = True
    try:
        for s in service_list:
            try:
                found = list(services.find(s, force=True))
                page = cursor.get(s["id"], services.PAGES)
                for _ in range(DEEP_PAGES):
                    got = services.page(s, page * 100)
                    found += got
                    page += 1
                    if len(got) < 100 or page >= MAX_DEPTH:
                        page = services.PAGES
                        break
                cursor[s["id"]] = page
            except ValueError as e:
                errors.append(f"{s['name']}: {e}")
                continue
            with lock:
                for i in found:
                    key = (s["id"], i["id"])
                    if keep(i):
                        catalog[key] = {**i, "service": s["id"], "seen": now}
                    else:
                        catalog.pop(key, None)
        with lock:
            for key in [k for k, v in catalog.items() if now - v["seen"] > KEEP_HOURS * 3600]:
                del catalog[key]
        state.update(last=now, error="; ".join(errors))
    finally:
        state["running"] = False
    return errors


def best(rules, owned_hashes, owned_names, hidden, budget_left, room, guard, now=None):
    """The list shown to the user, best first.

    guard: the account ratio is below the floor, so only freeleech is proposed.
    """
    now = now or time.time()
    with lock:
        items = list(catalog.values())
    picked = []
    for i in items:
        if (i["infohash"] and i["infohash"] in owned_hashes) or i["title"] in owned_names \
                or f"{i['service']}:{i['id']}" in hidden:
            continue
        est = services.estimate(i, rules, now)
        if not services.worth_it(i, est, rules, room):
            continue
        if est["cost"] > budget_left or (guard and est["cost"] > 0):
            continue
        picked.append((est["score"], i, est))
    picked.sort(key=lambda x: -x[0])
    return [{**services.public_item(i, est), "service": i["service"], "seen": i["seen"],
             "good": est["expected"] is None or est["expected"] >= 3}
            for _, i, est in picked[:SHOWN]]


def find(service_id, item_id):
    with lock:
        item = catalog.get((service_id, item_id))
    if not item:
        raise ValueError(services.t("This result is no longer listed, please refresh."))
    return item


def forget(service_id, item_id):
    with lock:
        catalog.pop((service_id, item_id), None)
