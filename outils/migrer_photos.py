"""
outils/migrer_photos.py - Envoie dans Supabase les photos de produits qui sont encore sur ton ordinateur.

À lancer UNE fois, depuis le dossier du projet (avec le .env qui contient tes clés Supabase) :
    python outils/migrer_photos.py
Pour chaque produit dont la photo est dans static/uploads/products, la photo est envoyée dans Supabase
et l'adresse du produit est mise à jour. Les fichiers locaux ne sont pas supprimés.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
os.environ["STORAGE_BACKEND"] = "supabase"

from config import PRODUCT_UPLOAD_DIR, get_supabase  # noqa: E402
from services import storage  # noqa: E402


def main():
    sb = get_supabase()
    rows = sb.table("products").select("id,name,image_url").execute().data or []
    done = skipped = failed = 0
    for p in rows:
        url = p.get("image_url") or ""
        if not url.startswith(storage.PRODUCT_URL_PREFIX):
            skipped += 1
            continue
        path = PRODUCT_UPLOAD_DIR / os.path.basename(url)
        if not path.exists():
            print(f"  fichier introuvable : {path.name} ({p.get('name')}) : à renvoyer depuis la page du produit")
            failed += 1
            continue
        try:
            data, ext, mime = storage.check_image_bytes(path.read_bytes())
            name = path.name
            storage._upload(storage.BUCKET, name, data, mime, public=True)
            sb.table("products").update({"image_url": storage._public_url(storage.BUCKET, name)}).eq("id", p["id"]).execute()
            print(f"  envoyée : {p.get('name')}")
            done += 1
        except Exception as e:  # noqa: BLE001
            print(f"  échec pour {p.get('name')} : {e}")
            failed += 1
    print(f"Terminé : {done} photo(s) envoyée(s), {skipped} produit(s) sans photo locale, {failed} problème(s).")


if __name__ == "__main__":
    main()
