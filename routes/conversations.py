"""routes/conversations.py - Liste, détail, reprise en manuel."""
from flask import Blueprint, flash, redirect, render_template, request, url_for

import models
from routes.auth import login_required, uid
from services.whatsapp import get_provider
from utils import STATUSES

conversations_bp = Blueprint("conversations", __name__, url_prefix="/conversations")


@conversations_bp.route("/")
@login_required
def index():
    status = request.args.get("status") or None
    personal = request.args.get("view") == "personnel"
    return render_template("conversations.html",
                           conversations=models.list_conversations(uid(), None if personal else status,
                                                                   category="personnel" if personal else None),
                           statuses=STATUSES, current=status, personal=personal)


@conversations_bp.route("/<conv_id>")
@login_required
def detail(conv_id):
    conv = models.get_conversation(conv_id, uid())
    if not conv:
        flash("Conversation introuvable.", "error")
        return redirect(url_for("conversations.index"))
    product = models.get_product(conv["product_id"], uid()) if conv.get("product_id") else None
    return render_template("conversation_detail.html", conv=conv, product=product,
                           messages=models.get_messages(conv_id), statuses=STATUSES, deal=conv.get("deal") or {})


@conversations_bp.route("/<conv_id>/manual", methods=["POST"])
@login_required
def take_manual(conv_id):
    """Bouton 'Reprendre en manuel' : l'agent arrête de répondre."""
    models.update_conversation(conv_id, {"manual": True}, uid())
    flash("Tu as repris la conversation. L'agent ne répond plus.", "success")
    return redirect(url_for("conversations.detail", conv_id=conv_id))


@conversations_bp.route("/<conv_id>/agent", methods=["POST"])
@login_required
def give_back(conv_id):
    models.update_conversation(conv_id, {"manual": False}, uid())
    flash("L'agent a repris la conversation.", "success")
    return redirect(url_for("conversations.detail", conv_id=conv_id))


@conversations_bp.route("/<conv_id>/send", methods=["POST"])
@login_required
def send_manual(conv_id):
    text = request.form.get("message", "").strip()
    conv = models.get_conversation(conv_id, uid())
    if text and conv:
        models.add_message(conv_id, "vendeur", text)
        if conv.get("prospect_phone") and conv["prospect_phone"] != "simulateur":
            get_provider(uid()).send_text(conv["prospect_phone"], text)
    return redirect(url_for("conversations.detail", conv_id=conv_id))


@conversations_bp.route("/<conv_id>/category", methods=["POST"])
@login_required
def set_category(conv_id):
    """Corriger le tri de l'IA : ce message est en fait business (ou personnel)."""
    cat = "personnel" if request.form.get("category") == "personnel" else "business"
    models.update_conversation(conv_id, {"category": cat}, uid())
    flash("Cette conversation est maintenant classée " + ("personnelle : l'agent ne répondra plus." if cat == "personnel"
                                                         else "business : l'agent répondra."), "success")
    return redirect(url_for("conversations.detail", conv_id=conv_id))


@conversations_bp.route("/<conv_id>/status", methods=["POST"])
@login_required
def set_status(conv_id):
    status = request.form.get("status")
    if status in STATUSES:
        models.update_conversation(conv_id, {"status": status}, uid())
    return redirect(url_for("conversations.detail", conv_id=conv_id))
