"""Compte unique, lien d'inscription à usage unique, sessions et anti-force brute."""
import hashlib
import hmac
import json
import os
import secrets
import threading
import time

STATE_DIR = os.environ.get("STATE_DIR", "/var/lib/seedbox")
LINK_HOURS = 24
SESSION_DAYS = 180
WINDOW = 900            # secondes
MAX_PER_IP = 5          # échecs par adresse et par fenêtre
MAX_TOTAL = 100         # échecs toutes adresses confondues
lock = threading.Lock()
failures = []           # (heure, adresse)
session_lock = threading.Lock()


def path(name):
    return os.path.join(STATE_DIR, name)


def load(name):
    try:
        with open(path(name)) as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def save(name, data):
    with open(os.open(path(name + ".tmp"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(data, f)
    os.replace(path(name + ".tmp"), path(name))


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def stretch(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600_000).hex()


def has_account():
    return load("account.json") is not None


def new_link():
    """Jeton d'inscription. Seule son empreinte est gardée sur le disque."""
    if has_account():
        raise ValueError("Un compte existe déjà.")
    token = secrets.token_urlsafe(32)
    save("setup.json", {"hash": digest(token), "expires": time.time() + LINK_HOURS * 3600})
    return token


def blocked(ip):
    cutoff = time.time() - WINDOW
    failures[:] = [f for f in failures if f[0] > cutoff]
    return len(failures) >= MAX_TOTAL or sum(f[1] == ip for f in failures) >= MAX_PER_IP


def attempt(ip, check):
    """Vérifie un secret en comptant les échecs. Un seul essai à la fois."""
    with lock:
        if blocked(ip):
            raise PermissionError("Trop d'essais. Réessaie dans 15 minutes.")
        ok = check()
        if not ok:
            failures.append((time.time(), ip))
            time.sleep(1)
        return ok


def create_account(ip, token, user, password):
    user = user.strip()
    if not 1 <= len(user) <= 64:
        raise ValueError("Choisis un nom d'utilisateur.")
    if not 12 <= len(password) <= 200:
        raise ValueError("Mot de passe : 12 caractères minimum.")

    def check():
        link = load("setup.json")
        if has_account() or not link or time.time() > link["expires"] \
                or not hmac.compare_digest(digest(token), link["hash"]):
            return False
        salt = secrets.token_hex(16)
        save("account.json", {"user": user, "salt": salt, "hash": stretch(password, salt)})
        os.remove(path("setup.json"))
        return True

    if not attempt(ip, check):
        raise PermissionError("Lien invalide, expiré ou déjà utilisé.")
    return open_session()


def login(ip, user, password):
    def check():
        account = load("account.json")
        if not account or len(password) > 200:
            return False
        good_password = hmac.compare_digest(stretch(password, account["salt"]), account["hash"])
        good_user = hmac.compare_digest(user.strip().encode(), account["user"].encode())
        return good_password and good_user

    if not attempt(ip, check):
        raise PermissionError("Identifiants incorrects.")
    return open_session()


def read_sessions():
    """Empreinte du jeton -> expiration, sans les périmées."""
    return {k: v for k, v in (load("sessions.json") or {}).items() if v > time.time()}


def renew(token):
    with session_lock:
        sessions = read_sessions()
        sessions[digest(token)] = time.time() + SESSION_DAYS * 86400
        save("sessions.json", sessions)


def open_session():
    token = secrets.token_urlsafe(32)
    renew(token)
    return token


def valid_session(token):
    return bool(token) and digest(token) in read_sessions()


def close_session(token):
    with session_lock:
        sessions = read_sessions()
        sessions.pop(digest(token), None)
        save("sessions.json", sessions)
