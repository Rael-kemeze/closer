"""utils.py - Petites fonctions utilitaires partagées."""
import os
import re
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
except ImportError:  # très vieux Python
    ZoneInfo = None

STATUSES = ["Nouveau", "En négociation", "Gagné", "Perdu", "À relancer"]
TONES = ["Poli", "Direct", "Amical", "Professionnel"]
BONUS_TYPES = ["Payant", "Offert", "Réduction"]


def fcfa(value):
    """Formate un nombre en FCFA : 90000 -> '90 000 FCFA'."""
    try:
        n = int(round(float(value or 0)))
    except (TypeError, ValueError):
        n = 0
    return f"{n:,}".replace(",", " ") + " FCFA"


def to_int(value, default=0):
    try:
        return int(float(str(value).replace(" ", "").replace(",", ".")))
    except (TypeError, ValueError):
        return default


def to_float(value, default=0.0):
    try:
        return float(str(value).replace(" ", "").replace(" ", "").replace(",", "."))
    except (TypeError, ValueError):
        return default


SOURCES = {"direct": "Direct", "facebook_ad": "Pub Facebook", "instagram_ad": "Pub Instagram"}
CATEGORIES = {"business": "Business", "personnel": "Personnel"}


# ------------------------------------------------------------ Heure locale
def local_tz():
    """Fuseau horaire du vendeur (TIMEZONE dans .env, par défaut Cameroun)."""
    name = os.getenv("TIMEZONE", "Africa/Douala").strip() or "Africa/Douala"
    if ZoneInfo:
        try:
            return ZoneInfo(name)
        except Exception:
            pass
    return timezone(timedelta(hours=1))


def now_local():
    return datetime.now(local_tz())


def parse_ts(value):
    """Lit une date ISO de Supabase et renvoie un datetime avec fuseau (ou None)."""
    if not value:
        return None
    s = str(value).strip().replace("Z", "+00:00")
    m = re.match(r"^(.*?T\d{2}:\d{2}:\d{2})(\.\d+)?(.*)$", s)
    if m:  # Python < 3.11 veut exactement 6 chiffres de fraction
        frac = (m.group(2) or "")[1:7].ljust(6, "0") if m.group(2) else ""
        s = m.group(1) + ("." + frac if frac else "") + m.group(3)
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


LANGUAGES = ("Français", "English", "Automatique")
_EN_WORDS = {"the", "is", "are", "you", "your", "how", "much", "what", "price", "do", "have", "i", "want", "need", "please",
             "hello", "hi", "hey", "good", "morning", "evening", "afternoon", "thanks", "thank", "available", "buy", "send",
             "can", "this", "that", "with", "for", "me", "it", "in", "stock", "delivery", "where", "and", "my", "pay", "payment"}
_FR_WORDS = {"le", "la", "les", "est", "vous", "tu", "combien", "prix", "je", "veux", "voudrais", "bonjour", "bonsoir", "merci",
             "disponible", "acheter", "envoyer", "pour", "avec", "un", "une", "des", "du", "et", "mon", "ma", "où", "livraison",
             "salut", "svp", "s'il", "ça", "cest", "c'est", "quel", "quelle", "avez", "as", "ce", "cette"}


def guess_lang(text):
    """'en', 'fr' ou None (on ne sait pas) d'après quelques mots courants."""
    words = re.findall(r"[a-zàâçéèêëîïôûùüœ']+", (text or "").lower())
    en = sum(w in _EN_WORDS for w in words)
    fr = sum(w in _FR_WORDS for w in words)
    if en > fr:
        return "en"
    if fr > en:
        return "fr"
    return None


def resolve_lang(setting, text="", history=None):
    """Langue de la réponse : 'fr' ou 'en'. Réglage Automatique = la langue du client (par défaut français)."""
    s = (setting or "").strip().lower()
    if s.startswith("en"):
        return "en"
    if s.startswith("fr"):
        return "fr"
    g = guess_lang(text)
    if g:
        return g
    for m in reversed(history or []):
        if m.get("sender") == "prospect":
            g = guess_lang(m.get("content"))
            if g:
                return g
    return "fr"


def greeting_word(dt=None, lang="fr"):
    dt = dt or now_local()
    if lang == "en":
        return "Good morning" if dt.hour < 12 else ("Good afternoon" if dt.hour < 18 else "Good evening")
    return "Bonjour" if dt.hour < 18 else "Bonsoir"


def needs_greeting(last_ts, now=None, gap_hours=6):
    """Vrai s'il faut dire bonjour : premier contact, autre jour, ou plus de 6 h de silence."""
    last = parse_ts(last_ts)
    if not last:
        return True
    now = now or now_local()
    last = last.astimezone(now.tzinfo)
    return last.date() != now.date() or (now - last) >= timedelta(hours=gap_hours)


GREETING_RE = re.compile(r"^\W*(bonjour|bonsoir|salut|hello|hi\b|hey|coucou|good (morning|afternoon|evening|day)|bonne (journée|soirée|matinée))", re.I)


def starts_with_greeting(text):
    return bool(GREETING_RE.match(text or ""))


def split_bubbles(text, limit=3):
    """Coupe une réponse en 1 à 3 petits messages (séparés par une ligne vide), comme un humain."""
    parts = [p.strip() for p in re.split(r"\n\s*\n", text or "") if p.strip()]
    if len(parts) > limit:
        parts = parts[:limit - 1] + ["\n\n".join(parts[limit - 1:])]
    return parts or [(text or "").strip()]
