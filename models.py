"""
models.py - Accès aux données Supabase (produits, bonus, paliers, config agent,
conversations, messages, statistiques).
"""
from collections import defaultdict
from datetime import datetime, timedelta

from config import get_supabase

DEFAULT_DO = "Comprendre\nJustifier le prix par les bénéfices\nRassurer\nProposer des bonus\nProposer des packs quantité\nDemander la confirmation"
DEFAULT_DONT = "Baisser le prix fixe\nMentir sur le stock\nPromettre un bonus non configuré\nDescendre sous le prix minimum d'un bonus\nForcer le client"


def sb():
    return get_supabase()


# Colonnes ajoutées par la mise à jour "migration_v3.sql". Tant que cette mise à jour n'est pas
# faite dans Supabase, l'application continue de marcher sans ces champs.
NEW_COLUMNS = {
    "products": ["ad_keywords"],
    "agent_config": ["business_description", "reply_mode", "ignored_numbers", "ad_phrases"],
    "conversations": ["source", "ad_info", "category"],
    "messages": ["image_url", "image_note"],
}
_schema = {"ok": None, "checked": 0.0}


def schema_ready():
    """Vrai si la base Supabase contient les nouvelles colonnes (migration_v3.sql exécutée)."""
    import time
    if _schema["ok"]:
        return True
    if _schema["ok"] is False and time.time() - _schema["checked"] < 20:
        return False
    try:
        for table, cols in NEW_COLUMNS.items():
            sb().table(table).select(",".join(cols)).limit(1).execute()
        _schema["ok"] = True
    except Exception:
        _schema["ok"], _schema["checked"] = False, time.time()
    return _schema["ok"]


_multi = {"ok": None, "checked": 0.0}


def multi_ready():
    """Vrai si la base contient la colonne user_id (migration_v4.sql exécutée : comptes séparés)."""
    import time
    if _multi["ok"]:
        return True
    if _multi["ok"] is False and time.time() - _multi["checked"] < 20:
        return False
    try:
        for table in ("products", "agent_config", "conversations"):
            sb().table(table).select("user_id").limit(1).execute()
        _multi["ok"] = True
    except Exception:
        _multi["ok"], _multi["checked"] = False, time.time()
    return _multi["ok"]


class SchemaError(RuntimeError):
    pass


def _need_user(user_id):
    """Chaque lecture / écriture est limitée au compte connecté. Sans user_id : on refuse."""
    if not user_id:
        raise ValueError("user_id manquant")
    if not multi_ready():
        raise SchemaError("La base de données doit être mise à jour : exécute migration_v4.sql dans Supabase (SQL Editor), puis recharge la page.")
    return user_id


def _strip(table, data):
    """Retire les champs de la mise à jour si la base n'est pas encore à jour."""
    if schema_ready():
        return data
    return {k: v for k, v in data.items() if k not in NEW_COLUMNS.get(table, [])}


def _first(rows):
    return rows[0] if rows else None


# ---------------------------------------------------------------- Produits
def list_products(user_id):
    _need_user(user_id)
    return sb().table("products").select("*").eq("user_id", user_id).order("created_at", desc=True).execute().data or []


def get_product(product_id, user_id):
    """Renvoie le produit seulement s'il appartient à ce compte."""
    _need_user(user_id)
    return _first(sb().table("products").select("*").eq("id", product_id).eq("user_id", user_id).limit(1).execute().data)


def create_product(data, user_id):
    _need_user(user_id)
    return _first(sb().table("products").insert(_strip("products", {**data, "user_id": user_id})).execute().data)


def update_product(product_id, data, user_id):
    _need_user(user_id)
    data = {k: v for k, v in _strip("products", data).items() if k != "user_id"}
    sb().table("products").update(data).eq("id", product_id).eq("user_id", user_id).execute()


def delete_product(product_id, user_id):
    _need_user(user_id)
    sb().table("products").delete().eq("id", product_id).eq("user_id", user_id).execute()


# ------------------------------------------------------------------ Bonus
# (le produit parent est toujours vérifié avec get_product(..., user_id) avant d'appeler ces fonctions)
def list_bonuses(product_id):
    return sb().table("product_bonuses").select("*").eq("product_id", product_id).order("name").execute().data or []


def add_bonus(data):
    sb().table("product_bonuses").insert(data).execute()


def delete_bonus(bonus_id, product_id):
    sb().table("product_bonuses").delete().eq("id", bonus_id).eq("product_id", product_id).execute()


# ---------------------------------------------------------- Paliers quantité
def list_tiers(product_id):
    return (
        sb().table("product_quantity_tiers").select("*").eq("product_id", product_id)
        .order("min_quantity").execute().data or []
    )


def add_tier(data):
    sb().table("product_quantity_tiers").insert(data).execute()


def delete_tier(tier_id, product_id):
    sb().table("product_quantity_tiers").delete().eq("id", tier_id).eq("product_id", product_id).execute()


# ----------------------------------------------------------- Config agent
def get_agent_config(user_id):
    _need_user(user_id)
    row = _first(sb().table("agent_config").select("*").eq("user_id", user_id).limit(1).execute().data)
    if row:
        row.setdefault("business_description", "")
        row.setdefault("reply_mode", "all_business")
        row.setdefault("ignored_numbers", "")
        row.setdefault("ad_phrases", "")
        return row
    return {
        "id": None, "agent_name": "Closer", "tone": "Amical", "language": "Français",
        "do_list": DEFAULT_DO, "dont_list": DEFAULT_DONT, "max_bonuses": 2,
        "business_description": "", "reply_mode": "all_business", "ignored_numbers": "", "ad_phrases": "",
    }


def save_agent_config(data, user_id):
    _need_user(user_id)
    data = {k: v for k, v in _strip("agent_config", data).items() if k != "user_id"}
    current = get_agent_config(user_id)
    if current.get("id"):
        sb().table("agent_config").update(data).eq("id", current["id"]).eq("user_id", user_id).execute()
    else:
        sb().table("agent_config").insert({**data, "user_id": user_id}).execute()


# ---------------------------------------------------------- Conversations
def create_conversation(user_id, product_id, prospect_name="Prospect", prospect_phone="simulateur",
                        source="direct", ad_info=None, category="business"):
    _need_user(user_id)
    return _first(sb().table("conversations").insert(_strip("conversations", {
        "user_id": user_id, "product_id": product_id or None, "prospect_name": prospect_name,
        "prospect_phone": prospect_phone, "quantity": 1, "total_amount": 0,
        "status": "Nouveau", "deal": {}, "manual": False,
        "source": source, "ad_info": ad_info or {}, "category": category,
    })).execute().data)


def get_conversation(conv_id, user_id):
    _need_user(user_id)
    return _first(sb().table("conversations").select("*").eq("id", conv_id).eq("user_id", user_id).limit(1).execute().data)


def find_conversation_by_phone(phone, user_id):
    _need_user(user_id)
    rows = (
        sb().table("conversations").select("*").eq("user_id", user_id).eq("prospect_phone", phone)
        .order("created_at", desc=True).limit(1).execute().data
    )
    return _first(rows)


def update_conversation(conv_id, data, user_id):
    _need_user(user_id)
    data = {k: v for k, v in _strip("conversations", data).items() if k != "user_id"}
    sb().table("conversations").update(data).eq("id", conv_id).eq("user_id", user_id).execute()


def delete_conversation(conv_id, user_id):
    _need_user(user_id)
    sb().table("conversations").delete().eq("id", conv_id).eq("user_id", user_id).execute()


def list_conversations(user_id, status=None, limit=200, category=None):
    """
    category = None : conversations business seulement (les messages personnels sont cachés).
    category = "personnel" : seulement les messages personnels / ignorés par l'IA.
    """
    _need_user(user_id)
    q = sb().table("conversations").select("*").eq("user_id", user_id).order("created_at", desc=True).limit(limit)
    if status:
        q = q.eq("status", status)
    convs = q.execute().data or []
    for c in convs:
        c["category"] = c.get("category") or "business"
        c["source"] = c.get("source") or "direct"
    if category == "personnel":
        convs = [c for c in convs if c["category"] == "personnel"]
    else:
        convs = [c for c in convs if c["category"] != "personnel"]
    names = {p["id"]: p["name"] for p in list_products(user_id)}
    for c in convs:
        c["product_name"] = names.get(c.get("product_id"), "-")
    return convs


def count_personal(user_id):
    try:
        _need_user(user_id)
        rows = sb().table("conversations").select("category").eq("user_id", user_id).eq("category", "personnel").execute().data or []
        return len(rows)
    except Exception:
        return 0


# ----------------------------------------------------- Propriétaire (compte principal)
_owner = {"id": None}


def owner_user_id():
    """
    Identifiant du compte propriétaire (OWNER_EMAIL dans .env).
    Sert pour l'API officielle Meta (un seul numéro, celui du propriétaire).
    """
    import os
    if _owner["id"]:
        return _owner["id"]
    email = os.getenv("OWNER_EMAIL", "").strip().lower()
    if not email:
        return None
    try:
        page = 1
        while page <= 20:
            users = sb().auth.admin.list_users(page=page, per_page=200)
            users = users if isinstance(users, list) else getattr(users, "users", [])
            for u in users:
                if (getattr(u, "email", "") or "").lower() == email:
                    _owner["id"] = str(u.id)
                    return _owner["id"]
            if len(users) < 200:
                break
            page += 1
    except Exception:
        return None
    return None


# --------------------------------------------------------------- Messages
def add_message(conv_id, sender, content, image_url=None, image_note=None):
    row = {"conversation_id": conv_id, "sender": sender, "content": content}
    if image_url:
        row["image_url"], row["image_note"] = image_url, image_note or ""
    sb().table("messages").insert(_strip("messages", row)).execute()


def get_messages(conv_id):
    return sb().table("messages").select("*").eq("conversation_id", conv_id).order("created_at").execute().data or []


# ----------------------------------------------------------- Statistiques
def dashboard_stats(user_id, days=14):
    convs = list_conversations(user_id, limit=1000)
    stats = {
        "total": len(convs),
        "won": sum(1 for c in convs if c["status"] == "Gagné"),
        "lost": sum(1 for c in convs if c["status"] == "Perdu"),
        "negotiating": sum(1 for c in convs if c["status"] == "En négociation"),
        "revenue": sum(float(c.get("total_amount") or 0) for c in convs if c["status"] == "Gagné"),
        "ads": sum(1 for c in convs if c.get("source") in ("facebook_ad", "instagram_ad")),
        "personal": count_personal(user_id),
    }
    per_day = defaultdict(float)
    for c in convs:
        if c["status"] == "Gagné":
            per_day[(c.get("created_at") or "")[:10]] += float(c.get("total_amount") or 0)
    today = datetime.utcnow().date()
    labels, values = [], []
    for i in range(days - 1, -1, -1):
        d = today - timedelta(days=i)
        labels.append(d.strftime("%d/%m"))
        values.append(per_day.get(d.isoformat(), 0))
    return stats, {"labels": labels, "values": values}, convs[:8]
