"""Switch the account used to announce existing torrents, without downloading anything again.

On a private tracker, the announce address of a torrent carries a personal key. The data
and the torrent identity stay the same, so moving to another account only means replacing
that address on each torrent. The new address is read from one small .torrent file fetched
with the new account's key.
"""
import urllib.parse


def bdecode(data, i=0):
    """Minimal bencode reader: returns (value, next position)."""
    c = data[i:i + 1]
    if c == b"i":
        j = data.index(b"e", i)
        return int(data[i + 1:j]), j + 1
    if c in (b"l", b"d"):
        i += 1
        items = []
        while data[i:i + 1] != b"e":
            value, i = bdecode(data, i)
            items.append(value)
        if c == b"l":
            return items, i + 1
        return dict(zip(items[::2], items[1::2])), i + 1
    if c.isdigit():
        j = data.index(b":", i)
        n = int(data[i:j])
        return data[j + 1:j + 1 + n], j + 1 + n
    raise ValueError("not a torrent file")


def announce_urls(torrent):
    """All tracker addresses written in a .torrent file."""
    try:
        meta, _ = bdecode(torrent)
    except (ValueError, IndexError, TypeError):
        raise ValueError("not a torrent file") from None
    if not isinstance(meta, dict):
        raise ValueError("not a torrent file")
    urls = []
    if isinstance(meta.get(b"announce"), bytes):
        urls.append(meta[b"announce"].decode("utf-8", "replace"))
    for tier in meta.get(b"announce-list", []) if isinstance(meta.get(b"announce-list"), list) else []:
        for url in tier if isinstance(tier, list) else []:
            if isinstance(url, bytes):
                urls.append(url.decode("utf-8", "replace"))
    return list(dict.fromkeys(u for u in urls if u[:4] in ("http", "udp:")))


def shape(url):
    p = urllib.parse.urlparse(url)
    return p.scheme, len([s for s in p.path.split("/") if s])


def plan(current, new_urls):
    """What to change. current: {torrent hash: [its tracker addresses]}.

    Only trackers on a host found in the new file are touched. Within a host, the new
    address with the same layout (scheme, path depth) is used.
    """
    by_host = {}
    for url in new_urls:
        by_host.setdefault(urllib.parse.urlparse(url).hostname, []).append(url)
    changes, already = [], set()
    for h, urls in current.items():
        for url in urls:
            options = by_host.get(urllib.parse.urlparse(url).hostname)
            if not options:
                continue
            if url in options:
                already.add(h)
                continue
            same = [o for o in options if shape(o) == shape(url)]
            changes.append({"hash": h, "old": url, "new": (same or options)[0]})
    return changes, already - {c["hash"] for c in changes}


def summary(changes, already, total):
    hosts = {}
    for c in changes:
        host = urllib.parse.urlparse(c["old"]).hostname
        hosts[host] = hosts.get(host, 0) + 1
    return {"torrents": len({c["hash"] for c in changes}), "trackers": len(changes), "hosts": hosts,
            "already": len(already), "total": total}


def apply(qbit_call, changes, error_type):
    """Edits the addresses. If the new one is already there, the old one is simply removed."""
    done = 0
    for c in changes:
        try:
            qbit_call("torrents/editTracker", {"hash": c["hash"], "origUrl": c["old"], "newUrl": c["new"]})
        except error_type as e:
            if getattr(e, "code", None) != 409:
                raise
            qbit_call("torrents/removeTrackers", {"hash": c["hash"], "urls": c["old"]})
        done += 1
    hashes = sorted({c["hash"] for c in changes})
    if hashes:
        qbit_call("torrents/reannounce", {"hashes": "|".join(hashes)})
    return done
