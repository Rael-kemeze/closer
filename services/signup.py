"""
services/signup.py - Qui a le droit de créer un compte ?

Par défaut les inscriptions sont FERMÉES. Le propriétaire (OWNER_EMAIL) peut, depuis la page
"Inscriptions" du menu, autoriser N nouvelles personnes. Chaque inscription réussie retire une
place : quand il n'y en a plus, la porte se referme toute seule.

ALLOW_SIGNUP=1 dans .env = inscriptions toujours ouvertes (mode commercial, plus tard).
Le nombre de places est gardé dans la table app_settings de Supabase (si STORAGE_BACKEND=supabase,
pour survivre aux redémarrages de l'hébergeur), sinon dans le fichier signup_state.json.
"""
import json
import os
import tempfile
import threading
from pathlib import Path

from config import Config

STATE_PATH = Path(os.getenv("SIGNUP_STATE_FILE") or Path(__file__).resolve().parent.parent / "signup_state.json")
_lock = threading.Lock()


def _clamp(n):
    return max(0, min(int(n), 50))


def _use_db():
    return os.getenv("STORAGE_BACKEND", "local").strip().lower() == "supabase"


def _table():
    from config import get_supabase
    return get_supabase().table("app_settings")


def _read():
    if _use_db():
        try:
            rows = _table().select("value").eq("key", "signup_slots").execute().data
            return _clamp(rows[0]["value"]) if rows else 0
        except Exception:
            pass  # table absente ou base injoignable : on lit le fichier (par défaut 0 = fermé)
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        return _clamp(data.get("slots", 0))
    except (OSError, ValueError, TypeError, AttributeError):
        return 0


def _write(n):
    n = _clamp(n)
    if _use_db():
        try:
            t = _table()
            if t.select("key").eq("key", "signup_slots").execute().data:
                t.update({"value": str(n)}).eq("key", "signup_slots").execute()
            else:
                t.insert({"key": "signup_slots", "value": str(n)}).execute()
            return n
        except Exception:
            pass
    fd, tmp = tempfile.mkstemp(dir=str(STATE_PATH.parent), prefix=".signup_")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"slots": n}, f)
    os.replace(tmp, STATE_PATH)
    return n


def always_open():
    return bool(Config.ALLOW_SIGNUP)


def slots():
    with _lock:
        return _read()


def is_open():
    return always_open() or slots() > 0


def add_slot(n=1):
    with _lock:
        return _write(_read() + n)


def close():
    with _lock:
        return _write(0)


def use_slot():
    """Appelé après une inscription réussie : retire une place (sauf si toujours ouvert)."""
    if always_open():
        return
    with _lock:
        n = _read()
        if n > 0:
            _write(n - 1)


def is_owner(email):
    owner = (os.getenv("OWNER_EMAIL") or "").strip().lower()
    return bool(owner) and (email or "").strip().lower() == owner
