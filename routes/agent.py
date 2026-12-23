"""
routes/agent.py - Configuration de l'agent, simulateur de test,
connexion WhatsApp et webhook (phase 2).
"""
import io
import hmac
import os
import re

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, send_file, url_for

import models
from routes.auth import login_required, uid
from services import storage
from services.chat_service import handle_prospect_message, start_conversation
from services.whatsapp import get_provider
from utils import LANGUAGES, TONES, to_int

agent_bp = Blueprint("agent", __name__)


# ------------------------------------------------------ Configuration agent
@agent_bp.route("/agent", methods=["GET", "POST"])
@login_required
def config():
    if request.method == "POST":
        f = request.form
        models.save_agent_config({
            "agent_name": f.get("agent_name", "").strip() or "Closer",
            "tone": f.get("tone", "Amical"),
            "do_list": f.get("do_list", "").strip(),
            "dont_list": f.get("dont_list", "").strip(),
            "language": f.get("language") if f.get("language") in LANGUAGES else "Français",
            "max_bonuses": max(1, to_int(f.get("max_bonuses"), 2)),
            "business_description": f.get("business_description", "").strip(),
            "reply_mode": "ads_only" if f.get("reply_mode") == "ads_only" else "all_business",
            "ignored_numbers": f.get("ignored_numbers", "").strip(),
            "ad_phrases": f.get("ad_phrases", "").strip(),
        }, uid())
        flash("Configuration de l'agent enregistrée.", "success")
        return redirect(url_for("agent.config"))
    return render_template("agent_config.html", cfg=models.get_agent_config(uid()), tones=TONES, languages=LANGUAGES)


# ---------------------------------------------------------------- Simulateur
@agent_bp.route("/test")
@login_required
def test():
    return render_template("whatsapp_test.html", products=models.list_products(uid()), cfg=models.get_agent_config(uid()))


@agent_bp.route("/agent/chat", methods=["POST"])
@login_required
def chat():
    """Un message du prospect (simulateur, texte et/ou image) -> réponse de l'agent."""
    data = request.get_json(force=True)
    text = (data.get("message") or "").strip()
    image = None
    if data.get("image"):
        try:
            image = storage.data_url_to_bytes(data["image"])
        except storage.ImageError as e:
            return jsonify({"error": "image", "message": str(e)}), 400
    if not text and not image:
        return jsonify({"error": "empty", "message": "Message vide."}), 400
    conv_id = data.get("conversation_id")
    if not conv_id:
        source = data.get("source") if data.get("source") in ("facebook_ad", "instagram_ad") else None
        ad_title = (data.get("ad_title") or "").strip()[:200]
        referral = {"source_type": "ad", "headline": ad_title,
                    "source_url": "https://instagram.com/ads" if source == "instagram_ad" else "https://facebook.com/ads"} if source else None
        conv = start_conversation(uid(), "simulateur", "Simulateur", text, referral=referral, forced_source=source)
        pid = data.get("product_id")
        if pid and not conv.get("product_id") and models.get_product(pid, uid()):
            models.update_conversation(conv["id"], {"product_id": pid}, uid())
        conv_id = conv["id"]
    elif not models.get_conversation(conv_id, uid()):
        return jsonify({"error": "notfound", "message": "Conversation introuvable."}), 404
    result = handle_prospect_message(uid(), conv_id, text, image=image, force_greeting=bool(data.get("force_greeting")))
    result["conversation_id"] = conv_id
    return jsonify(result)


@agent_bp.route("/media/chat/<name>")
@login_required
def chat_media(name):
    """Photos envoyées par les prospects : visibles seulement par les personnes connectées."""
    found = storage.load_chat_image(name)
    if not found:
        abort(404)
    data, mime = found
    return send_file(io.BytesIO(data), mimetype=mime)


@agent_bp.route("/agent/reset", methods=["POST"])
@login_required
def reset():
    """Bouton réinitialiser : on supprime la conversation de test."""
    conv_id = (request.get_json(force=True) or {}).get("conversation_id")
    if conv_id:
        models.delete_conversation(conv_id, uid())
    return jsonify({"ok": True})


# ------------------------------------------------------- Connexion WhatsApp
@agent_bp.route("/connect-whatsapp")
@login_required
def connect():
    provider = get_provider(uid())
    return render_template("whatsapp_connect.html", provider=provider.name,
                           webhook_url=url_for("agent.webhook", _external=True))


@agent_bp.route("/connect-whatsapp/qr")
@login_required
def qr():
    p = get_provider(uid())
    qr_data = p.get_qr()
    return jsonify({"available": bool(qr_data), "qr": qr_data, "connected": p.is_connected(),
                    "reachable": p.reachable(), "provider": p.name})


@agent_bp.route("/connect-whatsapp/disconnect", methods=["POST"])
@login_required
def disconnect_whatsapp():
    """Débrancher MON numéro WhatsApp (efface seulement la session de ce compte)."""
    ok = get_provider(uid()).disconnect()
    flash("WhatsApp débranché. Un nouveau QR Code va apparaître." if ok else "Impossible de débrancher pour le moment.",
          "success" if ok else "error")
    return redirect(url_for("agent.connect"))


# ---------------------------------------------------- Webhook (API Meta Cloud)
@agent_bp.route("/webhook/whatsapp", methods=["GET", "POST"])
def webhook():
    """
    GET  : vérification demandée par Meta (hub.verify_token).
    POST : message entrant -> même moteur que le simulateur -> réponse envoyée sur WhatsApp.
    """
    if request.method == "GET":
        if request.args.get("hub.verify_token") == os.getenv("META_VERIFY_TOKEN", "") and os.getenv("META_VERIFY_TOKEN"):
            return request.args.get("hub.challenge", ""), 200
        return "Forbidden", 403

    raw = request.get_data()
    payload = request.get_json(silent=True) or {}
    user_id = _webhook_user(payload, raw)
    if not user_id:
        return "Forbidden", 403
    try:
        value = payload["entry"][0]["changes"][0]["value"]
        msg = value["messages"][0]
        phone = msg["from"]
        name = (value.get("contacts") or [{}])[0].get("profile", {}).get("name", "Prospect")
    except (KeyError, IndexError, TypeError):
        return "ok", 200  # autre type d'événement (statuts, etc.)

    text, image = "", None
    kind = msg.get("type", "text")
    if kind == "text" or "text" in msg:
        text = (msg.get("text") or {}).get("body", "")
    elif kind == "image":
        img = msg.get("image") or {}
        text = img.get("caption", "")
        try:
            if img.get("id"):
                image = _download_meta_media(img["id"])           # API Meta
            else:
                image = storage.data_url_to_bytes(img.get("data_url", ""))  # pont Node
        except Exception:
            text = text or "[Le prospect a envoyé une image que je n'ai pas pu ouvrir]"
    elif kind in ("audio", "voice"):
        text = "[Le prospect a envoyé un message vocal que tu ne peux pas écouter : demande-lui poliment d'écrire]"
    else:
        return "ok", 200
    if not text and not image:
        return "ok", 200

    conv = models.find_conversation_by_phone(phone, user_id)
    if not conv:
        # Pub Facebook / Instagram (objet "referral" de Meta, ou message pré-rempli) : produit trouvé automatiquement
        conv = start_conversation(user_id, phone, name, text, referral=msg.get("referral"))
    result = handle_prospect_message(user_id, conv["id"], text, image=image)
    provider = get_provider(user_id)
    for part in result.get("replies") or ([result["reply"]] if result.get("reply") else []):
        provider.send_text(phone, part)
    return "ok", 200


SESSION_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _webhook_user(payload, raw):
    """
    Qui est le propriétaire de ce message ?
    - pont WhatsApp : il envoie le jeton BRIDGE_TOKEN et l'identifiant du compte (session)
    - API Meta : un seul numéro, celui du compte propriétaire (OWNER_EMAIL) ; signature vérifiée si META_APP_SECRET est défini
    """
    token, given = os.getenv("BRIDGE_TOKEN", ""), request.headers.get("X-Bridge-Token", "")
    if token and given and hmac.compare_digest(token, given):
        sid = str(payload.get("session") or "")
        return sid if SESSION_RE.match(sid) else None
    if os.getenv("WHATSAPP_PROVIDER") == "meta":
        secret = os.getenv("META_APP_SECRET", "")
        if secret:
            import hashlib
            sig = request.headers.get("X-Hub-Signature-256", "")
            good = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
            if not hmac.compare_digest(sig, good):
                return None
        return models.owner_user_id()
    return None


def _download_meta_media(media_id):
    """Télécharge une image reçue sur l'API Meta (2 appels : l'adresse, puis le fichier)."""
    import requests
    token = os.getenv("META_WHATSAPP_TOKEN", "")
    h = {"Authorization": f"Bearer {token}"}
    info = requests.get(f"https://graph.facebook.com/v20.0/{media_id}", headers=h, timeout=20).json()
    r = requests.get(info["url"], headers=h, timeout=30)
    r.raise_for_status()
    return storage.check_image_bytes(r.content)
