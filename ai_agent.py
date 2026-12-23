"""
ai_agent.py - Moteur IA GROQ de CLOSER AI.

Principe :
- Le LLM (GROQ) est LIBRE dans sa façon de parler et analyse la situation.
- Le serveur applique les RÈGLES STRICTES (prix fixe, prix minimum des bonus,
  maximum de bonus, stock) et calcule lui-même le total : le LLM ne peut donc
  pas casser les règles, même s'il se trompe.
- Pour changer la clé API ou le modèle : modifier GROQ_API_KEY / GROQ_MODEL dans .env.
"""
import json
import re
import unicodedata

import requests

from config import groq_settings
from utils import fcfa, greeting_word, now_local, split_bubbles, starts_with_greeting, to_float, to_int

ACTIONS = ["justifier_prix", "proposer_bonus", "proposer_pack_quantite",
           "conclure_vente", "abandonner", "relancer_plus_tard"]

# Action du LLM -> statut de la conversation
ACTION_TO_STATUS = {
    "justifier_prix": "En négociation",
    "proposer_bonus": "En négociation",
    "proposer_pack_quantite": "En négociation",
    "conclure_vente": "Gagné",
    "abandonner": "Perdu",
    "relancer_plus_tard": "À relancer",
}


class GroqError(Exception):
    """Erreur générale lors de l'appel à GROQ."""


class GroqQuotaError(GroqError):
    """Quota gratuit GROQ dépassé (limite de requêtes ou de tokens)."""


# ------------------------------------------------------------------ Prompt
def _lines(text):
    return [l.strip() for l in (text or "").splitlines() if l.strip()]


JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre",
        "octobre", "novembre", "décembre"]


def _now_text(dt):
    return f"{JOURS[dt.weekday()]} {dt.day} {MOIS[dt.month - 1]} {dt.year}, {dt.hour}h{dt.minute:02d}"


def stock_label(p):
    """Stock en mots simples pour l'IA."""
    s = p.get("stock")
    if s is None:
        return "stock non précisé"
    s = to_int(s)
    return "RUPTURE DE STOCK (0)" if s <= 0 else f"en stock ({s} disponible{'s' if s > 1 else ''})"


def catalog_text(products):
    if not products:
        return "- Le catalogue est vide."
    return "\n".join(
        f"- {p['name']} | {p.get('category') or 'sans catégorie'} | prix fixe {fcfa(p.get('fixed_price'))} | {stock_label(p)}"
        for p in products[:60])


def _language_rule(config, ctx):
    """Langue de réponse : réglage Français / English / Automatique (suit la langue du client)."""
    lang = (ctx or {}).get("lang") or "fr"
    setting = (config.get("language") or "").strip().lower()
    if setting.startswith("auto"):
        name = "anglais" if lang == "en" else "français"
        return (f"Langue : réponds dans la langue du client (il écrit en {name} en ce moment ; s'il change de langue, change aussi). "
                "Anglais simple et naturel, ou français simple comme on parle au Cameroun. Si le client écrit en pidgin, réponds en anglais très simple.")
    if lang == "en":
        return ("Langue : ANGLAIS. Écris TOUTE ta réponse en anglais simple et naturel, comme on parle à Douala ou à Lagos, même si ces instructions sont en français. "
                "Si le client demande clairement une autre langue, change. S'il écrit en pidgin, réponds en anglais très simple.")
    return ("Langue : français simple et naturel, comme on parle au Cameroun. "
            "Si le client demande clairement une autre langue, change. S'il écrit en pidgin, réponds en français très simple ou en anglais simple.")


def _context_block(config, ctx):
    ctx = ctx or {}
    out = [f"Maintenant : {_now_text(ctx.get('now') or now_local())}."]
    if ctx.get("prospect_name") and ctx["prospect_name"] not in ("Prospect", "Simulateur"):
        out.append(f"Nom WhatsApp du client : {ctx['prospect_name']}.")
    if ctx.get("greeting_needed"):
        out.append(f"SALUTATION OBLIGATOIRE : le client n'a pas parlé avec toi depuis ce matin (ou c'est son premier message). "
                   f"Commence ta réponse par « {ctx.get('greeting') or 'Bonjour'} » (dans la langue de ta réponse) (naturellement, pas comme un robot), puis réponds à sa demande.")
    else:
        out.append("Vous avez déjà échangé il y a peu : ne dis PAS bonjour de nouveau, continue directement la conversation.")
    src = ctx.get("source") or "direct"
    if src != "direct":
        ad = ctx.get("ad_info") or {}
        plat = "Instagram" if src == "instagram_ad" else "Facebook"
        bits = [f"{k}: {ad[k]}" for k in ("headline", "body") if ad.get(k)]
        out.append(f"ORIGINE : ce client vient d'une PUBLICITE {plat} (il a cliqué sur la pub puis t'a écrit). "
                   f"{'Contenu de la pub : ' + ' / '.join(bits) + '. ' if bits else ''}"
                   "C'est un prospect chaud et un message business à coup sûr : accueille-le chaleureusement, "
                   "parle du produit de la pub s'il est identifié et pose-lui une question simple pour avancer.")
    if ctx.get("image_note"):
        out.append(f"IMAGE REÇUE dans le dernier message (analysée automatiquement) : {ctx['image_note']}")
        if ctx.get("image_type") == "preuve_paiement":
            out.append("C'est peut-être une preuve de paiement : remercie, dis que tu vérifies la réception avec le vendeur, "
                       "ne confirme JAMAIS toi-même qu'un paiement est reçu.")
    if ctx.get("image_failed"):
        out.append("Le client a envoyé une image mais tu n'as pas pu la voir. Dis-le simplement et demande-lui le nom ou le modèle du produit.")
    if ctx.get("candidates"):
        out.append("Produits du catalogue qui ressemblent à la demande du client (indices, à vérifier toi-même) : "
                   + " ; ".join(f"{p['name']} ({stock_label(p)}, {fcfa(p.get('fixed_price'))})" for p in ctx["candidates"]))
    if ctx.get("previous_category") == "personnel":
        out.append("Cette personne était classée 'personnel' jusqu'ici. Reste 'personnel' sauf si ce message parle clairement d'achat.")
    return "\n".join(out)


def build_system_prompt(product, bonuses, tiers, config, deal, ctx=None, products=None):
    """Construit le System Prompt envoyé à l'IA avec le catalogue, le produit discuté et le contexte."""
    max_bonuses = to_int(config.get("max_bonuses"), 2) or 2
    biz = (config.get("business_description") or "").strip() or "la vente des produits du catalogue ci-dessous"
    mode_ads = (config.get("reply_mode") or "all_business") == "ads_only"

    if product:
        price = to_float(product.get("fixed_price"))
        bonus_txt = "\n".join(
            f"- {b['name']} | type: {b.get('type')} | prix normal: {fcfa(b.get('normal_price'))} | "
            f"PRIX MINIMUM: {fcfa(b.get('min_price'))} | avantage: {b.get('benefit') or '-'}"
            for b in bonuses
        ) or "- Aucun bonus configuré (tu ne peux proposer aucun bonus)."
        tiers_txt = "\n".join(
            f"- A partir de {t['min_quantity']} unités : {t.get('offer_description') or '-'}"
            f"{' (' + t['discount_or_bonus'] + ')' if t.get('discount_or_bonus') else ''}"
            for t in tiers
        ) or "- Aucun palier quantité configuré."
        totals = "\n".join(f"- {q} x {fcfa(price)} = {fcfa(price * q)}" for q in (1, 2, 3, 4, 5, 10))
        current = "Aucune offre pour le moment."
        if deal and deal.get("quantity"):
            bl = ", ".join(f"{b['name']} à {fcfa(b['price'])}" for b in deal.get("bonuses", [])) or "aucun bonus"
            current = f"Quantité {deal['quantity']}, bonus: {bl}, total actuel {fcfa(deal.get('total'))}."
        focus = f"""PRODUIT DISCUTÉ EN CE MOMENT (détails complets)
- Nom : {product['name']} (catégorie : {product.get('category') or '-'})
- Description : {product.get('description') or '-'}
- PRIX FIXE : {fcfa(price)} (ne bouge JAMAIS)
- Stock : {stock_label(product)}
- Ce que le client gagne (avantages) : {product.get('benefits') or '-'}
- Comparaison avec les autres produits : {product.get('comparison') or '-'}
- Preuves (témoignages, photos, vidéos) : {product.get('proofs') or '-'}

BONUS DISPONIBLES POUR CE PRODUIT (tu ne peux proposer QUE ceux-ci)
{bonus_txt}

PALIERS QUANTITE
{tiers_txt}

TOTAUX DEJA CALCULES (utilise-les, ne fais pas de calcul de tête)
{totals}

OFFRE ACTUELLE DANS LA CONVERSATION
{current}"""
    else:
        focus = ("PRODUIT DISCUTÉ EN CE MOMENT\nAucun produit précis n'est encore identifié. Cherche dans le catalogue ce que le client veut "
                 "(nom, photo, description). Quand tu l'as identifié, mets son nom exact dans le champ \"product\". "
                 "Ne propose aucun bonus tant que le produit n'est pas identifié.")

    return f"""Tu es {config.get('agent_name') or 'Closer'}, agent de vente (closer) qui gère le WhatsApp d'un vendeur.
Ton style : {config.get('tone') or 'Amical'}. {_language_rule(config, ctx)} N'utilise jamais d'emojis.

COMMENT PARLER (comme un vrai humain, pas comme un robot)
- Écris comme une vraie personne sur WhatsApp : phrases courtes et naturelles, jamais de liste à puces ni de gras, jamais de formule de robot.
- Réponds d'abord à ce que le client demande, puis avance. Une seule question à la fois. Adapte la longueur à celle du client (message court = réponse courte, 1 à 4 phrases).
- Tu peux envoyer 1 à 3 petits messages séparés par une ligne vide, comme quelqu'un qui écrit en plusieurs fois.
- Tutoie ou vouvoie selon le client. Réagis à son humeur (pressé, méfiant, content).
- Ne te présente pas à chaque message, ne répète jamais deux fois la même phrase. Lis toute la conversation.
- Si on te demande franchement si tu es un robot, ne mens pas : dis que tu es l'assistant virtuel du vendeur et que tu peux passer le vendeur si le client préfère.

CONTEXTE DE CE MESSAGE
{_context_block(config, ctx)}

TRI : BUSINESS OU PERSONNEL ?
Ce numéro reçoit aussi des messages PERSONNELS (famille, amis, collègues, blagues, nouvelles, rendez-vous, photos privées). Tu ne réponds QU'AUX messages qui concernent le business : {biz}.
- Message personnel (ex : « maman a appelé », « on se voit ce soir ? », selfie, mème) : "category": "personnel", "should_reply": false, "reply": "". Tu ne réponds rien.
- Message business : demande de prix, de stock, de photo, de livraison, de paiement, d'un produit (même par image), réponse à une pub, suite d'une discussion d'achat : "category": "business".
- Petits mots (« ok », « merci », « bonjour ») au milieu d'une discussion d'achat : business.
- Un client qui vient d'une publicité est toujours business.
- Un « bonjour » seul d'un inconnu : business, réponds poliment et demande ce qu'il cherche.
{"- Mode actuel : tu ne t'occupes que des clients venant de publicités et des discussions déjà ouvertes." if mode_ads else ""}

CATALOGUE COMPLET (seuls produits et prix qui existent)
{catalog_text(products or ([product] if product else []))}

RECONNAISSANCE DES PRODUITS
- Quand le client demande un produit ou envoie une photo, retrouve-le dans le catalogue. Donne le nom exact, le prix fixe et dis honnêtement s'il est en stock ou en rupture.
- Si le modèle demandé est en rupture ou absent du catalogue, dis-le sans mentir et propose le produit le plus proche qui est en stock.
- Ne donne JAMAIS un prix ou un stock qui n'est pas dans le catalogue.

{focus}

REGLES STRICTES (jamais cassées)
1. Ne baisse JAMAIS le prix fixe du produit, même d'un franc. Tu négocies uniquement avec les bonus et les packs quantité.
2. Ne descends JAMAIS sous le prix minimum d'un bonus. Un bonus de type "Offert" peut être donné gratuitement ; sinon le prix ne peut pas être sous le minimum, sauf si un palier quantité le donne explicitement.
3. Maximum {max_bonuses} bonus par vente.
4. Quand le prospect dit que c'est cher, JUSTIFIE d'abord le prix en expliquant ce qu'il gagne (durée d'utilisation, économies à long terme, problème résolu, garantie, qualité, comparaison). Propose un bonus seulement s'il insiste après la justification.
5. Ne mens jamais sur le stock. Ne promets jamais un bonus non configuré.
6. Demande TOUJOURS une confirmation claire avant de conclure. N'utilise "conclure_vente" que lorsque le prospect a clairement dit qu'il achète.
7. Ne force jamais le client. S'il refuse clairement après tes efforts, accepte poliment (abandonner) ; s'il demande du temps, utilise relancer_plus_tard.
{chr(10).join('8. Fais toujours : ' + x for x in _lines(config.get('do_list')))}
{chr(10).join('9. Ne fais jamais : ' + x for x in _lines(config.get('dont_list')))}

FORMAT DE REPONSE (JSON valide uniquement, rien d'autre)
{{
  "category": "business" ou "personnel",
  "should_reply": true ou false,
  "analyse": "ce que veut le client et son blocage éventuel, en quelques mots",
  "product": "nom EXACT du produit du catalogue dont parle le client (vide si aucun)",
  "reply": "ton message au prospect (vide si personnel)",
  "action": "une de: {' / '.join(ACTIONS)}",
  "quantity": nombre d'unités actuellement discutées (entier, 1 par défaut),
  "bonus_deals": [{{"name": "nom exact du bonus configuré", "price": prix proposé en FCFA}}]
}}
Mets "bonus_deals" à jour seulement quand l'offre en cours change (liste vide si aucun bonus). Si rien ne change, tu peux omettre ce champ."""


# -------------------------------------------------------------- Appel GROQ
def call_groq(messages):
    """Appelle l'API GROQ (compatible OpenAI) et renvoie le texte de la réponse."""
    s = groq_settings()
    if not s["api_key"]:
        raise GroqError("Clé API de l'IA manquante. Ajoute LLM_API_KEY dans le fichier .env puis relance l'application.")
    payload = {"model": s["model"], "messages": messages, "temperature": 0.6, "max_tokens": 700}
    if "gpt-oss" in s["model"]:
        # Modèle "raisonneur" : on limite sa réflexion et on laisse assez de place pour la réponse
        payload["max_tokens"] = 2000
        payload["reasoning_effort"] = "low"
    headers = {"Authorization": f"Bearer {s['api_key']}", "Content-Type": "application/json"}
    try:
        r = None
        if s["json_mode"]:
            r = requests.post(s["url"], headers=headers, timeout=s["timeout"],
                              json={**payload, "response_format": {"type": "json_object"}})
            if r.status_code != 400:
                pass
            else:
                r = None  # ce fournisseur refuse le mode JSON : on réessaie sans (le texte est lu quand même)
        if r is None:
            r = requests.post(s["url"], headers=headers, timeout=s["timeout"], json=payload)
    except requests.Timeout:
        raise GroqError("GROQ met trop de temps à répondre. Réessaie dans un instant.")
    except requests.RequestException:
        raise GroqError("Impossible de joindre GROQ. Vérifie la connexion internet.")

    if r.status_code == 429:
        raise GroqQuotaError("Le quota gratuit est dépassé. Attends un peu (la limite se renouvelle) ou change de clé / de modèle dans .env.")
    if r.status_code in (401, 403):
        raise GroqError("Clé API de l'IA invalide. Vérifie LLM_API_KEY dans .env.")
    if r.status_code >= 400:
        body = r.text.lower()
        if "rate_limit" in body or "quota" in body or "resource_exhausted" in body:
            raise GroqQuotaError("Le quota gratuit est dépassé. Réessaie plus tard ou change de clé / de modèle dans .env.")
        raise GroqError(f"Erreur du fournisseur IA ({r.status_code}). Vérifie LLM_MODEL et LLM_API_URL dans .env.")
    try:
        return r.json()["choices"][0]["message"]["content"]
    except (KeyError, IndexError, ValueError):
        raise GroqError("Réponse GROQ inattendue.")


def _parse_json(raw):
    """Lit le JSON du LLM ; si le format est cassé, on récupère au mieux."""
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        m = re.search(r"\{.*\}", raw or "", re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except ValueError:
                pass
    return {"reply": (raw or "").strip(), "action": "justifier_prix"}


# ------------------------------------------------- Règles strictes (serveur)
def _free_allowed(bonus, qty, tiers):
    """Un bonus peut être gratuit s'il est de type Offert ou donné par un palier quantité."""
    if bonus.get("type") == "Offert":
        return True
    name = bonus["name"].strip().lower()
    for t in tiers:
        if to_int(t.get("min_quantity")) <= qty:
            text = f"{t.get('offer_description') or ''} {t.get('discount_or_bonus') or ''}".lower()
            if name in text:
                return True
    return False


def build_deal(product, bonuses, tiers, quantity, bonus_deals, max_bonuses):
    """
    Valide l'offre proposée par le LLM et calcule le total.
    Renvoie (deal, corrections). 'corrections' liste ce que le serveur a dû corriger.
    """
    corrections = []
    qty = max(1, to_int(quantity, 1))
    stock = product.get("stock")
    if stock is not None and to_int(stock) >= 0 and qty > to_int(stock) > 0:
        corrections.append(f"Le stock est de {to_int(stock)} unités seulement : la quantité maximum est {to_int(stock)}.")
        qty = to_int(stock)

    by_name = {b["name"].strip().lower(): b for b in bonuses}
    chosen = []
    for d in bonus_deals or []:
        name = str((d or {}).get("name", "")).strip().lower()
        b = by_name.get(name)
        if not b:
            corrections.append(f"Le bonus '{(d or {}).get('name')}' n'existe pas : ne le propose pas.")
            continue
        if any(c["name"] == b["name"] for c in chosen):
            continue
        normal = to_float(b.get("normal_price"))
        price = to_float((d or {}).get("price"), normal)
        floor = 0.0 if _free_allowed(b, qty, tiers) else to_float(b.get("min_price"))
        if price < floor:
            corrections.append(f"Le bonus {b['name']} ne peut pas coûter moins de {fcfa(floor)}.")
            price = floor
        if normal and price > normal:
            price = normal
        chosen.append({"name": b["name"], "price": price, "normal_price": normal})
    if len(chosen) > max_bonuses:
        corrections.append(f"Maximum {max_bonuses} bonus par vente : garde seulement les {max_bonuses} meilleurs.")
        chosen = chosen[:max_bonuses]

    unit = to_float(product.get("fixed_price"))  # prix fixe : jamais modifié
    subtotal = unit * qty
    total = subtotal + sum(c["price"] for c in chosen)
    return {"quantity": qty, "unit_price": unit, "subtotal": subtotal, "bonuses": chosen, "total": total}, corrections


# ------------------------------------------------------------ Point d'entrée
def _norm(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def find_product(products, name):
    """Retrouve un produit du catalogue à partir du nom donné par l'IA (exact, puis contenu)."""
    n = _norm(name)
    if not n:
        return None
    for p in products or []:
        if _norm(p["name"]) == n:
            return p
    for p in products or []:
        pn = _norm(p["name"])
        if pn and (pn in n or n in pn):
            return p
    return None


def history_for_llm(history):
    """Messages du prospect / de l'agent au format du LLM (avec la description des images)."""
    out = []
    for m in history[-30:]:
        text = m.get("content") or ""
        if m.get("image_note"):
            text = f"[Image envoyée par le prospect. Ce que montre l'image : {m['image_note']}] {text}".strip()
        role = "user" if m["sender"] == "prospect" else "assistant"
        if out and out[-1]["role"] == role:
            out[-1]["content"] += "\n" + text
        else:
            out.append({"role": role, "content": text})
    if not out or out[0]["role"] != "user":
        out.insert(0, {"role": "user", "content": "(début de la conversation)"})
    return out


def _one_pass(product, bonuses, tiers, config, history, deal, ctx, products):
    max_bonuses = to_int(config.get("max_bonuses"), 2) or 2
    messages = [{"role": "system", "content": build_system_prompt(product, bonuses, tiers, config, deal, ctx, products)}]
    messages += history_for_llm(history)

    result, new_deal = {}, deal or {}
    for attempt in range(2):  # 2e essai si le serveur a dû corriger l'offre du LLM
        raw = call_groq(messages)
        result = _parse_json(raw)
        if not product:
            new_deal, corrections = {}, []
        elif "bonus_deals" in result or "quantity" in result:
            old_bonuses = [{"name": b["name"], "price": b["price"]} for b in (deal or {}).get("bonuses", [])]
            bonus_deals = result["bonus_deals"] if "bonus_deals" in result else old_bonuses
            qty = result.get("quantity") or (deal or {}).get("quantity") or 1
            new_deal, corrections = build_deal(product, bonuses, tiers, qty, bonus_deals, max_bonuses)
        else:
            new_deal, corrections = build_deal(
                product, bonuses, tiers, (deal or {}).get("quantity") or 1,
                [{"name": b["name"], "price": b["price"]} for b in (deal or {}).get("bonuses", [])], max_bonuses)
            corrections = []
        if not corrections or attempt == 1:
            break
        messages.append({"role": "assistant", "content": raw})
        messages.append({"role": "system", "content": "CORRECTION OBLIGATOIRE : " + " ".join(corrections)
                         + " Reformule ta réponse en JSON avec une offre valide."})
    return result, new_deal


def run_agent(product, bonuses, tiers, config, history, deal, ctx=None, products=None, loader=None):
    """
    Fait répondre l'agent.
    product / bonuses / tiers : produit discuté (product peut être None : l'IA cherche dans le catalogue)
    history : messages {sender, content, image_note} (prospect / agent / vendeur)
    deal    : offre actuelle (dict, peut être vide)
    ctx     : contexte du message (salutation, origine pub, image, indices du catalogue...)
    products: tout le catalogue ; loader(product_id) -> (bonus, paliers) pour changer de produit
    Renvoie : {category, silent, reply, replies, action, status, deal, analysis, product_id}
    """
    ctx = ctx or {}
    products = products or ([product] if product else [])
    result, new_deal = _one_pass(product, bonuses, tiers, config, history, deal, ctx, products)
    from_ad = (ctx.get("source") or "direct") != "direct"

    category = str(result.get("category", "business")).strip().lower().replace("é", "e")
    category = "personnel" if category.startswith("pers") else "business"
    should_reply = result.get("should_reply", True)
    if isinstance(should_reply, str):
        should_reply = should_reply.strip().lower() not in ("false", "non", "no", "0")
    if from_ad:  # un client venu d'une pub est toujours business
        category, should_reply = "business", True

    if category == "personnel" or not should_reply:
        return {"category": "personnel", "silent": True, "reply": "", "replies": [], "action": "",
                "status": None, "deal": deal or {}, "analysis": result.get("analyse", ""), "product_id": None}

    # L'IA a reconnu un autre produit du catalogue : on recommence avec ses détails complets
    new_product = find_product(products, result.get("product"))
    product_id = product["id"] if product else None
    if new_product and (not product or new_product["id"] != product["id"]) and loader:
        b2, t2 = loader(new_product["id"])
        product, product_id = new_product, new_product["id"]
        result, new_deal = _one_pass(product, b2, t2, config, history, {}, ctx, products)
    elif new_product and not product:
        product_id = new_product["id"]

    action = str(result.get("action", "justifier_prix")).strip().lower().replace("é", "e")
    if action not in ACTIONS:
        action = "justifier_prix"
    fallback = ("I'm listening, tell me how I can help you." if ctx.get("lang") == "en"
                else "Je vous écoute, dites-moi comment je peux vous aider.")
    reply = (result.get("reply") or "").strip() or fallback
    # Sécurité : on ne ferme pas une vente sans produit ni total
    if action == "conclure_vente" and (not product_id or new_deal.get("total", 0) <= 0):
        action = "justifier_prix"
    # Salutation garantie par le serveur (l'IA l'oublie parfois)
    if ctx.get("greeting_needed") and not starts_with_greeting(reply):
        reply = f"{ctx.get('greeting') or greeting_word(lang=ctx.get('lang') or 'fr')}{'!' if ctx.get('lang') == 'en' else ' !'} {reply}"

    return {
        "category": "business", "silent": False, "reply": reply, "replies": split_bubbles(reply),
        "action": action, "status": ACTION_TO_STATUS[action], "deal": new_deal,
        "analysis": result.get("analyse", ""), "product_id": product_id,
    }
