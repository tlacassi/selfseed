#!/usr/bin/env python3
"""Small control panel for qBittorrent: speeds, storage, time slots."""
import base64
import json
import os
import platform
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import auth
import cards
import diag
import i18n
import rekey
import services
import stats
import suggest
from i18n import t as tr

QBIT = os.environ.get("QBIT_URL", "http://127.0.0.1:8080")
STATE_DIR = os.environ.get("STATE_DIR", "/config/panel")
DATA_DIR = os.environ.get("DATA_DIR", "/data")
PORT = int(os.environ.get("PORT", "8000"))
BT_PORT = os.environ.get("BT_PORT")
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").rstrip("/")
HERE = os.path.dirname(os.path.abspath(__file__))
GB = 1000**3
TAG = "quota"  # torrents we paused for lack of space

DEFAULTS = {
    "up_mbit": 50.0,        # 0 = unlimited
    "down_mbit": 0.0,
    "max_gb": 400.0,
    "slots": [{"start": "23:00", "end": "07:00", "up_mbit": 0.0, "down_mbit": 0.0}],
    "auto_delete": True,
    "min_seed_days": 10.0,
    "auto_clean": False,     # delete unprofitable ones even when there is room
    "min_ratio_day": 0.02,   # ratio gained per day below which a torrent is unprofitable
    "dead_days": 0.0,        # delete torrents nobody downloaded for this many days (0 = never)
    # Suggestions
    "suggest_minutes": 30.0,  # scan interval, 0 = off
    "budget_gb_day": 20.0,    # what suggestions may cost per day, counted as downloaded
    "min_seeders": 1.0,       # a torrent nobody seeds cannot be finished
    "max_seeders": 0.0,       # 0 = no limit; a low maximum keeps you out of crowded swarms
    "min_leechers": 2.0,
    "max_size_gb": 15.0,
    "min_expected": 1.5,      # expected ratio on the torrent itself
    "ratio_floor": 0.8,       # below this account ratio (read from a card), only freeleech
    "freeleech_all": False,   # the service runs a site-wide freeleech right now
}

lock = threading.Lock()
log = []
last_error = [""]  # latest background failure, shown in the health checks
tracker_cache = {}  # hash -> (time, trackers)
seen = {"network": None, "leech": {}, "since": time.time()}  # to journal what changed


def note(msg):
    log.insert(0, {"t": datetime.now().strftime("%d/%m %H:%M"), "msg": msg})
    del log[50:]
    print(msg, flush=True)
    diag.record("info", msg)


def load(name, default):
    try:
        with open(os.path.join(STATE_DIR, name)) as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def save(name, data):
    path = os.path.join(STATE_DIR, name)
    with open(path + ".tmp", "w") as f:
        json.dump(data, f)
    os.chmod(path + ".tmp", 0o600)
    os.replace(path + ".tmp", path)


def config():
    return {**DEFAULTS, **load("config.json", {})}


# --- qBittorrent ---------------------------------------------------------

def qbit(path, data=None, content_type=None):
    if isinstance(data, dict):
        data = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(QBIT + "/api/v2/" + path, data=data)
    if content_type:
        req.add_header("Content-Type", content_type)
    with urllib.request.urlopen(req, timeout=20) as r:
        body = r.read().decode()
    try:
        return json.loads(body)
    except ValueError:
        return body


def pause_resume(action, hashes):
    """qBittorrent 4.x says pause/resume, 5.x says stop/start."""
    names = ("pause", "stop") if action == "pause" else ("resume", "start")
    for i, name in enumerate(names):
        try:
            qbit("torrents/" + name, {"hashes": hashes})
            return
        except urllib.error.HTTPError as e:
            if e.code != 404 or i:
                raise


def add_torrent(filename, content):
    boundary = secrets.token_hex(16)
    safe = "".join(c for c in filename if c not in '"\r\n') or "file.torrent"
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"torrents\"; filename=\"{safe}\"\r\n"
        "Content-Type: application/x-bittorrent\r\n\r\n"
    ).encode() + content + f"\r\n--{boundary}--\r\n".encode()
    res = qbit("torrents/add", body, "multipart/form-data; boundary=" + boundary)
    if isinstance(res, str) and res.startswith("Fails"):
        raise ValueError(tr("qBittorrent rejected this file (already added or invalid)."))


# --- Rules ---------------------------------------------------------------

def minutes(hhmm):
    h, m = hhmm.split(":")
    h, m = int(h), int(m)
    if not (0 <= h < 24 and 0 <= m < 60):
        raise ValueError(tr("Invalid time:") + " " + hhmm)
    return h * 60 + m


def current_limits(cfg, now=None):
    """First slot containing the current time, else the default limits."""
    now = now or datetime.now()
    cur = now.hour * 60 + now.minute
    for s in cfg["slots"]:
        a, b = minutes(s["start"]), minutes(s["end"])
        inside = a <= cur < b if a < b else (cur >= a or cur < b)
        if inside:
            return s["up_mbit"], s["down_mbit"], f"{s['start']}–{s['end']}"
    return cfg["up_mbit"], cfg["down_mbit"], None


def to_bytes(mbit):
    return int(mbit * 1_000_000 / 8)


def apply_limits(cfg):
    up, down, _ = current_limits(cfg)
    for path, value in (("uploadLimit", to_bytes(up)), ("downloadLimit", to_bytes(down))):
        if int(qbit("transfer/" + path)) != value:
            qbit("transfer/set" + path[0].upper() + path[1:], {"limit": value})


def tags(t):
    return [x.strip() for x in t.get("tags", "").split(",")]


def plan_quota(torrents, cfg):
    """Decides what to delete, pause or resume to stay within the quota.

    "Used" counts the full size of every active torrent, even if not downloaded
    yet, so the quota is never exceeded along the way.
    """
    limit = cfg["max_gb"] * GB
    held = [t for t in torrents if TAG in tags(t)]
    active = [t for t in torrents if TAG not in tags(t)]
    used = sum(t["size"] for t in active) + sum(t.get("completed", 0) for t in held)
    delete, pause, resume = [], [], []

    # How much to free: the overflow, plus room for the oldest waiting torrent.
    waiting = sorted(held, key=lambda t: t["added_on"])
    need = used - limit
    if waiting:
        need = max(need, used + waiting[0]["size"] - waiting[0].get("completed", 0) - limit)

    if need > 0 and cfg["auto_delete"]:
        old = [t for t in active
               if t["progress"] >= 1 and t.get("seeding_time", 0) >= cfg["min_seed_days"] * 86400]
        # Least profitable first: ratio gained per day of seeding.
        old.sort(key=lambda t: t["ratio"] / max(t["seeding_time"], 1))
        freed = 0
        # No point deleting if it still would not fit the waiting torrent.
        if sum(t["size"] for t in old) >= need or used > limit:
            for t in old:
                if freed >= need:
                    break
                delete.append(t)
                freed += t["size"]
        used -= freed

    # Still too full: pause the most recent downloads.
    for t in sorted(active, key=lambda t: t["added_on"], reverse=True):
        if used <= limit:
            break
        if t["progress"] < 1:
            pause.append(t)
            used -= t["size"] - t.get("completed", 0)

    for t in waiting:
        extra = t["size"] - t.get("completed", 0)
        if t not in pause and used + extra <= limit:
            resume.append(t)
            used += extra
    return delete, pause, resume


def ratio_per_day(t):
    return t["uploaded"] / max(t["size"], 1) / max(t["seeding_time"] / 86400, 1)


def unprofitable(torrents, cfg):
    """Finished, seeded long enough (one day minimum) and barely uploading."""
    age = max(cfg["min_seed_days"], 1) * 86400
    old = [t for t in torrents if t["progress"] >= 1 and t.get("seeding_time", 0) >= age
           and ratio_per_day(t) < cfg["min_ratio_day"]]
    return sorted(old, key=ratio_per_day)


def dead(torrents, cfg, now=None):
    """Finished, seeded long enough, and no leecher at all in the swarm for dead_days.

    The history must cover the whole period: no guess without evidence.
    """
    now = now or time.time()
    span = cfg["dead_days"] * 86400
    out = []
    for t in torrents:
        if t["progress"] < 1 or t.get("seeding_time", 0) < max(cfg["min_seed_days"] * 86400, span):
            continue
        rows = stats.swarm_history(t["hash"], hours=cfg["dead_days"] * 24 + 1, now=now)
        if rows and rows[0]["t"] <= now - span + stats.SWARM_STEP and all(r["leech"] == 0 for r in rows):
            out.append(t)
    return out


def remove(t, why):
    qbit("torrents/delete", {"hashes": t["hash"], "deleteFiles": "true"})
    note(f"{why}: {t['name']}")


def enforce_quota(cfg):
    torrents = qbit("torrents/info")
    if cfg["auto_clean"]:
        for t in unprofitable(torrents, cfg):
            remove(t, tr("Deleted, unprofitable"))
        torrents = qbit("torrents/info")
    if cfg["dead_days"] > 0:
        for t in dead(torrents, cfg):
            remove(t, tr("Deleted, nobody downloading for {} days").format(round(cfg["dead_days"], 1)))
        torrents = qbit("torrents/info")
    delete, pause, resume = plan_quota(torrents, cfg)
    for t in delete:
        qbit("torrents/delete", {"hashes": t["hash"], "deleteFiles": "true"})
        note(tr("Deleted to free space:") + " " + t["name"])
    for t in pause:
        qbit("torrents/addTags", {"hashes": t["hash"], "tags": TAG})
        pause_resume("pause", t["hash"])
        note(tr("Paused, quota reached:") + " " + t["name"])
    for t in resume:
        qbit("torrents/removeTags", {"hashes": t["hash"], "tags": TAG})
        pause_resume("resume", t["hash"])
        note(tr("Resumed:") + " " + t["name"])


def service_list():
    return load("services.json", [])


def service(sid):
    for s in service_list():
        if s["id"] == sid:
            return s
    raise ValueError(tr("Unknown service."))


def watch(info, torrents):
    """Snapshots the swarms and writes down what changed: network status, leechers leaving."""
    stats.record_swarm(torrents)
    network = info.get("connection_status")
    if seen["network"] and network != seen["network"]:
        diag.record("warn" if network != "connected" else "info",
                    tr("Network status changed: {} → {}").format(seen["network"], network))
    seen["network"] = network
    # Right after a start qBittorrent shows stale swarm figures: no alert for 10 minutes.
    # Each torrent is compared with what it had up to 30 minutes ago, not 30 seconds ago.
    clock = time.time()
    settling = clock - seen["since"] < 600
    for t in torrents:
        ref, now = seen["leech"].get(t["hash"]), t.get("num_incomplete", -1)
        if now < 0:
            continue
        if ref and not settling and ref[0] - now >= 5 and now <= ref[0] / 2:
            diag.record("warn", tr("Leechers in the swarm fell from {} to {}: {}").format(ref[0], now, t["name"]))
            ref = None
        if settling or not ref or clock - ref[1] >= 1800:
            seen["leech"][t["hash"]] = (now, clock)


def tick():
    with lock:
        info = qbit("transfer/info")
        stats.record(info["up_info_data"], info["dl_info_data"])
        if time.time() - seen.get("compacted", 0) > 3600:
            stats.compact()
            seen["compacted"] = time.time()
        watch(info, qbit("torrents/info"))
        cfg = config()
        apply_limits(cfg)
        enforce_quota(cfg)


def loop():
    port_set = False
    while True:
        try:
            if BT_PORT and not port_set:
                qbit("app/setPreferences", {"json": json.dumps({"listen_port": int(BT_PORT)})})
                port_set = True
            tick()
        except Exception as e:  # qBittorrent may be restarting: try again
            last_error[0] = f"{type(e).__name__}: {e}"
            print("tick:", e, flush=True)
            diag.record("error", "Background task: " + last_error[0])
        else:
            last_error[0] = ""
        time.sleep(30)


# --- Web -----------------------------------------------------------------

def validate(raw):
    def num(v, name):
        v = float(v)
        if not 0 <= v <= 1_000_000:
            raise ValueError(tr("Invalid value:") + " " + name)
        return v

    slots = []
    for s in raw.get("slots", [])[:12]:
        if minutes(s["start"]) == minutes(s["end"]):
            raise ValueError(tr("A slot needs different start and end times."))
        slots.append({"start": s["start"], "end": s["end"],
                      "up_mbit": num(s["up_mbit"], "upload"),
                      "down_mbit": num(s["down_mbit"], "download")})
    cfg = {"up_mbit": num(raw["up_mbit"], "upload"),
           "down_mbit": num(raw["down_mbit"], "download"),
           "max_gb": num(raw["max_gb"], tr("storage")),
           "min_seed_days": num(raw["min_seed_days"], tr("days of seeding")),
           "auto_delete": bool(raw["auto_delete"]),
           "auto_clean": bool(raw["auto_clean"]),
           "min_ratio_day": num(raw["min_ratio_day"], tr("profitability threshold")),
           "dead_days": num(raw["dead_days"], tr("days without leechers")),
           "suggest_minutes": num(raw["suggest_minutes"], tr("scan interval")),
           "budget_gb_day": num(raw["budget_gb_day"], tr("daily budget")),
           "min_seeders": num(raw["min_seeders"], "seeders"),
           "max_seeders": num(raw["max_seeders"], "seeders"),
           "min_leechers": num(raw["min_leechers"], "leechers"),
           "max_size_gb": num(raw["max_size_gb"], tr("maximum size")),
           "min_expected": num(raw["min_expected"], tr("expected ratio")),
           "ratio_floor": num(raw["ratio_floor"], tr("ratio floor")),
           "freeleech_all": bool(raw["freeleech_all"]),
           "slots": slots}
    if cfg["max_seeders"] and cfg["max_seeders"] < max(1, cfg["min_seeders"]):
        raise ValueError(tr("Seeders: the maximum cannot be below the minimum."))
    if 0 < cfg["suggest_minutes"] < 10:
        raise ValueError(tr("Scan at most every 10 minutes, to spare the service."))
    disk = disk_gb()
    if disk and not 1 <= cfg["max_gb"] <= disk:
        raise ValueError(tr("Storage must be between 1 and {} GB.").format(round(disk)))
    return cfg


def disk_gb():
    try:
        s = os.statvfs(DATA_DIR)
        return s.f_blocks * s.f_frsize / GB
    except OSError:
        return 0


def avail_gb():
    """Actual free space on the volume."""
    try:
        s = os.statvfs(DATA_DIR)
        return s.f_bavail * s.f_frsize / GB
    except OSError:
        return 0


def status():
    cfg = config()
    torrents = qbit("torrents/info")
    info = qbit("transfer/info")
    up, down, slot = current_limits(cfg)
    return {
        "config": cfg,
        "now": {"up_mbit": up, "down_mbit": down, "slot": slot,
                "time": datetime.now().strftime("%H:%M"),
                "up_speed": info["up_info_speed"], "down_speed": info["dl_info_speed"],
                "used_gb": sum(t.get("completed", 0) for t in torrents) / GB,
                "disk_gb": disk_gb(), "avail_gb": avail_gb()},
        "torrents": [{k: t.get(k) for k in
                      ("hash", "name", "size", "progress", "ratio", "uploaded", "downloaded",
                       "upspeed", "dlspeed", "seeding_time", "state", "tags", "num_seeds",
                       "num_complete", "num_leechs", "num_incomplete", "availability",
                       "time_active", "last_activity", "added_on", "eta")}
                     for t in sorted(torrents, key=lambda t: -t["added_on"])],
        "log": log,
    }


# --- Diagnostics ---------------------------------------------------------

def trackers_of(h):
    """Trackers of one torrent as qBittorrent sees them, kept 30 s to spare the API."""
    if h in tracker_cache and time.time() - tracker_cache[h][0] < 30:
        return tracker_cache[h][1]
    found = []
    for k in qbit("torrents/trackers?hash=" + h):
        if str(k.get("url", ""))[:4] not in ("http", "udp:"):
            continue  # DHT, PeX and LSD pseudo-trackers
        found.append({"url": k["url"], "host": urllib.parse.urlparse(k["url"]).hostname or "?",
                      "status": k.get("status"), "msg": k.get("msg", ""),
                      "seeds": k.get("num_seeds", -1), "peers": k.get("num_peers", -1),
                      "leechers": k.get("num_leeches", -1)})
    tracker_cache[h] = (time.time(), found)
    return found


def torrent_diag():
    out = []
    for tor in sorted(qbit("torrents/info"), key=lambda x: -x["added_on"]):
        trackers = trackers_of(tor["hash"])
        out.append({
            "hash": tor["hash"],
            "issues": diag.torrent_issues(tor, trackers),
            "trackers": [{"host": k["host"], "status": k["status"],
                          "state": diag.TRACKER_STATES.get(k["status"], tr("unknown")),
                          "msg": diag.redact(k["msg"])[:160], "seeds": k["seeds"],
                          "peers": k["peers"], "leechers": k["leechers"]} for k in trackers]})
    return out


def qbit_log():
    try:
        rows = qbit("log/main?last_known_id=-1")[-150:]
    except (OSError, ValueError):
        return []
    kinds = {1: "info", 2: "info", 4: "warning", 8: "error"}
    return [{"time": datetime.fromtimestamp(diag.seconds(r["timestamp"])).strftime("%Y-%m-%d %H:%M:%S"),
             "level": kinds.get(r["type"], "info"), "msg": diag.redact(r["message"])} for r in rows]


def health_checks():
    slow = [diag.check("warn", tr("{} asked to slow down").format(s["name"]),
                       tr("No request until {}.").format(services.until_text(u)))
            for s in service_list() if (u := services.paused(services.host_of(s)))]
    return slow + base_checks()


def base_checks():
    try:
        version = qbit("app/version")
        info = qbit("transfer/info")
        prefs = qbit("app/preferences")
    except (OSError, ValueError):
        return diag.health(None, {}, {}, 0, BT_PORT, 0, [], last_error[0])
    return diag.health(version, info, prefs, avail_gb(), prefs.get("listen_port"),
                       info.get("up_rate_limit", 0), cards.load(), last_error[0])


def test_services():
    """Asks every service and card for a fresh answer, and keeps the result in the journal."""
    result = []
    for s in service_list():
        try:
            services.check(s)
            result.append({"name": s["name"], "ok": True, "msg": ""})
            diag.record("info", f"Test of {s['name']}: key accepted")
        except ValueError as e:
            result.append({"name": s["name"], "ok": False, "msg": str(e)})
            diag.record("error", f"Test of {s['name']}: {e}")
    cards.cache.clear()
    for c in cards.load():
        result.append({"name": c["title"], "ok": not c.get("error"), "msg": c.get("error", "")})
        diag.record("error" if c.get("error") else "info", f"Test of card {c['title']}: {c.get('error') or 'ok'}")
    return result


def swarm_lines(torrents):
    out = []
    for t in torrents:
        out.append(f"- {t['name']}")
        hourly = {}
        for r in stats.swarm_history(t["hash"]):
            hourly[r["t"] // 3600] = r
        for hour, r in sorted(hourly.items()):
            out.append(f"    {datetime.fromtimestamp(hour * 3600).strftime('%d %H:00')}  leechers {r['leech']}  seeders {r['seeds']}  "
                       f"connected leechers {r['cleech']}  up {r['up']}")
    return out


def report():
    """Everything useful to debug, without keys, addresses or hashes."""
    cfg = config()
    info = qbit("transfer/info")
    prefs = qbit("app/preferences")
    diags = {d["hash"]: d for d in torrent_diag()}
    flags = ("listen_port", "upnp", "dht", "pex", "lsd", "max_connec", "max_connec_per_torrent",
             "max_uploads", "max_uploads_per_torrent", "max_active_uploads", "max_active_torrents",
             "queueing_enabled", "encryption", "anonymous_mode")
    torrents = []
    for tor in sorted(qbit("torrents/info"), key=lambda x: -x["added_on"]):
        d = diags.get(tor["hash"], {"issues": [], "trackers": []})
        torrents.append("\n".join([
            f"- {tor['name']}",
            f"    state={tor['state']} size={tor['size']} progress={tor['progress']:.3f} ratio={tor['ratio']:.2f} "
            f"uploaded={tor['uploaded']} downloaded={tor['downloaded']}",
            f"    swarm: seeders {tor['num_complete']} (connected {tor['num_seeds']}), "
            f"leechers {tor['num_incomplete']} (connected {tor['num_leechs']}), availability {tor['availability']:.2f}",
            f"    speed: up {tor['upspeed']} B/s, down {tor['dlspeed']} B/s, seeding {tor.get('seeding_time', 0) // 3600} h, "
            f"added {datetime.fromtimestamp(tor['added_on']).strftime('%Y-%m-%d %H:%M')}"] + [
            f"    tracker {k['host']}: {k['state']} seeds={k['seeds']} peers={k['peers']} leechers={k['leechers']} {k['msg']}"
            for k in d["trackers"]] + [f"    ! [{i['level']}] {i['text']}" for i in d["issues"]]))
    totals = stats.summary()
    sections = [
        ("System", "\n".join([
            f"python {platform.python_version()} on {platform.platform()}",
            f"qBittorrent {qbit('app/version')}",
            f"language={os.environ.get('UI_LANG', 'en')} tz={os.environ.get('TZ', '')} bt_port={BT_PORT} "
            f"public_url_set={bool(PUBLIC_URL)} trusted_ip_header_set={bool(os.environ.get('TRUSTED_IP_HEADER'))}",
            f"disk: {avail_gb():.1f} GB free of {disk_gb():.1f} GB, torrents use {sum(x.get('completed', 0) for x in qbit('torrents/info')) / GB:.1f} GB"])),
        ("Health checks", diag.lines([f"[{c['level']}] {c['title']} {c['detail']}".strip() for c in health_checks()])),
        ("Settings", json.dumps(cfg, indent=1)),
        ("qBittorrent preferences", json.dumps({k: prefs.get(k) for k in flags}, indent=1)),
        ("Network", json.dumps({k: info.get(k) for k in ("connection_status", "dht_nodes", "up_info_speed",
                                                         "dl_info_speed", "up_rate_limit", "dl_rate_limit")})),
        ("Services (keys are never included)", diag.lines(
            [f"{s['name']}: {diag.redact(s['url'])}, key set: {bool(s.get('key'))}" for s in service_list()])),
        ("Traffic", f"since {datetime.fromtimestamp(totals['since']).strftime('%Y-%m-%d %H:%M')}: "
                    f"sent {totals['all']['up']} B, received {totals['all']['down']} B; "
                    f"today sent {totals['today']['up']} B, received {totals['today']['down']} B"),
        ("Torrents", diag.lines(torrents)),
        ("Swarm history (last 24 h, one line per hour: leechers and seeders in the swarm, connected leechers, upload B/s)",
         diag.lines(swarm_lines(qbit("torrents/info")))),
        ("Panel journal (newest first)", diag.lines(
            [f"{e['time']} [{e['level']}] {e['msg']}" + (f" (x{e['n']})" if e["n"] > 1 else "") for e in diag.events[:300]])),
        ("qBittorrent log (newest last)", diag.lines([f"{e['time']} [{e['level']}] {e['msg']}" for e in qbit_log()])),
    ]
    return {"generated": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "sections": sections}


# --- Switching the tracker account ---------------------------------------

BACKUP = "tracker-backup.json"  # holds the previous addresses (with their keys): 600, never exported


def current_trackers():
    out = {}
    for t in qbit("torrents/info"):
        out[t["hash"]] = [k["url"] for k in qbit("torrents/trackers?hash=" + t["hash"])
                          if str(k.get("url", ""))[:4] in ("http", "udp:")]
    return out


def rekey_plan(service_id):
    """Reads the new announce address from one small .torrent file fetched with the new key."""
    s = service(service_id)
    found = services.find(s)
    if not found:
        raise ValueError(tr("The service lists nothing, so the new address cannot be read."))
    sample = min(found, key=lambda i: i["size"])
    urls = rekey.announce_urls(services.download(s, sample))
    if not urls:
        raise ValueError(tr("The service gave a torrent without tracker address."))
    current = current_trackers()
    changes, already = rekey.plan(current, urls)
    return changes, already, len(current)


def rekey_apply(service_id):
    changes, _, _ = rekey_plan(service_id)  # the slow part (requests to the service) stays outside the lock
    if not changes:
        raise ValueError(tr("Nothing to change: the torrents already use this account."))
    with lock:
        save(BACKUP, changes)
        done = rekey.apply(qbit, changes, urllib.error.HTTPError)
        tracker_cache.clear()
    note(tr("Tracker account switched on {} trackers").format(done))
    return done


def rekey_undo():
    with lock:
        saved = load(BACKUP, [])
        if not saved:
            raise ValueError(tr("There is nothing to undo."))
        done = rekey.apply(qbit, [{"hash": c["hash"], "old": c["new"], "new": c["old"]} for c in saved],
                           urllib.error.HTTPError)
        save(BACKUP, [])
        tracker_cache.clear()
    note(tr("Tracker account switch undone on {} trackers").format(done))
    return done


# --- Suggestions ---------------------------------------------------------

def card_ratio():
    """The account ratio, if a card shows one (first field with the ratio format)."""
    try:
        for c in cards.load():
            for f in c["fields"]:
                if f["format"] == "ratio" and isinstance(f["value"], (int, float)):
                    return f["value"]
    except OSError:
        pass
    return None


def suggestions():
    cfg = config()
    torrents = qbit("torrents/info")
    active = [t for t in torrents if TAG not in tags(t)]
    room = max(0.0, min(cfg["max_gb"] * GB - sum(t["size"] for t in active), avail_gb() * GB))
    budget_left = max(0.0, cfg["budget_gb_day"] * GB - stats.today_down())
    ratio = card_ratio()
    guard = ratio is not None and ratio < cfg["ratio_floor"]
    items = suggest.best(cfg, {t["hash"].lower() for t in torrents}, {t["name"] for t in torrents},
                         set(load("hidden.json", [])), budget_left, room, guard)
    interval = cfg["suggest_minutes"] * 60
    return {"items": items, "last": suggest.state["last"], "running": suggest.state["running"],
            "next": suggest.state["last"] + interval if interval else None,
            "error": suggest.state["error"], "catalogue": len(suggest.catalog),
            "paused": {s["name"]: services.until_text(u) for s in service_list()
                       if (u := services.paused(services.host_of(s)))},
            "budget_left": budget_left, "room": room, "ratio": ratio, "guard": guard,
            "freeleech_all": cfg["freeleech_all"]}


def suggest_scan():
    errors = suggest.scan(service_list())
    for e in errors:
        diag.record("error", "Suggestions: " + e)


def suggest_loop():
    while True:
        try:
            minutes_ = config()["suggest_minutes"]
            if minutes_ and service_list() and time.time() - suggest.state["last"] >= minutes_ * 60:
                suggest_scan()
        except Exception as e:  # never stop the timer
            diag.record("error", f"Suggestions: {type(e).__name__}: {e}")
        time.sleep(60)


def suggest_add(ids):
    """Adds the ticked suggestions, within the daily budget."""
    cfg = config()
    chosen = []
    for full in ids[:20]:
        sid, _, iid = str(full).partition(":")
        chosen.append((service(sid), suggest.find(sid, iid)))
    cost = sum(services.estimate(i, cfg)["cost"] for _, i in chosen)
    if cost > max(0.0, cfg["budget_gb_day"] * GB - stats.today_down()) + 1:
        raise ValueError(tr("This selection is over the daily budget."))
    added = 0
    for s, item in chosen:
        add_torrent("suggested.torrent", services.download(s, item))
        suggest.forget(s["id"], item["id"])
        note(tr("Added from suggestions: {}").format(item["title"]))
        added += 1
        time.sleep(1)
    return added


def valid_hash(value):
    h = str(value)
    if len(h) not in (40, 64) or any(c not in "0123456789abcdef" for c in h):
        raise ValueError(tr("Invalid identifier."))
    return h


HTML = "text/html; charset=utf-8"
# What a member may do. Everything else is admin only.
MEMBER_GET = {"/api/me", "/api/status", "/api/stats", "/api/services", "/api/finds", "/api/files",
              "/api/suggest", "/api/suggest/count"}
MEMBER_POST = {"/api/add", "/api/pick", "/api/password", "/api/logout", "/api/suggest/add"}
PAGES = {"/": ("admin.html", HTML), "/account": ("account.html", HTML), "/torrents": ("torrents.html", HTML),
         "/storage": ("storage.html", HTML), "/advanced": ("advanced.html", HTML),
         "/style.css": ("style.css", "text/css; charset=utf-8"),
         "/common.js": ("common.js", "text/javascript; charset=utf-8")}


class Handler(BaseHTTPRequestHandler):
    timeout = 30

    def log_message(self, *args):
        pass

    def send(self, code, body, ctype="application/json", cookie=None, filename=None):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        if cookie is not None:
            value, age = cookie
            secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
            self.send_header("Set-Cookie",
                             f"session={value}; Path=/; HttpOnly; SameSite=Strict; Max-Age={age}{secure}")
        self.end_headers()
        self.wfile.write(data)

    def token(self):
        for part in self.headers.get("Cookie", "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == "session":
                return value
        return ""

    def client(self):
        # Behind a proxy, TRUSTED_IP_HEADER names the header carrying the real address.
        header = os.environ.get("TRUSTED_IP_HEADER")
        return (header and self.headers.get(header)) or self.client_address[0]

    def body(self, limit):
        n = int(self.headers.get("Content-Length", 0))
        if not 0 <= n <= limit:
            raise ValueError(tr("Request too large."))
        data = json.loads(self.rfile.read(n) or b"{}")
        if not isinstance(data, dict):
            raise ValueError(tr("Invalid request."))
        return data

    def page(self, name, cookie=None, ctype=HTML):
        with open(os.path.join(HERE, name), "rb") as f:
            self.send(200, i18n.render(f.read().decode()).encode(), ctype, cookie)

    def user(self):
        return auth.session_user(self.token())

    def do_GET(self):
        url = self.path.split("?")[0]
        if url == "/favicon.svg":
            return self.page("favicon.svg", ctype="image/svg+xml")
        if url == "/invite" or (url == "/" and not auth.has_account()):
            return self.page("setup.html")
        who = self.user()
        if not who:
            return self.page("login.html") if url == "/" else self.send(401, {"error": tr("Please sign in again.")})
        name, role = who
        if url in PAGES:
            # Every visit pushes back the session expiry.
            auth.renew(self.token())
            page, ctype = PAGES[url]
            return self.page(page, (self.token(), auth.SESSION_DAYS * 86400), ctype)
        if role != "admin" and url not in MEMBER_GET:
            return self.send(403, {"error": tr("Admins only.")})
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query, keep_blank_values=True)
        try:
            if url == "/api/me":
                return self.send(200, {"user": name, "role": role})
            if url == "/api/users":
                return self.send(200, {
                    "users": [{"name": n, "role": u["role"]} for n, u in auth.users().items()],
                    "links": [{"id": k[:12], "role": v["role"], "user": v["user"],
                               "expires": v["expires"]} for k, v in auth.links().items()]})
            if url == "/api/status":
                return self.send(200, status())
            if url == "/api/stats":
                return self.send(200, stats.summary())
            if url == "/api/services":
                return self.send(200, [services.public(s) for s in service_list()])
            if url == "/api/cards":
                return self.send(200, cards.load())
            if url == "/api/diag":
                return self.send(200, {"health": health_checks(), "events": diag.events[:300], "qbit": qbit_log()[::-1]})
            if url == "/api/rekey":
                changes, already, total = rekey_plan(query.get("service", [""])[0])
                return self.send(200, {**rekey.summary(changes, already, total), "undo": bool(load(BACKUP, []))})
            if url == "/api/suggest":
                return self.send(200, suggestions())
            if url == "/api/suggest/count":
                return self.send(200, {"good": sum(1 for i in suggestions()["items"] if i["good"])})
            if url == "/api/swarm":
                return self.send(200, stats.swarm_history(valid_hash(query.get("hash", [""])[0])))
            if url == "/api/diag/torrents":
                return self.send(200, torrent_diag())
            if url == "/api/report":
                data = report()
                stamp = datetime.now().strftime("%Y%m%d-%H%M")
                diag.record("info", "Report exported")
                if query.get("format", [""])[0] == "json":
                    return self.send(200, json.dumps(dict(data, sections=dict(data["sections"])), indent=1).encode(),
                                     "application/json", filename=f"selfseed-report-{stamp}.json")
                return self.send(200, diag.render(data).encode(), "text/plain; charset=utf-8",
                                 filename=f"selfseed-report-{stamp}.txt")
            if url == "/api/cleanup":
                cfg = config()
                return self.send(200, [{"hash": t["hash"], "name": t["name"], "size": t["size"],
                                        "per_day": round(ratio_per_day(t), 3)}
                                       for t in unprofitable(qbit("torrents/info"), cfg)])
            if url == "/api/files":
                h = valid_hash(query.get("hash", [""])[0])
                return self.send(200, [{"name": f["name"], "size": f["size"]}
                                       for f in qbit("torrents/files?hash=" + h)])
            if url == "/api/finds":
                chosen = service(query.get("service", [""])[0])
                found = services.find(chosen, force="force" in query)
                # Older torrents already found by the suggestion scans join in, at no extra request.
                known = {i["id"] for i in found}
                found = found + [i for i in list(suggest.catalog.values())
                                 if i["service"] == chosen["id"] and i["id"] not in known]
                mode = query.get("sort", ["best"])[0]
                return self.send(200, {"scanned": len(found),
                                       "items": services.rank(found, mode, config()["max_gb"] * GB, config())})
        except ValueError as e:
            return self.send(400, {"error": str(e)})
        except OSError:
            return self.send(502, {"error": tr("qBittorrent is not responding.")})
        self.send(404, {"error": tr("Not found")})

    def do_POST(self):
        # Reject requests sent by another site (CSRF).
        origin = self.headers.get("Origin")
        if (origin and urllib.parse.urlparse(origin).netloc != self.headers.get("Host")) \
                or self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            return self.send(403, {"error": tr("Request refused")})
        try:
            if self.path in ("/api/register", "/api/login", "/api/link"):
                data = self.body(4000)
                token, user, password = (str(data.get(k, "")) for k in ("token", "user", "password"))
                if self.path == "/api/link":
                    link = auth.link_info(self.client(), token)
                    return self.send(200, {"user": link["user"], "role": link["role"]})
                if self.path == "/api/register":
                    session = auth.register(self.client(), token, user, password)
                else:
                    session = auth.login(self.client(), user, password)
                return self.send(200, {"ok": True}, cookie=(session, auth.SESSION_DAYS * 86400))
            who = self.user()
            if not who:
                return self.send(401, {"error": tr("Please sign in again.")})
            name, role = who
            if role != "admin" and self.path not in MEMBER_POST:
                return self.send(403, {"error": tr("Admins only.")})
            data = self.body(15_000_000)
            if self.path == "/api/logout":
                auth.close_session(self.token())
                return self.send(200, {"ok": True}, cookie=("", 0))
            if self.path == "/api/password":
                auth.change_password(self.client(), name, str(data.get("current", "")),
                                     str(data.get("new", "")), self.token())
                return self.send(200, {"ok": True})
            if self.path == "/api/invite":
                return self.send(200, {"token": auth.new_link(str(data.get("role", "member"))),
                                       "base": PUBLIC_URL})
            if self.path == "/api/reset":
                return self.send(200, {"token": auth.new_link(user=str(data.get("user", ""))),
                                       "base": PUBLIC_URL})
            if self.path == "/api/link/revoke":
                auth.revoke_link(str(data.get("id", "")) or "-")
                return self.send(200, {"ok": True})
            if self.path == "/api/user/delete":
                auth.delete_user(name, str(data.get("user", "")))
                return self.send(200, {"ok": True})
            if self.path == "/api/rekey":
                return self.send(200, {"done": rekey_apply(str(data.get("service", "")))})
            if self.path == "/api/rekey/undo":
                return self.send(200, {"done": rekey_undo()})
            if self.path == "/api/suggest/add":
                return self.send(200, {"added": suggest_add(list(data.get("ids", [])))})
            if self.path == "/api/suggest/scan":
                if not suggest.state["running"]:
                    threading.Thread(target=suggest_scan, daemon=True).start()
                return self.send(200, {"ok": True})
            if self.path == "/api/suggest/hide":
                with lock:
                    hidden = load("hidden.json", [])
                    save("hidden.json", (hidden + [str(data.get("id", ""))])[-2000:])
                return self.send(200, {"ok": True})
            if self.path == "/api/diag/test":
                return self.send(200, test_services())
            if self.path == "/api/card/token":
                cards.set_token(str(data.get("id", "")), str(data.get("token", "")))
                return self.send(200, {"ok": True})
            if self.path == "/api/config":
                with lock:
                    cfg = validate({**config(), **data})
                    save("config.json", cfg)
            elif self.path == "/api/add":
                add_torrent(data["name"], base64.b64decode(data["content"]))
                note(tr("Added:") + " " + data["name"])
                time.sleep(1)
            elif self.path == "/api/service":
                with lock:
                    existing = service_list()
                    old = next((s for s in existing if s["id"] == data.get("id")), None)
                    new = services.clean(data, old)
                    save("services.json", [new if s is old else s for s in existing] if old else existing + [new])
            elif self.path == "/api/service/delete":
                with lock:
                    save("services.json", [s for s in service_list() if s["id"] != data["id"]])
            elif self.path == "/api/pick":
                chosen = service(str(data["service"]))
                title, content = services.torrent(chosen, str(data["id"]))
                add_torrent("picked.torrent", content)
                note(tr("Added from {}: {}").format(chosen["name"], title))
                time.sleep(1)
            elif self.path == "/api/cleanup":
                # Only what was shown on screen and is still unprofitable.
                wanted = set(data["hashes"])
                with lock:
                    for t in unprofitable(qbit("torrents/info"), config()):
                        if t["hash"] in wanted:
                            remove(t, tr("Cleanup"))
            elif self.path == "/api/delete":
                h = valid_hash(data["hash"])
                qbit("torrents/delete", {"hashes": h, "deleteFiles": "true"})
                note(tr("Torrent deleted manually"))
            else:
                return self.send(404, {"error": tr("Not found")})
            tick()
            self.send(200, {"ok": True})
        except PermissionError as e:
            self.send(403, {"error": str(e)})
        except (ValueError, KeyError, TypeError) as e:
            self.send(400, {"error": str(e)})
        except OSError:
            self.send(502, {"error": tr("qBittorrent is not responding.")})


def setup_link(token):
    base = PUBLIC_URL or f"http://<server-address>:{os.environ.get('HTTP_PORT', PORT)}"
    return f"{base}/invite#{token}"


if __name__ == "__main__":
    os.makedirs(STATE_DIR, exist_ok=True)
    if sys.argv[1:] == ["invite"]:
        print(setup_link(auth.new_link("admin")))
    elif sys.argv[1:2] == ["reset"] and len(sys.argv) == 3:
        print(setup_link(auth.new_link(user=sys.argv[2])))
    else:
        if not auth.has_account():
            print(tr("Create the admin account (link valid 24 h):"), setup_link(auth.new_link()), flush=True)
        diag.load_events()
        diag.record("info", "SelfSeed started")
        threading.Thread(target=loop, daemon=True).start()
        threading.Thread(target=suggest_loop, daemon=True).start()
        ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
