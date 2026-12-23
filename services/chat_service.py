"""services/chat_service.py - Traite un message de prospect (simulateur ET vraie ligne WhatsApp)."""
import re

import ai_agent
import models
from services import storage, vision
from services.source import detect_source
from utils import greeting_word, needs_greeting, now_local, resolve_lang


def _phones(text):
    return {re.sub(r"\D", "", l) for l in (text or "").splitlines() if re.sub(r"\D", "", l)}


def is_ignored_number(phone, config):
    """Numéros que tu as demandé à l'IA de ne jamais traiter (famille, amis...)."""
    digits = re.sub(r"\D", "", phone or "")
    if not digits:
        return False
    for n in _phones(config.get("ignored_numbers")):
        if digits.endswith(n[-9:]) and len(n) >= 6:
            return True
    return False


def start_conversation(user_id, phone, name, text, referral=None, products=None, config=None, forced_source=None):
    """Crée la conversation en repérant d'où vient le client (pub Facebook / Instagram ou direct)."""
    products = products if products is not None else models.list_products(user_id)
    config = config or models.get_agent_config(user_id)
    if forced_source:  # simulateur : on force l'origine pour tester
        src = detect_source(text, products, referral=referral)
        if src["source"] == "direct":
            src = {"source": forced_source, "ad_info": referral or {}, "product": None}
    else:
        src = detect_source(text, products, referral=referral, extra_phrases=config.get("ad_phrases"))
    product = src["product"]
    return models.create_conversation(user_id, product["id"] if product else None, name, phone,
                                      source=src["source"], ad_info=src["ad_info"])


def handle_prospect_message(user_id, conv_id, text, image=None, force_greeting=False):
    """
    1. enregistre le message du prospect (et regarde son image s'il y en a une)
    2. si la conversation est en mode manuel, ou si c'est un message personnel, l'agent se tait
    3. sinon l'IA répond (bonjour si besoin), on enregistre la réponse et on met à jour la commande
    image : (octets, extension, mime) déjà vérifiés, ou None
    """
    conv = models.get_conversation(conv_id, user_id)
    if not conv:
        raise LookupError("conversation introuvable pour ce compte")
    config = models.get_agent_config(user_id)
    products = models.list_products(user_id)
    prior = models.get_messages(conv_id)
    now = now_local()
    greeting = force_greeting or needs_greeting(prior[-1]["created_at"] if prior else None, now)

    # --- image : on la garde et on demande à l'IA de la regarder
    image_url = image_note = None
    analysis, image_failed = None, False
    if image:
        data, ext, mime = image
        image_url = storage.save_chat_image(data, ext)
        try:
            analysis = vision.analyze_image(data, mime, text)
            image_note = vision.describe(analysis)
        except vision.VisionError:
            image_failed = True
            image_note = "image reçue, impossible à analyser"
    content = text or ("[Image]" if image else "")
    models.add_message(conv_id, "prospect", content, image_url, image_note)

    if conv.get("manual"):
        return {"manual": True, "deal": conv.get("deal") or {}, "status": conv["status"]}

    cat = conv.get("category") or "business"
    source = conv.get("source") or "direct"

    # --- numéros à ne jamais traiter
    if is_ignored_number(conv.get("prospect_phone"), config):
        models.update_conversation(conv_id, {"category": "personnel"}, user_id)
        return {"silent": True, "category": "personnel", "reason": "numero_ignore", "deal": conv.get("deal") or {},
                "status": conv["status"]}

    # --- mode "pubs seulement"
    has_agent_msg = any(m["sender"] == "agent" for m in prior)
    if (config.get("reply_mode") == "ads_only" and source == "direct" and not has_agent_msg):
        models.update_conversation(conv_id, {"category": "personnel"}, user_id)
        return {"silent": True, "category": "personnel", "reason": "hors_pub", "deal": conv.get("deal") or {},
                "status": conv["status"]}

    product = models.get_product(conv["product_id"], user_id) if conv.get("product_id") else None
    bonuses = models.list_bonuses(product["id"]) if product else []
    tiers = models.list_tiers(product["id"]) if product else []

    # --- indices : quel produit du catalogue ressemble à la demande ?
    query = " ".join(filter(None, [text, image_note if analysis else ""]))
    candidates = [p for p, score in vision.match_products(products, query) if score >= 3]
    lang = resolve_lang(config.get("language"), text, prior)
    ctx = {
        "now": now, "greeting_needed": greeting, "greeting": greeting_word(now, lang), "lang": lang,
        "source": source, "ad_info": conv.get("ad_info") or {}, "prospect_name": conv.get("prospect_name"),
        "image_note": image_note if analysis else None, "image_type": (analysis or {}).get("type"),
        "image_failed": image_failed, "candidates": candidates, "previous_category": cat,
    }
    history = models.get_messages(conv_id)

    def loader(pid):
        return models.list_bonuses(pid), models.list_tiers(pid)

    try:
        result = ai_agent.run_agent(product, bonuses, tiers, config, history, conv.get("deal") or {},
                                    ctx=ctx, products=products, loader=loader)
    except ai_agent.GroqQuotaError as e:
        return {"error": "quota", "message": str(e)}
    except ai_agent.GroqError as e:
        return {"error": "groq", "message": str(e)}

    if result["silent"]:
        models.update_conversation(conv_id, {"category": "personnel"}, user_id)
        result.update({"status": conv["status"], "deal": conv.get("deal") or {}})
        return result

    for part in result["replies"]:
        models.add_message(conv_id, "agent", part)
    deal = result["deal"]
    update = {
        "quantity": deal.get("quantity", 1), "total_amount": deal.get("total", 0),
        "status": result["status"], "deal": deal, "last_action": result["action"], "category": "business",
    }
    if result.get("product_id"):
        update["product_id"] = result["product_id"]
    models.update_conversation(conv_id, update, user_id)
    result["image_url"] = image_url
    result["image_note"] = image_note
    result["source"] = source
    return result
