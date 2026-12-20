"""Diagnostics: what is wrong with each torrent, health checks, journal and support report.

Nothing here changes anything. Everything that leaves the server (page, export) goes
through redact(), so a report can be shared without keys, addresses or hashes in it.
"""
import os
import re
import threading
import time
from datetime import datetime

from i18n import t

STATE_DIR = os.environ.get("STATE_DIR", "/config/panel")
LOG_FILE = "events.log"
MAX_EVENTS = 1000
MAX_FILE = 512 * 1024

events = []  # newest first: {"time", "level", "msg", "n"}
lock = threading.Lock()


# --- Redaction -----------------------------------------------------------

SECRET_QUERY = re.compile(r"(?i)\b(api_?key|passkey|pass|token|key|auth|secret|password|pid|rsskey)=[^&\s\"']+")
URL = re.compile(r"(?i)\b(https?|udp)://([^/\s\"'?]+)[^\s\"']*")
BEARER = re.compile(r"(?i)\bBearer\s+\S+")
IPV4 = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b")
LONG_HEX = re.compile(r"\b[0-9a-fA-F]{32,}\b")


def redact(text):
    """Removes keys, paths of addresses, IPs and long hashes from a text."""
    text = str(text)
    text = BEARER.sub("Bearer ***", text)
    text = SECRET_QUERY.sub(lambda m: m.group(1) + "=***", text)
    text = URL.sub(lambda m: m.group(1) + "://" + m.group(2) + "/…", text)
    text = IPV4.sub("[ip]", text)
    return LONG_HEX.sub("[hash]", text)


def seconds(ts):
    """qBittorrent versions differ: the log timestamp is in seconds or in milliseconds."""
    return ts / 1000 if ts > 1e11 else ts


# --- Journal -------------------------------------------------------------

def record(level, msg):
    """Adds a line to the journal (memory and file). A repeated line only counts up."""
    msg = redact(msg)
    now = datetime.now()
    with lock:
        if events and events[0]["level"] == level and events[0]["msg"] == msg:
            events[0]["n"] += 1
            events[0]["time"] = now.strftime("%Y-%m-%d %H:%M:%S")
            return
        events.insert(0, {"time": now.strftime("%Y-%m-%d %H:%M:%S"), "level": level, "msg": msg, "n": 1})
        del events[MAX_EVENTS:]
        path = os.path.join(STATE_DIR, LOG_FILE)
        try:
            if os.path.exists(path) and os.path.getsize(path) > MAX_FILE:
                os.replace(path, path + ".1")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"{events[0]['time']}\t{level}\t{msg}\n")
        except OSError:
            pass  # the journal is a help, never a reason to fail


def load_events():
    """Reads the end of the file after a restart."""
    path = os.path.join(STATE_DIR, LOG_FILE)
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()[-300:]
    except OSError:
        return
    with lock:
        events.clear()
        for line in reversed(lines):
            parts = line.split("\t", 2)
            if len(parts) == 3:
                events.append({"time": parts[0], "level": parts[1], "msg": parts[2], "n": 1})


# --- Per torrent ---------------------------------------------------------

TRACKER_STATES = {0: t("disabled"), 1: t("not contacted"), 2: t("working"), 3: t("updating"), 4: t("not working")}
PAUSED = ("pausedUP", "pausedDL", "stoppedUP", "stoppedDL")


def issue(level, text):
    return {"level": level, "text": text}


def torrent_issues(tor, trackers):
    """Problems of one torrent, most serious first. `trackers` come from qBittorrent."""
    found = []
    state = tor.get("state", "")
    done = tor.get("progress", 0) >= 1
    waiting = "quota" in [x.strip() for x in tor.get("tags", "").split(",")]
    swarm_seeds, swarm_leech = tor.get("num_complete", -1), tor.get("num_incomplete", -1)

    if state in ("error", "missingFiles"):
        found.append(issue("error", t("Storage error: files are missing or unreadable.")))
    if waiting:
        found.append(issue("info", t("Waiting for space: the quota is reached.")))
    elif state in PAUSED:
        found.append(issue("warn", t("Paused: nothing is sent or received.")))

    real = [k for k in trackers if str(k.get("url", ""))[:4] in ("http", "udp:")]
    if real and not waiting and state not in PAUSED:
        for k in real:
            if k.get("status") == 4:
                reason = redact(k.get("msg", ""))[:120] or t("no reason given")
                found.append(issue("error", t("Tracker {} refuses it: {}").format(k["host"], reason)))
        if not any(k.get("status") in (2, 3) for k in real) and not any(k.get("status") == 4 for k in real):
            found.append(issue("warn", t("No tracker has been reached yet.")))

    if waiting or state in PAUSED:
        return found

    if done:
        connected = tor.get("num_leechs", 0)
        if swarm_leech == 0:
            found.append(issue("warn", t("Nobody is downloading it right now: there is nothing to send.")))
        elif swarm_leech > 0:
            if swarm_seeds >= 8 * swarm_leech and swarm_seeds >= 8:
                found.append(issue("warn", t("Crowded swarm: {} seeders for {} leechers, your share is small.")
                                   .format(swarm_seeds, swarm_leech)))
            if connected == 0 and tor.get("upspeed", 0) == 0:
                found.append(issue("warn", t("{} leechers exist but none is connected to you: closed port or other seeders are preferred.")
                                   .format(swarm_leech)))
        days = tor.get("seeding_time", 0) / 86400
        if days >= 1 and tor.get("uploaded", 0) / max(tor.get("size", 1), 1) / days < 0.02:
            found.append(issue("warn", t("Very little sent per day since it started seeding.")))
    else:
        if tor.get("num_seeds", 0) == 0 and tor.get("dlspeed", 0) == 0 and state != "metaDL":
            found.append(issue("error", t("No seeder is connected: the download is stuck.")))
        elif state == "stalledDL":
            found.append(issue("warn", t("The download is stalled.")))
        avail = tor.get("availability", -1)
        if 0 <= avail < 1:
            found.append(issue("warn", t("Not enough seeders to finish: only {} % of the file exists in the swarm.")
                               .format(int(avail * 100))))
    order = {"error": 0, "warn": 1, "info": 2}
    return sorted(found, key=lambda i: order[i["level"]])


# --- Health --------------------------------------------------------------

def check(level, title, detail=""):
    return {"level": level, "title": title, "detail": detail}


def health(version, info, prefs, avail_gb, port, limit_up, cards_list, last_error):
    """Global checks. level: ok, info, warn or error."""
    result = []
    if version:
        result.append(check("ok", t("qBittorrent responds"), version))
    else:
        result.append(check("error", t("qBittorrent does not respond")))
        return result
    status = info.get("connection_status", "")
    if status == "connected":
        result.append(check("ok", t("Connected to the network")))
    else:
        result.append(check("error", t("Not connected to the network"), status))
    result.append(check(
        "info", t("Incoming connections: port {}").format(port),
        t("This cannot be tested from inside. Without an open port, only connections that you start work, so you send less. Forward this port on the router if you can.")))
    peers = [name for name, key in (("DHT", "dht"), ("PEX", "pex"), ("LSD", "lsd")) if prefs.get(key)]
    result.append(check("info", t("Peer discovery"), ", ".join(peers) or t("none")))
    if avail_gb < 5:
        result.append(check("warn", t("Almost no disk space left"), "%.1f GB" % avail_gb))
    else:
        result.append(check("ok", t("Disk space"), "%.0f GB" % avail_gb))
    if 0 < limit_up < 125000:
        result.append(check("warn", t("Upload limit is very low right now"), "%.2f Mbit/s" % (limit_up * 8 / 1e6)))
    for card in cards_list:
        if card.get("error"):
            result.append(check("warn", t("Card {}").format(card["title"]), card["error"]))
    if last_error:
        result.append(check("warn", t("Last background error"), redact(last_error)))
    return result


# --- Report --------------------------------------------------------------

def render(report):
    """Plain text version of the report: easy to read and to paste."""
    out = [f"SelfSeed report — {report['generated']}", ""]
    for title, body in report["sections"]:
        out += [f"== {title} ==", body.rstrip(), ""]
    return "\n".join(out)


def lines(items):
    return "\n".join(items) if items else "-"
