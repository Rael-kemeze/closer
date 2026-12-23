"""routes/dashboard.py - Tableau de bord (page protégée)."""
from flask import Blueprint, render_template

import models
from routes.auth import login_required, uid

dashboard_bp = Blueprint("dashboard", __name__)


@dashboard_bp.route("/dashboard")
@login_required
def index():
    stats, chart, recent = models.dashboard_stats(uid())
    n_products = len(models.list_products(uid()))
    return render_template("dashboard.html", stats=stats, chart=chart, recent=recent, n_products=n_products)
