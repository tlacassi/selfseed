"""Comptes, liens à usage unique, sessions et anti-force brute."""
import hashlib
import hmac
import json
import os
import secrets
import threading
import time

STATE_DIR = os.environ.get("STATE_DIR", "/config/panel")
MIN_PASSWORD = 6
LINK_HOURS = 24
SESSION_DAYS = 180
WINDOW = 900            # secondes
MAX_PER_IP = 5          # échecs par adresse et par fenêtre
MAX_TOTAL = 100         # échecs toutes adresses confondues
ROLES = ("admin", "member")
lock = threading.RLock()
failures = []           # (heure, adresse)


def load(name, default=None):
    try:
        with open(os.path.join(STATE_DIR, name)) as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def save(name, data):
    path = os.path.join(STATE_DIR, name)
    with open(os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(data, f)
    os.replace(path + ".tmp", path)


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def stretch(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600_000).hex()


def secret_record(password):
    if not MIN_PASSWORD <= len(password) <= 200:
        raise ValueError(f"Mot de passe : {MIN_PASSWORD} caractères minimum.")
    salt = secrets.token_hex(16)
    return {"salt": salt, "hash": stretch(password, salt)}


def users():
    found = load("users.json")
    if found is None:  # ancienne version : un seul compte
        old = load("account.json")
        found = {old["user"]: {"salt": old["salt"], "hash": old["hash"], "role": "admin"}} if old else {}
        if found:
            save("users.json", found)
    return found


def has_account():
    return bool(users())


# --- anti-force brute ------------------------------------------------------

def attempt(ip, check, message):
    """Vérifie un secret en comptant les échecs. Un seul essai à la fois."""
    with lock:
        cutoff = time.time() - WINDOW
        failures[:] = [f for f in failures if f[0] > cutoff]
        if len(failures) >= MAX_TOTAL or sum(f[1] == ip for f in failures) >= MAX_PER_IP:
            raise PermissionError("Trop d'essais. Réessaie dans 15 minutes.")
        result = check()
        if not result:
            failures.append((time.time(), ip))
            time.sleep(1)
            raise PermissionError(message)
        return result


# --- liens à usage unique --------------------------------------------------

def links():
    return {k: v for k, v in load("links.json", {}).items() if v["expires"] > time.time()}


def new_link(role="member", user=None):
    """Invitation, ou nouveau mot de passe si user est donné. Seule l'empreinte est stockée."""
    with lock:
        if user is not None and user not in users():
            raise ValueError("Utilisateur inconnu.")
        if role not in ROLES:
            raise ValueError("Rôle inconnu.")
        if not has_account():
            role = "admin"  # le tout premier compte administre
        token = secrets.token_urlsafe(32)
        save("links.json", {**links(), digest(token): {
            "role": role, "user": user, "expires": time.time() + LINK_HOURS * 3600}})
        return token


def revoke_link(link_id):
    with lock:
        save("links.json", {k: v for k, v in links().items() if not k.startswith(link_id)})


def link_info(ip, token):
    return attempt(ip, lambda: links().get(digest(token)), "Lien invalide, expiré ou déjà utilisé.")


def register(ip, token, name, password):
    with lock:
        link = link_info(ip, token)
        accounts = users()
        record = secret_record(password)
        if link["user"]:  # nouveau mot de passe
            name = link["user"]
            if name not in accounts:
                raise ValueError("Ce compte n'existe plus.")
            accounts[name].update(record)
            drop_sessions(name)
        else:
            name = name.strip()
            if not 1 <= len(name) <= 32:
                raise ValueError("Nom d'utilisateur : 1 à 32 caractères.")
            if name.lower() in (n.lower() for n in accounts):
                raise ValueError("Ce nom est déjà pris.")
            accounts[name] = {**record, "role": link["role"]}
        save("users.json", accounts)
        save("links.json", {k: v for k, v in links().items() if k != digest(token)})
        return open_session(name)


# --- connexion et comptes --------------------------------------------------

def check_password(name, password):
    account = users().get(name)
    if len(password) > 200:
        return False
    # Même calcul pour un nom inconnu : le temps de réponse ne le trahit pas.
    computed = stretch(password, account["salt"] if account else "00" * 16)
    return bool(account) and hmac.compare_digest(computed, account["hash"])


def login(ip, name, password):
    name = name.strip()
    attempt(ip, lambda: check_password(name, password), "Identifiants incorrects.")
    return open_session(name)


def change_password(ip, name, current, new, token):
    with lock:
        attempt(ip, lambda: check_password(name, current), "Mot de passe actuel incorrect.")
        accounts = users()
        accounts[name].update(secret_record(new))
        save("users.json", accounts)
        drop_sessions(name, keep=digest(token))


def delete_user(admin, name):
    with lock:
        accounts = users()
        if name == admin:
            raise ValueError("Tu ne peux pas supprimer ton propre compte.")
        if accounts.pop(name, None) is None:
            raise ValueError("Utilisateur inconnu.")
        save("users.json", accounts)
        save("links.json", {k: v for k, v in links().items() if v["user"] != name})
        drop_sessions(name)


# --- sessions --------------------------------------------------------------

def sessions():
    return {k: v for k, v in load("sessions.json", {}).items()
            if isinstance(v, dict) and v["expires"] > time.time()}


def open_session(name):
    token = secrets.token_urlsafe(32)
    with lock:
        save("sessions.json", {**sessions(), digest(token): {
            "user": name, "expires": time.time() + SESSION_DAYS * 86400}})
    return token


def session_user(token):
    """(nom, rôle) de la personne connectée, sinon None."""
    session = sessions().get(digest(token)) if token else None
    account = users().get(session["user"]) if session else None
    return (session["user"], account["role"]) if account else None


def renew(token):
    with lock:
        current = sessions()
        if digest(token) in current:
            current[digest(token)]["expires"] = time.time() + SESSION_DAYS * 86400
            save("sessions.json", current)


def drop_sessions(name, keep=None):
    save("sessions.json", {k: v for k, v in sessions().items() if v["user"] != name or k == keep})


def close_session(token):
    with lock:
        save("sessions.json", {k: v for k, v in sessions().items() if k != digest(token)})
