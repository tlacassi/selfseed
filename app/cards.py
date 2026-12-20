"""Custom cards: JSON files that show figures from any https JSON API.

Drop a file in the cards folder (CONFIG_PATH/cards). It survives updates, and no
code is run from it: it only says which address to read and what to display.
"""
import glob
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from i18n import t

CARDS_DIR = os.environ.get("CARDS_DIR", "/config/cards")
FORMATS = ("bytes", "number", "text", "ratio")
TTL = 300  # seconds, so APIs are not hammered
cache = {}  # (url, token) -> (time, data)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """The token must never follow a redirect to another address."""
    def redirect_request(self, *args):
        return None


def fetch(url, token):
    if urllib.parse.urlparse(url).scheme != "https":
        raise ValueError(t("The card address must start with https://"))
    headers = {"User-Agent": "selfseed-card/1.0", "Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        with urllib.request.build_opener(NoRedirect).open(urllib.request.Request(url, headers=headers), timeout=15) as r:
            return json.loads(r.read(1_000_000))
    except urllib.error.HTTPError as e:
        try:
            why = str(json.loads(e.read(4000)).get("message", ""))[:120]
        except (OSError, ValueError, AttributeError):
            why = ""
        raise ValueError(t("The card service answered HTTP {}: {}").format(e.code, why).rstrip(": ")) from None
    except (OSError, ValueError):
        raise ValueError(t("The card service is not responding or did not return JSON.")) from None


def pick(data, path):
    """"a.b.0.c" -> data["a"]["b"][0]["c"], or None."""
    for key in path.strip().split("."):
        try:
            data = data[int(key)] if isinstance(data, list) else data[key]
        except (KeyError, IndexError, TypeError, ValueError):
            return None
    return data if isinstance(data, (str, int, float)) else None


def value_of(data, field):
    path = str(field["value"])
    if field.get("format") == "ratio" and " / " in path:
        top, bottom = (pick(data, p) for p in path.split(" / ", 1))
        numbers = isinstance(top, (int, float)) and isinstance(bottom, (int, float))
        return round(top / bottom, 3) if numbers and bottom else None
    return pick(data, path)


def show(card):
    """What the browser gets: titles and values, never the address or the token."""
    url, token = str(card["url"]), str(card.get("token", ""))
    tag = (url, token)
    if tag not in cache or time.time() - cache[tag][0] >= TTL:
        cache[tag] = (time.time(), fetch(url, token))
    return [{"label": str(f["label"]), "value": value_of(cache[tag][1], f),
             "format": f.get("format") if f.get("format") in FORMATS else "text",
             "storage": bool(f.get("storage"))} for f in card["fields"]]


def load():
    result = []
    for path in sorted(glob.glob(os.path.join(CARDS_DIR, "*.json"))):
        title = os.path.basename(path)
        try:
            with open(path, encoding="utf-8") as f:
                card = json.load(f)
            title = str(card["title"])
            result.append({"id": os.path.basename(path), "title": title, "fields": show(card)})
        except (KeyError, TypeError, AttributeError):
            result.append({"id": os.path.basename(path), "title": title, "error": t("Invalid card file."), "fields": []})
        except (OSError, ValueError) as e:
            message = t("Invalid card file.") if isinstance(e, json.JSONDecodeError) else str(e)
            result.append({"id": os.path.basename(path), "title": title, "error": message, "fields": []})
    return result


def set_token(card_id, token):
    """Replaces the key of one card, from the page. The address cannot be changed this way."""
    token = token.strip()
    if not 1 <= len(token) <= 500 or any(c.isspace() for c in token):
        raise ValueError(t("Invalid key."))
    for path in glob.glob(os.path.join(CARDS_DIR, "*.json")):
        if os.path.basename(path) == card_id:
            with open(path, encoding="utf-8") as f:
                card = json.load(f)
            card["token"] = token
            with open(os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
                json.dump(card, f, ensure_ascii=False, indent=2)
            os.replace(path + ".tmp", path)
            return
    raise ValueError(t("Unknown card."))
