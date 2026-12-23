"""
services/source.py - D'où vient le client ? Publicité Facebook, Instagram ou message direct.

1) API officielle WhatsApp (Meta) : une pub "Click to WhatsApp" envoie un objet `referral`
   (source_url, headline, body, source_id...). C'est la méthode la plus sûre.
2) Sans cet objet (WhatsApp Web / pont Node), on reconnaît les messages pré-remplis des pubs
   (ex : « Bonjour, je suis intéressé par ... », « j'ai vu votre pub sur Facebook ») avec une
   liste de phrases que tu peux compléter dans "Mon agent".
3) Si une pub est reconnue, on cherche le produit annoncé (mots-clés de la pub ou nom du produit).
"""
import re

# Phrases typiques des messages pré-remplis par les pubs "Click to WhatsApp"
DEFAULT_AD_PATTERNS = [
    r"j'?ai vu (votre|ta|cette) (pub|publicit|annonce|vid[ée]o|post)",
    r"(vu|vue|aper[cç]u) (sur|via) (facebook|fb|instagram|insta)",
    r"(votre|ta) (pub|publicit[ée]|annonce) (sur|de) ",
    r"\b(facebook|instagram|insta|fb)\b.*(pub|annonce|publicit)",
    r"(pub|annonce|publicit[ée]).*\b(facebook|instagram|insta|fb)\b",
    r"sponsoris",
    r"plus d'?infos? (sur|concernant|à propos)",
    r"(je suis|je suis très) int[ée]ress[ée]e? par",
    r"je veux (en savoir plus|commander|acheter).*(produit|article|offre)",
    r"is this (still )?available",
]


def _platform(text):
    t = (text or "").lower()
    if "instagram" in t or "insta" in t or "ig.me" in t:
        return "instagram_ad"
    return "facebook_ad"  # les pubs Meta passent par Facebook par défaut


def _custom_patterns(extra):
    pats = []
    for line in (extra or "").splitlines():
        line = line.strip()
        if line:
            pats.append(re.escape(line.lower()))
    return pats


def detect_product(products, *texts):
    """Trouve le produit de la pub : mots-clés de la pub d'abord, puis nom du produit."""
    hay = " ".join(t for t in texts if t).lower()
    if not hay:
        return None
    for p in products:  # 1) mots-clés choisis par le vendeur
        kws = [k.strip().lower() for k in re.split(r"[,\n;]", p.get("ad_keywords") or "") if k.strip()]
        if any(k in hay for k in kws):
            return p
    best = None
    for p in products:  # 2) le nom complet du produit apparaît dans la pub / le message
        name = (p.get("name") or "").strip().lower()
        if len(name) >= 3 and name in hay and (not best or len(name) > len(best["name"])):
            best = p
    if best:
        return best
    # 3) un mot distinctif du nom (marque, modèle) : on garde le produit seulement s'il est le seul à ressembler
    from services.vision import match_products
    ranked = match_products(products, hay, limit=2)
    if ranked and ranked[0][1] >= 3 and (len(ranked) == 1 or ranked[0][1] > ranked[1][1]):
        return ranked[0][0]
    return None


def detect_source(text, products, referral=None, extra_phrases="", is_first_message=True):
    """
    Renvoie {"source": direct|facebook_ad|instagram_ad, "ad_info": {...}, "product": produit|None}.
    referral : dict de l'API Meta (ou None).
    """
    text = text or ""
    if referral:
        url = str(referral.get("source_url") or "")
        info = {k: str(referral.get(k) or "")[:300] for k in ("headline", "body", "source_url", "source_id", "source_type")}
        src = _platform(url + " " + info["headline"])
        prod = detect_product(products, info["headline"], info["body"], url, text)
        return {"source": src, "ad_info": info, "product": prod}

    if is_first_message:
        low = text.lower()
        pats = DEFAULT_AD_PATTERNS + _custom_patterns(extra_phrases)
        if any(re.search(p, low) for p in pats):
            prod = detect_product(products, text)
            return {"source": _platform(low), "ad_info": {"headline": "", "body": text[:300], "source_type": "message"},
                    "product": prod}
    return {"source": "direct", "ad_info": {}, "product": None}
