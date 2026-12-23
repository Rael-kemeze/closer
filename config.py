"""
config.py - Configuration centrale de CLOSER AI.

Tout se règle dans le fichier .env (voir .env.example) :
- connexion Supabase
- IA : clé API, adresse et modèle (changeables sans toucher au code)
- sécurité : clé secrète des sessions, ouverture des inscriptions
"""
import os
import secrets
from pathlib import Path

from dotenv import load_dotenv

ENV_PATH = Path(__file__).resolve().parent / ".env"
load_dotenv(ENV_PATH)


def _ensure_env_value(name, value_factory):
    """Garantit qu'une valeur existe dans .env (la crée si besoin) : le pont WhatsApp la lit aussi."""
    val = os.getenv(name, "").strip()
    if val:
        return val
    val = value_factory()
    os.environ[name] = val
    try:
        lines = ENV_PATH.read_text(encoding="utf-8").splitlines() if ENV_PATH.exists() else []
        lines = [l for l in lines if not l.strip().startswith(name + "=")] + [f"{name}={val}"]
        ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError:
        pass
    return val


def _secret_key():
    """
    Clé secrète qui protège les sessions (cookies de connexion).
    Si elle est absente, trop courte, copiée d'une clé Supabase ou si c'est le texte d'exemple,
    on en génère une solide et on l'écrit dans .env : rien à faire pour l'utilisateur.
    """
    key = os.getenv("SECRET_KEY", "").strip()
    weak = len(key) < 32 or key.startswith(("sb_", "eyJ")) or "mets-une" in key or key == "change-moi-en-production"
    if not weak:
        return key
    key = secrets.token_hex(32)
    os.environ["SECRET_KEY"] = key  # le processus de rechargement de Flask hérite de cette valeur
    try:
        lines = ENV_PATH.read_text(encoding="utf-8").splitlines() if ENV_PATH.exists() else []
        out, done = [], False
        for line in lines:
            if line.strip().startswith("SECRET_KEY="):
                if not done:
                    out.append(f"SECRET_KEY={key}")
                    done = True
            else:
                out.append(line)
        if not done:
            out.insert(0, f"SECRET_KEY={key}")
        ENV_PATH.write_text("\n".join(out) + "\n", encoding="utf-8")
    except OSError:
        pass  # pas grave : la clé reste valable tant que l'application tourne
    return key


BRIDGE_TOKEN = _ensure_env_value("BRIDGE_TOKEN", lambda: secrets.token_hex(24))  # secret commun Flask <-> pont WhatsApp


class Config:
    SECRET_KEY = _secret_key()
    MAX_CONTENT_LENGTH = 9 * 1024 * 1024  # taille maximum d'un envoi (photo)

    # ALLOW_SIGNUP=1 : inscriptions toujours ouvertes. Sinon (0) : fermées, sauf les places que le
    # propriétaire ouvre depuis la page "Inscriptions" (voir services/signup.py).
    ALLOW_SIGNUP = os.getenv("ALLOW_SIGNUP", "0") == "1"

    # Cookies de session
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"                                   # protège contre les faux formulaires d'autres sites
    SESSION_COOKIE_SECURE = os.getenv("COOKIE_SECURE", "0") == "1"    # mets 1 en production (https)
    PERMANENT_SESSION_LIFETIME = 60 * 60 * 24 * 7                     # connexion gardée 7 jours

    # --- Supabase ---
    SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip()
    # Clé secrète (service_role) : utilisée côté serveur uniquement (ne jamais l'exposer au navigateur)
    SUPABASE_KEY = (os.getenv("SUPABASE_SERVICE_KEY") or os.getenv("SUPABASE_KEY", "")).strip()
    # Clé publique (anon / publishable) : utilisée pour Supabase Auth (connexion / inscription)
    SUPABASE_ANON_KEY = os.getenv("SUPABASE_ANON_KEY", "").strip()

    # --- WhatsApp (phase 2) ---
    WHATSAPP_PROVIDER = os.getenv("WHATSAPP_PROVIDER", "simulator")  # simulator | meta | bridge


def groq_settings():
    """
    Lit les réglages de l'IA à chaque appel : pour changer la clé ou le modèle,
    il suffit de modifier .env puis de relancer l'application.
    Marche avec GROQ ou tout fournisseur "compatible OpenAI" (Gemini, Cerebras, OpenRouter...).
    Les noms LLM_* sont prioritaires ; les anciens noms GROQ_* continuent de marcher.
    """
    def pick(*names, default=""):
        for n in names:
            v = os.getenv(n, "").strip()
            if v:
                return v
        return default

    return {
        "api_key": pick("LLM_API_KEY", "GROQ_API_KEY"),
        "model": pick("LLM_MODEL", "GROQ_MODEL", default="openai/gpt-oss-120b"),
        "url": pick("LLM_API_URL", "GROQ_API_URL", default="https://api.groq.com/openai/v1/chat/completions"),
        "timeout": int(pick("LLM_TIMEOUT", "GROQ_TIMEOUT", default="30")),
        # 1 = demande une réponse JSON stricte ; si le fournisseur refuse, on réessaie sans
        "json_mode": pick("LLM_JSON_MODE", default="1") == "1",
    }


def vision_settings():
    """
    Réglages du modèle qui REGARDE les images envoyées par les prospects.
    Par défaut : même clé et même fournisseur que l'IA de texte.
    Pour changer : VISION_MODEL / VISION_API_KEY / VISION_API_URL dans .env.
    """
    s = groq_settings()
    url = os.getenv("VISION_API_URL", "").strip() or s["url"]
    key = os.getenv("VISION_API_KEY", "").strip() or s["api_key"]
    model = os.getenv("VISION_MODEL", "").strip()
    if not model:
        # Le modèle de texte par défaut de GROQ ne voit pas les images : on prend un modèle "vision".
        model = "qwen/qwen3.8-27b" if "groq.com" in url else s["model"]
    return {"api_key": key, "url": url, "model": model, "timeout": 45,
            "enabled": os.getenv("VISION_ENABLED", "1") == "1"}


BASE_DIR = Path(__file__).resolve().parent
PRODUCT_UPLOAD_DIR = BASE_DIR / "static" / "uploads" / "products"   # photos des produits (publiques)
CHAT_UPLOAD_DIR = BASE_DIR / "uploads" / "chat"                      # photos des prospects (privées)
MAX_IMAGE_MB = 5

_client = None


def _check_supabase_key(key, name):
    # Une vraie clé ne contient jamais d'accents ni d'espaces : sinon c'est le texte d'exemple
    if not key.isascii() or " " in key:
        raise RuntimeError(f"{name} dans .env n'est pas une vraie clé (texte d'exemple). "
                           "Copie-la depuis Supabase > Project Settings > API.")


def get_supabase():
    """Client Supabase unique (clé secrète) pour lire / écrire dans les tables."""
    global _client
    if _client is None:
        from supabase import create_client

        if not Config.SUPABASE_URL or not Config.SUPABASE_KEY:
            raise RuntimeError("Supabase n'est pas configuré. Remplis SUPABASE_URL et SUPABASE_SERVICE_KEY dans .env")
        _check_supabase_key(Config.SUPABASE_KEY, "SUPABASE_SERVICE_KEY")
        _client = create_client(Config.SUPABASE_URL, Config.SUPABASE_KEY)
    return _client


def get_auth_client():
    """Client Supabase séparé pour l'authentification (évite de mélanger les sessions)."""
    from supabase import create_client

    key = Config.SUPABASE_ANON_KEY or Config.SUPABASE_KEY
    if not Config.SUPABASE_URL or not key:
        raise RuntimeError("Supabase n'est pas configuré. Remplis SUPABASE_URL et SUPABASE_ANON_KEY dans .env")
    _check_supabase_key(key, "SUPABASE_ANON_KEY")
    return create_client(Config.SUPABASE_URL, key)
