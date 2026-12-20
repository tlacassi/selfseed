"""Minute-by-minute history of uploaded and downloaded bytes (SQLite)."""
import os
import sqlite3
import time
from datetime import datetime, timedelta

STATE_DIR = os.environ.get("STATE_DIR", "/config/panel")


def connect():
    db = sqlite3.connect(os.path.join(STATE_DIR, "stats.db"), timeout=10)
    db.execute("CREATE TABLE IF NOT EXISTS samples (t INTEGER PRIMARY KEY, up INTEGER, down INTEGER)")
    db.execute("CREATE TABLE IF NOT EXISTS counters (name TEXT PRIMARY KEY, value INTEGER)")
    db.execute("CREATE TABLE IF NOT EXISTS swarm (t INTEGER, hash TEXT, seeds INTEGER, leech INTEGER, "
               "cseeds INTEGER, cleech INTEGER, up INTEGER, down INTEGER, PRIMARY KEY (t, hash))")
    return db


def record(up_total, down_total, now=None):
    """Takes qBittorrent session counters and stores the difference."""
    minute = int(now or time.time()) // 60 * 60
    db = connect()
    with db:
        last = dict(db.execute("SELECT name, value FROM counters"))
        delta = []
        for name, total in (("up", up_total), ("down", down_total)):
            before = last.get(name, 0)
            # A counter going backwards means qBittorrent restarted.
            delta.append(total - before if total >= before else total)
            db.execute("INSERT OR REPLACE INTO counters VALUES (?, ?)", (name, total))
        db.execute("INSERT INTO samples VALUES (?, ?, ?) ON CONFLICT(t) DO UPDATE "
                   "SET up = up + excluded.up, down = down + excluded.down", (minute, *delta))
    db.close()


def summary(now=None):
    now = now or time.time()
    db = connect()
    rows = db.execute("SELECT t, up, down FROM samples ORDER BY t").fetchall()
    db.close()
    midnight = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0)
    first_minute = int(now) // 60 * 60 - 59 * 60

    def period(start, slots, slot_of, label_of):
        series = [{"label": label_of(i), "up": 0, "down": 0} for i in range(slots)]
        for t, up, down in rows:
            if t >= start:
                i = slot_of(t)
                if 0 <= i < slots:
                    series[i]["up"] += up
                    series[i]["down"] += down
        return {"up": sum(s["up"] for s in series), "down": sum(s["down"] for s in series), "series": series}

    since = rows[0][0] if rows else int(now)
    first_day = max(datetime.fromtimestamp(since).date(), midnight.date() - timedelta(days=59))
    days = (midnight.date() - first_day).days + 1
    result = {
        "since": since,
        "hour": period(first_minute, 60, lambda t: (t - first_minute) // 60,
                       lambda i: datetime.fromtimestamp(first_minute + i * 60).strftime("%H:%M")),
        "today": period(midnight.timestamp(), 24, lambda t: datetime.fromtimestamp(t).hour,
                        lambda i: f"{i}:00"),
        "all": period(0, days, lambda t: (datetime.fromtimestamp(t).date() - first_day).days,
                      lambda i: (first_day + timedelta(days=i)).strftime("%d/%m")),
    }
    # The all-time total also counts days older than the chart.
    result["all"]["up"] = sum(r[1] for r in rows)
    result["all"]["down"] = sum(r[2] for r in rows)
    return result


SWARM_STEP = 300          # one snapshot every 5 minutes
SWARM_DAYS = 30


def record_swarm(torrents, now=None):
    """Keeps how crowded each torrent was: seeders and leechers (swarm, then connected) and speeds."""
    now = int(now or time.time())
    bucket = now // SWARM_STEP * SWARM_STEP
    db = connect()
    with db:
        db.executemany("INSERT OR REPLACE INTO swarm VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
            (bucket, t["hash"], t.get("num_complete", -1), t.get("num_incomplete", -1), t.get("num_seeds", 0),
             t.get("num_leechs", 0), t.get("upspeed", 0), t.get("dlspeed", 0)) for t in torrents])
        db.execute("DELETE FROM swarm WHERE t < ?", (now - SWARM_DAYS * 86400,))
    db.close()


def swarm_history(hash, hours=24, now=None):
    now = int(now or time.time())
    db = connect()
    rows = db.execute("SELECT t, seeds, leech, cseeds, cleech, up, down FROM swarm WHERE hash = ? AND t >= ? ORDER BY t",
                      (hash, now - hours * 3600)).fetchall()
    db.close()
    return [dict(zip(("t", "seeds", "leech", "cseeds", "cleech", "up", "down"), r)) for r in rows]


def today_down(now=None):
    """Bytes received since midnight: what the daily budget is counted against."""
    now = now or time.time()
    midnight = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    db = connect()
    total = db.execute("SELECT COALESCE(SUM(down), 0) FROM samples WHERE t >= ?", (midnight,)).fetchone()[0]
    db.close()
    return total


KEEP_MINUTES_DAYS = 7


def compact(now=None):
    """Minutes older than a week become hours: the history stays small for years."""
    cutoff = int(now or time.time()) // 3600 * 3600 - KEEP_MINUTES_DAYS * 86400
    db = connect()
    with db:
        rows = db.execute("SELECT t / 3600 * 3600, SUM(up), SUM(down) FROM samples WHERE t < ? GROUP BY 1",
                          (cutoff,)).fetchall()
        db.execute("DELETE FROM samples WHERE t < ?", (cutoff,))
        db.executemany("INSERT INTO samples VALUES (?, ?, ?)", rows)
    db.close()
