"""routes/products.py - Produits, bonus (négociation) et paliers quantité."""
from flask import Blueprint, flash, redirect, render_template, request, url_for

import models
from routes.auth import login_required, uid
from services import storage
from utils import BONUS_TYPES, to_float, to_int

products_bp = Blueprint("products", __name__, url_prefix="/products")


def _product_payload(form):
    return {
        "category": form.get("category", "").strip(),
        "name": form.get("name", "").strip(),
        "description": form.get("description", "").strip(),
        "image_url": form.get("image_url", "").strip(),
        "fixed_price": to_float(form.get("fixed_price")),
        "stock": to_int(form.get("stock")),
        "benefits": form.get("benefits", "").strip(),
        "comparison": form.get("comparison", "").strip(),
        "proofs": form.get("proofs", "").strip(),
        "ad_keywords": form.get("ad_keywords", "").strip(),
    }


def _apply_image(data, old_url=""):
    """
    Gère la photo du formulaire :
    - nouvelle photo envoyée  -> remplace l'ancienne (qui est supprimée)
    - case "Supprimer la photo" cochée -> photo retirée
    - sinon on garde l'ancienne (ou le lien collé à la main)
    Renvoie un message d'erreur (str) ou None.
    """
    file = request.files.get("image")
    if file and file.filename:
        try:
            new_url = storage.save_product_image(file)
        except storage.ImageError as e:
            data["image_url"] = old_url
            return str(e)
        if old_url and old_url != new_url:
            storage.delete_product_image(old_url)
        data["image_url"] = new_url
    elif request.form.get("remove_image") == "1":
        storage.delete_product_image(old_url)
        data["image_url"] = ""
    elif not data["image_url"]:
        data["image_url"] = old_url  # rien changé
    elif data["image_url"] != old_url and old_url:
        storage.delete_product_image(old_url)  # un lien collé remplace la photo envoyée
    return None


@products_bp.route("/")
@login_required
def index():
    return render_template("products.html", products=models.list_products(uid()))


@products_bp.route("/new", methods=["GET", "POST"])
@login_required
def new():
    if request.method == "POST":
        data = _product_payload(request.form)
        if not data["name"] or data["fixed_price"] <= 0:
            flash("Le nom et un prix fixe supérieur à 0 sont obligatoires.", "error")
            return render_template("product_form.html", product=data, bonuses=[], tiers=[], bonus_types=BONUS_TYPES)
        err = _apply_image(data)
        if err:
            flash(err + " Le produit a été créé sans photo : tu peux la rajouter.", "error")
        created = models.create_product(data, uid())
        flash("Produit créé. Ajoute maintenant les bonus et les paliers quantité.", "success")
        return redirect(url_for("products.edit", product_id=created["id"]))
    return render_template("product_form.html", product={}, bonuses=[], tiers=[], bonus_types=BONUS_TYPES)


@products_bp.route("/<product_id>", methods=["GET", "POST"])
@login_required
def edit(product_id):
    product = models.get_product(product_id, uid())
    if not product:
        flash("Produit introuvable.", "error")
        return redirect(url_for("products.index"))
    if request.method == "POST":
        data = _product_payload(request.form)
        if not data["name"] or data["fixed_price"] <= 0:
            flash("Le nom et un prix fixe supérieur à 0 sont obligatoires.", "error")
        else:
            err = _apply_image(data, product.get("image_url") or "")
            models.update_product(product_id, data, uid())
            flash(err or "Produit enregistré.", "error" if err else "success")
        return redirect(url_for("products.edit", product_id=product_id))
    return render_template("product_form.html", product=product, bonuses=models.list_bonuses(product_id),
                           tiers=models.list_tiers(product_id), bonus_types=BONUS_TYPES)


@products_bp.route("/<product_id>/delete", methods=["POST"])
@login_required
def delete(product_id):
    product = models.get_product(product_id, uid())
    if product:
        storage.delete_product_image(product.get("image_url") or "")
    models.delete_product(product_id, uid())
    flash("Produit supprimé.", "success")
    return redirect(url_for("products.index"))


@products_bp.route("/<product_id>/bonuses", methods=["POST"])
@login_required
def add_bonus(product_id):
    if not models.get_product(product_id, uid()):
        flash("Produit introuvable.", "error")
        return redirect(url_for("products.index"))
    f = request.form
    normal, minimum = to_float(f.get("normal_price")), to_float(f.get("min_price"))
    if not f.get("name", "").strip():
        flash("Le nom du bonus est obligatoire.", "error")
    elif minimum > normal:
        flash("Le prix minimum ne peut pas dépasser le prix normal.", "error")
    else:
        models.add_bonus({
            "product_id": product_id, "name": f["name"].strip(), "normal_price": normal,
            "min_price": minimum, "type": f.get("type", "Payant"), "benefit": f.get("benefit", "").strip(),
        })
        flash("Bonus ajouté.", "success")
    return redirect(url_for("products.edit", product_id=product_id))


@products_bp.route("/<product_id>/bonuses/<bonus_id>/delete", methods=["POST"])
@login_required
def remove_bonus(product_id, bonus_id):
    if not models.get_product(product_id, uid()):
        flash("Produit introuvable.", "error")
        return redirect(url_for("products.index"))
    models.delete_bonus(bonus_id, product_id)
    return redirect(url_for("products.edit", product_id=product_id))


@products_bp.route("/<product_id>/tiers", methods=["POST"])
@login_required
def add_tier(product_id):
    if not models.get_product(product_id, uid()):
        flash("Produit introuvable.", "error")
        return redirect(url_for("products.index"))
    f = request.form
    qty = to_int(f.get("min_quantity"))
    if qty < 2 or not f.get("offer_description", "").strip():
        flash("Indique une quantité minimum (2 ou plus) et l'offre.", "error")
    else:
        models.add_tier({
            "product_id": product_id, "min_quantity": qty,
            "offer_description": f["offer_description"].strip(),
            "discount_or_bonus": f.get("discount_or_bonus", "").strip(),
        })
        flash("Palier ajouté.", "success")
    return redirect(url_for("products.edit", product_id=product_id))


@products_bp.route("/<product_id>/tiers/<tier_id>/delete", methods=["POST"])
@login_required
def remove_tier(product_id, tier_id):
    if not models.get_product(product_id, uid()):
        flash("Produit introuvable.", "error")
        return redirect(url_for("products.index"))
    models.delete_tier(tier_id, product_id)
    return redirect(url_for("products.edit", product_id=product_id))
