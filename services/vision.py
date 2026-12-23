"""
services/vision.py - L'IA REGARDE les images envoyées par les prospects.

Une photo d'ordinateur, de téléphone, de chaussures, une capture d'écran d'une publicité,
une preuve de paiement... Le modèle "vision" décrit ce qu'il voit (type, marque, modèle,
texte visible). On cherche ensuite dans ton catalogue le produit qui correspond.
Si le modèle de vision est indisponible, la conversation continue : l'agent demande
simplement au client de préciser le produit.
"""
import base64
import json
import re

import requests

from config import vision_settings

PROMPT = """Tu aides un vendeur sur WhatsApp. Regarde cette image envoyée par un client potentiel.
Réponds en JSON valide uniquement :
{
  "type": "produit | capture_publicite | preuve_paiement | personne_ou_selfie | document | autre",
  "objet": "ce que montre l'image en une phrase simple (ex: ordinateur portable noir ouvert)",
  "categorie": "catégorie du produit (ordinateur, téléphone, chaussures, vêtement...) ou vide",
  "marque": "marque visible ou reconnue, ou vide",
  "modele": "modèle exact si tu peux le lire ou le reconnaître, ou vide",
  "texte_visible": "texte lisible sur l'image (nom du produit, prix, numéro de transaction...) ou vide",
  "details": "couleur, taille, caractéristiques utiles pour retrouver le produit",
  "pertinent_business": true ou false
}
"pertinent_business" = true si l'image peut concerner l'achat d'un produit (photo d'un article, capture d'une pub, preuve de paiement). false pour un selfie, une photo de famille, un paysage, un mème.
N'invente pas un modèle que tu ne vois pas : laisse vide si tu n'es pas sûr."""


class VisionError(Exception):
    pass


def _clean(text):
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
    try:
        return json.loads(text)
    except ValueError:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except ValueError:
                pass
    raise VisionError("Réponse de vision illisible.")


def analyze_image(data, mime, caption=""):
    """Renvoie un dict d'analyse (voir PROMPT). Lève VisionError si impossible."""
    s = vision_settings()
    if not s["enabled"]:
        raise VisionError("La vision est désactivée (VISION_ENABLED=0).")
    if not s["api_key"]:
        raise VisionError("Clé API manquante pour la vision.")
    b64 = base64.b64encode(data).decode()
    text = PROMPT + (f"\nMessage écrit par le client avec l'image : {caption}" if caption else "")
    payload = {
        "model": s["model"], "temperature": 0.1, "max_tokens": 900,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": text},
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
        ]}],
    }
    headers = {"Authorization": f"Bearer {s['api_key']}", "Content-Type": "application/json"}
    try:
        r = requests.post(s["url"], headers=headers, timeout=s["timeout"],
                          json={**payload, "response_format": {"type": "json_object"}})
        if r.status_code == 400:  # ce modèle refuse le mode JSON : on réessaie sans
            r = requests.post(s["url"], headers=headers, timeout=s["timeout"], json=payload)
    except requests.RequestException:
        raise VisionError("Impossible de joindre le modèle de vision.")
    if r.status_code >= 400:
        raise VisionError(f"Le modèle de vision a répondu {r.status_code}. Vérifie VISION_MODEL dans .env.")
    try:
        out = _clean(r.json()["choices"][0]["message"]["content"])
    except (KeyError, IndexError, ValueError):
        raise VisionError("Réponse de vision inattendue.")
    return {k: (out.get(k) if k == "pertinent_business" else str(out.get(k) or "").strip())
            for k in ("type", "objet", "categorie", "marque", "modele", "texte_visible", "details", "pertinent_business")}


def describe(analysis):
    """Texte court de l'analyse, donné à l'agent et gardé dans la conversation."""
    if not analysis:
        return "image reçue (impossible à analyser)"
    parts = [analysis.get("objet") or "image"]
    for label, key in (("catégorie", "categorie"), ("marque", "marque"), ("modèle", "modele"),
                       ("texte visible", "texte_visible"), ("détails", "details")):
        if analysis.get(key):
            parts.append(f"{label}: {analysis[key]}")
    if analysis.get("type"):
        parts.append(f"type: {analysis['type']}")
    return " | ".join(parts)


# -------------------------------------------- Retrouver le produit du catalogue
_STOP = {"de", "du", "des", "la", "le", "les", "un", "une", "et", "en", "pour", "avec", "sans", "a", "au",
         "aux", "sur", "pc", "the", "and", "new", "neuf", "noir", "blanc", "gris"}


def _tokens(text):
    return {t for t in re.findall(r"[a-z0-9]+", (text or "").lower().replace("é", "e").replace("è", "e"))
            if len(t) > 1 and t not in _STOP}


def match_products(products, analysis_text, limit=3):
    """
    Classe les produits du catalogue selon leur ressemblance avec le texte donné
    (nom, marque, modèle...). Renvoie [(produit, score)] du plus probable au moins probable.
    """
    wanted = _tokens(analysis_text)
    if not wanted:
        return []
    scored = []
    for p in products:
        name_t = _tokens(p.get("name"))
        other_t = _tokens(f"{p.get('category') or ''} {p.get('description') or ''} {p.get('ad_keywords') or ''}")
        score = 3 * len(wanted & name_t) + len(wanted & other_t)
        # Un numéro de modèle (ex: 15s, x540, a54) qui correspond vaut beaucoup
        score += 4 * sum(1 for t in wanted & name_t if re.search(r"\d", t) and re.search(r"[a-z]", t))
        if score > 0:
            scored.append((p, score))
    scored.sort(key=lambda x: -x[1])
    return scored[:limit]
