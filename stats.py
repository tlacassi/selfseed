"""Historique des octets envoyés et reçus, minute par minute (SQLite)."""
import os
import sqlite3
import time
from datetime import datetime, timedelta

STATE_DIR = os.environ.get("STATE_DIR", "/var/lib/seedbox")


def connect():
    db = sqlite3.connect(os.path.join(STATE_DIR, "stats.db"), timeout=10)
    db.execute("CREATE TABLE IF NOT EXISTS samples (t INTEGER PRIMARY KEY, up INTEGER, down INTEGER)")
    db.execute("CREATE TABLE IF NOT EXISTS counters (name TEXT PRIMARY KEY, value INTEGER)")
    return db


def record(up_total, down_total, now=None):
    """Reçoit les compteurs de session de qBittorrent et stocke la différence."""
    minute = int(now or time.time()) // 60 * 60
    db = connect()
    with db:
        last = dict(db.execute("SELECT name, value FROM counters"))
        delta = []
        for name, total in (("up", up_total), ("down", down_total)):
            before = last.get(name, 0)
            # Un compteur qui recule signifie que qBittorrent a redémarré.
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
                        lambda i: f"{i} h"),
        "all": period(0, days, lambda t: (datetime.fromtimestamp(t).date() - first_day).days,
                      lambda i: (first_day + timedelta(days=i)).strftime("%d.%m")),
    }
    # Le total depuis le début compte aussi les jours plus vieux que le graphique.
    result["all"]["up"] = sum(r[1] for r in rows)
    result["all"]["down"] = sum(r[2] for r in rows)
    return result
