"""
services/storage.py - Enregistrement des photos (produits et messages des prospects).

- Photos de produits : dossier static/uploads/products (affichées partout dans l'application).
  En production sur un hébergeur qui efface les fichiers, mets STORAGE_BACKEND=supabase :
  les photos iront dans Supabase Storage (bucket public "product-images", créé automatiquement).
- Photos des prospects : dossier privé uploads/chat (ou bucket privé "chat-images" avec Supabase),
  servi uniquement aux personnes connectées.
Seules les vraies images (JPG, PNG, WEBP, GIF) sont acceptées : on vérifie le contenu, pas le nom.
"""
import base64
import os
import re
import uuid

import requests

from config import CHAT_UPLOAD_DIR, MAX_IMAGE_MB, PRODUCT_UPLOAD_DIR

BUCKET = "product-images"
PRODUCT_URL_PREFIX = "/static/uploads/products/"
CHAT_URL_PREFIX = "/media/chat/"


class ImageError(Exception):
    """Image refusée (message lisible par l'utilisateur)."""


def sniff_type(data):
    """Devine le vrai type de l'image avec ses premiers octets."""
    if data[:3] == b"\xff\xd8\xff":
        return "jpg", "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", "image/png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif", "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    return None, None


def read_upload(file_storage):
    """Lit un fichier envoyé par un formulaire et vérifie que c'est une image acceptable."""
    data = file_storage.read()
    return check_image_bytes(data)


def check_image_bytes(data):
    if not data:
        raise ImageError("Le fichier est vide.")
    if len(data) > MAX_IMAGE_MB * 1024 * 1024:
        raise ImageError(f"L'image est trop lourde (maximum {MAX_IMAGE_MB} Mo).")
    ext, mime = sniff_type(data)
    if not ext:
        raise ImageError("Ce fichier n'est pas une image valide. Utilise une photo JPG, PNG ou WEBP.")
    return data, ext, mime


def _backend():
    return os.getenv("STORAGE_BACKEND", "local").strip().lower()


# ------------------------------------------------------------ Supabase Storage (API REST)
BUCKET_CHAT = "chat-images"   # privé : lu seulement par le serveur
_buckets_ready = set()
TIMEOUT = 20


def _sb():
    from config import Config
    if not Config.SUPABASE_URL or not Config.SUPABASE_KEY:
        raise RuntimeError("Supabase n'est pas configuré")
    return Config.SUPABASE_URL.rstrip("/"), {"apikey": Config.SUPABASE_KEY, "Authorization": f"Bearer {Config.SUPABASE_KEY}"}


def _ensure_bucket(name, public):
    if name in _buckets_ready:
        return
    url, h = _sb()
    try:
        requests.post(f"{url}/storage/v1/bucket", headers=h, json={"id": name, "name": name, "public": public}, timeout=TIMEOUT)
    except requests.RequestException:
        pass  # le téléversement dira si le bucket manque vraiment
    _buckets_ready.add(name)


def _upload(bucket, name, data, mime, public):
    url, h = _sb()
    _ensure_bucket(bucket, public)
    r = requests.post(f"{url}/storage/v1/object/{bucket}/{name}", data=data, timeout=TIMEOUT,
                      headers={**h, "Content-Type": mime, "x-upsert": "true"})
    if r.status_code >= 300:
        raise RuntimeError(f"téléversement refusé ({r.status_code})")


def _public_url(bucket, name):
    return f"{_sb()[0]}/storage/v1/object/public/{bucket}/{name}"


# ------------------------------------------------------------ Produits
def save_product_image(file_storage):
    """Enregistre la photo d'un produit et renvoie son adresse (URL)."""
    data, ext, mime = read_upload(file_storage)
    name = f"{uuid.uuid4().hex}.{ext}"
    if _backend() == "supabase":
        try:
            _upload(BUCKET, name, data, mime, public=True)
            return _public_url(BUCKET, name)
        except Exception:
            # En ligne, un fichier local serait effacé au redémarrage : on le dit clairement plutôt que de le perdre.
            raise ImageError("Impossible d'enregistrer la photo pour le moment. Réessaie dans un instant.")
    PRODUCT_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    (PRODUCT_UPLOAD_DIR / name).write_bytes(data)
    return PRODUCT_URL_PREFIX + name


def delete_product_image(url):
    """Supprime le fichier d'une photo produit (si elle a été envoyée depuis l'application)."""
    if not url:
        return
    try:
        if url.startswith(PRODUCT_URL_PREFIX):
            name = os.path.basename(url)
            if re.fullmatch(r"[0-9a-f]{32}\.(jpg|png|gif|webp)", name):
                p = PRODUCT_UPLOAD_DIR / name
                if p.exists():
                    p.unlink()
        elif f"/object/public/{BUCKET}/" in url:
            name = url.split(f"/object/public/{BUCKET}/", 1)[1].split("?")[0]
            if re.fullmatch(r"[0-9a-f]{32}\.(jpg|png|gif|webp)", name):
                base, h = _sb()
                requests.delete(f"{base}/storage/v1/object/{BUCKET}/{name}", headers=h, timeout=TIMEOUT)
    except Exception:
        pass  # pas grave : au pire un fichier reste dans le stockage


# ------------------------------------------------------ Photos des prospects
def save_chat_image(data, ext):
    name = f"{uuid.uuid4().hex}.{ext}"
    if _backend() == "supabase":
        try:
            _upload(BUCKET_CHAT, name, data, MIME_BY_EXT.get(ext, "image/jpeg"), public=False)
            return CHAT_URL_PREFIX + name
        except Exception:
            pass  # on ne bloque pas la réponse au client : copie locale en secours
    CHAT_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    (CHAT_UPLOAD_DIR / name).write_bytes(data)
    return CHAT_URL_PREFIX + name


MIME_BY_EXT = {"jpg": "image/jpeg", "png": "image/png", "gif": "image/gif", "webp": "image/webp"}


def chat_image_path(name):
    if not re.fullmatch(r"[0-9a-f]{32}\.(jpg|png|gif|webp)", name or ""):
        return None
    p = CHAT_UPLOAD_DIR / name
    return p if p.exists() else None


def load_chat_image(name):
    """(octets, type mime) d'une photo de prospect, sur le disque ou dans Supabase ; None si introuvable."""
    p = chat_image_path(name)
    if p:
        return p.read_bytes(), MIME_BY_EXT[name.rsplit(".", 1)[1]]
    if _backend() == "supabase" and re.fullmatch(r"[0-9a-f]{32}\.(jpg|png|gif|webp)", name or ""):
        try:
            base, h = _sb()
            r = requests.get(f"{base}/storage/v1/object/{BUCKET_CHAT}/{name}", headers=h, timeout=TIMEOUT)
            if r.status_code == 200:
                return r.content, MIME_BY_EXT[name.rsplit(".", 1)[1]]
        except Exception:
            pass
    return None


def data_url_to_bytes(data_url):
    """'data:image/jpeg;base64,xxxx' -> octets (avec contrôle)."""
    m = re.match(r"^data:image/[a-z+.-]+;base64,(.+)$", data_url or "", re.S)
    if not m:
        raise ImageError("Image illisible.")
    try:
        raw = base64.b64decode(m.group(1), validate=False)
    except Exception:
        raise ImageError("Image illisible.")
    return check_image_bytes(raw)
