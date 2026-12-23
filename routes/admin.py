"""routes/admin.py - Page réservée au propriétaire : autoriser de nouvelles inscriptions."""
import hmac
import secrets

from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

from routes.auth import login_required
from services import signup

admin_bp = Blueprint("admin", __name__)


def _owner_only():
    if not signup.is_owner((session.get("user") or {}).get("email")):
        abort(404)  # pour les autres comptes, la page n'existe pas


def _csrf():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


@admin_bp.route("/inscriptions", methods=["GET", "POST"])
@login_required
def signups():
    _owner_only()
    if request.method == "POST":
        if not hmac.compare_digest(request.form.get("csrf", ""), session.get("csrf", "x")):
            abort(400)
        action = request.form.get("action")
        if action == "add":
            n = signup.add_slot(1)
            flash(f"Inscription autorisée. Places ouvertes : {n}. Donne le lien /register à la personne.", "success")
        elif action == "close":
            signup.close()
            flash("Inscriptions fermées.", "success")
        return redirect(url_for("admin.signups"))
    return render_template("admin_signups.html", slots=signup.slots(), always_open=signup.always_open(), csrf=_csrf())
