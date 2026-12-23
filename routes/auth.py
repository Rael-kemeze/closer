"""
routes/auth.py - Page d'accueil, connexion et inscription (Supabase Auth).

Sécurité :
- toutes les pages du tableau de bord exigent d'être connecté (login_required)
- limitation des essais de mot de passe (5 essais par email / 10 minutes)
- message d'erreur neutre (on ne dit pas si l'email existe)
- redirection après connexion limitée aux pages du site (pas de lien externe)
- session renouvelée à la connexion
"""
import re
import time
from functools import wraps

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from config import get_auth_client
from services import signup

auth_bp = Blueprint("auth", __name__)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
JSON_PATHS = ("/agent/chat", "/agent/reset", "/connect-whatsapp/qr")  # appelées par JavaScript : on répond en JSON

# ------------------------------------------------ Limitation des essais (en mémoire)
WINDOW = 600  # 10 minutes
_hits = {}


def _count(key):
    now = time.time()
    recent = [t for t in _hits.get(key, []) if now - t < WINDOW]
    _hits[key] = recent
    return len(recent)


def _hit(key):
    _hits.setdefault(key, []).append(time.time())


def _clear(key):
    _hits.pop(key, None)


# ------------------------------------------------------------------ Outils
def login_required(view):
    """Protège une page : il faut être connecté."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if session.get("user"):
            return view(*args, **kwargs)
        if request.path in JSON_PATHS:
            return {"error": "auth", "message": "Session expirée, reconnecte-toi."}, 401
        nxt = request.full_path.rstrip("?") if request.method == "GET" else None
        return redirect(url_for("auth.login", next=nxt))
    return wrapped


def uid():
    """Identifiant du compte connecté : toutes les données sont limitées à ce compte."""
    return session["user"]["id"]


def _safe_next(target):
    """Après connexion, on ne redirige que vers une page de ce site."""
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return url_for("dashboard.index")


def _open_session(user):
    session.clear()  # nouvelle session à chaque connexion
    session.permanent = True
    session["user"] = {"id": user.id, "email": user.email}


def _is_credentials_error(exc):
    # Erreurs de Supabase Auth (AuthApiError, AuthInvalidCredentialsError...) = problème d'identifiants
    return type(exc).__name__.startswith("Auth")


def _page(mode, status=200, **ctx):
    return render_template("login.html", mode=mode, allow_signup=signup.is_open(), **ctx), status


# ------------------------------------------------------------------ Routes
@auth_bp.route("/")
def home():
    """Page d'accueil publique."""
    if session.get("user"):
        return redirect(url_for("dashboard.index"))
    return render_template("home.html", allow_signup=signup.is_open())


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if session.get("user"):
        return redirect(url_for("dashboard.index"))
    nxt = request.values.get("next", "")
    if request.method == "GET":
        return _page("login", next=nxt)

    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    ip_key = f"ip:{request.remote_addr}"
    if _count(f"mail:{email}") >= 5 or _count(ip_key) >= 20:
        flash("Trop d'essais. Attends 10 minutes puis réessaie.", "error")
        return _page("login", 429, next=nxt, email=email)
    if not email or not password:
        flash("Écris ton email et ton mot de passe.", "error")
        return _page("login", 400, next=nxt, email=email)

    try:
        res = get_auth_client().auth.sign_in_with_password({"email": email, "password": password})
    except RuntimeError:
        raise  # Supabase pas configuré : la page d'erreur de configuration s'affiche
    except Exception as e:
        if _is_credentials_error(e):
            _hit(f"mail:{email}")
            _hit(ip_key)
            if "not confirmed" in str(e).lower():
                flash("Confirme d'abord ton email (regarde ta boîte de réception), puis reconnecte-toi.", "error")
            else:
                flash("Email ou mot de passe incorrect.", "error")
            return _page("login", 401, next=nxt, email=email)
        flash("Impossible de joindre le serveur de connexion. Vérifie internet et réessaie.", "error")
        return _page("login", 503, next=nxt, email=email)

    _clear(f"mail:{email}")
    _open_session(res.user)
    return redirect(_safe_next(nxt))


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if session.get("user"):
        return redirect(url_for("dashboard.index"))
    if not signup.is_open():
        return _page("closed", 403)
    if request.method == "GET":
        return _page("register")

    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    confirm = request.form.get("confirm", "")
    reg_key = f"reg:{request.remote_addr}"

    if _count(reg_key) >= 5:
        flash("Trop de tentatives. Réessaie dans 10 minutes.", "error")
        return _page("register", 429, email=email)
    _hit(reg_key)

    error = None
    if not EMAIL_RE.match(email):
        error = "Écris une adresse email valide."
    elif len(password) < 8 or not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        error = "Le mot de passe doit avoir au moins 8 caractères, avec une lettre et un chiffre."
    elif password != confirm:
        error = "Les deux mots de passe ne sont pas identiques."
    if error:
        flash(error, "error")
        return _page("register", 400, email=email)

    try:
        res = get_auth_client().auth.sign_up({"email": email, "password": password})
    except RuntimeError:
        raise
    except Exception as e:
        if _is_credentials_error(e):
            flash("Impossible de créer ce compte. Connecte-toi si tu en as déjà un, ou utilise une autre adresse.", "error")
            return _page("register", 400, email=email)
        flash("Impossible de joindre le serveur de connexion. Vérifie internet et réessaie.", "error")
        return _page("register", 503, email=email)

    signup.use_slot()  # une place utilisée : quand il n'y en a plus, les inscriptions se referment
    if getattr(res, "session", None) and getattr(res, "user", None):
        _open_session(res.user)  # confirmation d'email désactivée dans Supabase : connexion directe
        flash("Bienvenue sur CLOSER AI. Ton compte est prêt.", "success")
        return redirect(url_for("dashboard.index"))
    flash("Compte créé. Vérifie ton email pour le confirmer, puis connecte-toi.", "success")
    return redirect(url_for("auth.login"))


@auth_bp.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("auth.home"))
