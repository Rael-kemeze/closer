"""app.py - Point d'entrée de CLOSER AI. Lancer avec : python app.py"""
from flask import Flask, render_template, request, session

from config import Config
from icons import icon, logo
from routes.admin import admin_bp
from routes.agent import agent_bp
from routes.auth import auth_bp
from routes.conversations import conversations_bp
from routes.dashboard import dashboard_bp
from routes.products import products_bp
from utils import fcfa


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)
    app.jinja_env.filters["fcfa"] = fcfa
    app.jinja_env.globals["icon"] = icon
    app.jinja_env.globals["logo"] = logo  # icônes Lucide en SVG inline

    for bp in (admin_bp, auth_bp, dashboard_bp, products_bp, agent_bp, conversations_bp):
        app.register_blueprint(bp)

    @app.context_processor
    def inject_owner():
        from services import signup
        return {"is_owner": bool(session.get("user")) and signup.is_owner(session["user"].get("email"))}

    @app.context_processor
    def inject_schema_flag():
        # Bandeau "mise à jour de la base" tant que migration_v3.sql n'est pas exécutée (pages connectées seulement)
        if session.get("user") and request.endpoint not in (None, "static"):
            try:
                import models
                return {"schema_outdated": not models.schema_ready()}
            except Exception:
                pass
        return {"schema_outdated": False}

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        # Pages connectées : pas de copie en cache (le bouton retour ne montre rien après déconnexion)
        if session.get("user") and request.endpoint != "static":
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.errorhandler(RuntimeError)
    def config_error(e):
        # Ex : Supabase pas encore configuré
        return render_template("login.html", mode="error", error=str(e)), 500

    @app.route("/health")
    def health():
        return {"status": "ok"}

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
