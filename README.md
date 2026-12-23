# CLOSER AI - Plateforme de closing automatique sur WhatsApp

Flask + Supabase (base de données et connexion) + IA GROQ (ou autre fournisseur gratuit).

## Installation

1. **Supabase** : crée un projet, ouvre *SQL Editor*, colle `supabase_schema.sql` et clique *Run*.
   Si tu vois l'erreur `permission denied for table`, exécute aussi :
   `GRANT ALL ON ALL TABLES IN SCHEMA public TO service_role;`
2. **IA** : crée une clé gratuite sur https://console.groq.com/keys (ou Gemini, Cerebras).
3. **Fichier `.env`** : copie `.env.example` en `.env` et remplis `SUPABASE_URL`, `SUPABASE_ANON_KEY`,
   `SUPABASE_SERVICE_KEY` (du MEME projet) et `LLM_API_KEY`.
4. **Installer** :
   ```
   python3 -m venv venv
   source venv/bin/activate      # Windows : venv\Scripts\activate
   pip install -r requirements.txt
   ```
5. **Lancer** : `python app.py` puis ouvre http://localhost:5000

## Connexion et sécurité
- `/` : page d'accueil publique. Tout le reste (tableau de bord, produits, agent, conversations, simulateur) demande d'être connecté.
- Crée ton compte sur `/register`. Quand c'est fait, mets `ALLOW_SIGNUP=0` dans `.env` et relance : plus personne d'autre ne peut s'inscrire.
- Si Supabase demande la confirmation d'email, clique le lien reçu avant de te connecter
  (désactivable dans Supabase > Authentication > Providers > Email).
- Mots de passe : 8 caractères minimum, avec une lettre et un chiffre. 5 essais ratés par email : blocage 10 minutes.
- `SECRET_KEY` (sessions) est créée automatiquement dans `.env` au premier lancement.
- En production (https), mets `COOKIE_SECURE=1`.
- Pour l'instant, tous les comptes partagent les mêmes données (produits, conversations). La séparation par utilisateur
  (version commerciale multi-comptes) est la prochaine étape : garde donc les inscriptions fermées d'ici là.

## Changer d'IA ou de modèle
Modifie `LLM_API_KEY`, `LLM_API_URL` et `LLM_MODEL` dans `.env` et relance. Exemples dans `.env.example`.
Si le quota gratuit est dépassé, le simulateur affiche un message clair.

## Comment l'agent respecte les règles
- L'IA reçoit toutes les infos du produit, l'historique et les règles, et répond librement avec une action.
- **Le serveur vérifie tout** dans `ai_agent.py > build_deal` : le prix fixe n'est jamais modifié, un bonus ne descend jamais
  sous son prix minimum (sauf type Offert ou palier quantité qui le donne), maximum de bonus (2 par défaut), stock,
  et le total est calculé par le code, pas par l'IA.

## Structure
```
app.py  config.py  ai_agent.py  models.py  icons.py  utils.py
routes/      auth (accueil, connexion), dashboard, products, agent, conversations
services/    chat_service.py, whatsapp.py (fournisseurs)
templates/   home.html (accueil), login.html, pages Jinja2
static/      css/style.css, js/main.js
whatsapp-bridge/   squelette Node (whatsapp-web.js) pour la phase 2
supabase_schema.sql
```

## Phase 2 : vraie connexion WhatsApp
Le webhook `/webhook/whatsapp` utilise le même moteur que le simulateur.
- **API Meta** : `WHATSAPP_PROVIDER=meta` + jetons Meta dans `.env`.
- **Baileys / whatsapp-web.js** : `WHATSAPP_PROVIDER=bridge`, lancer `whatsapp-bridge` (squelette à tester).


## Mise à jour v3 : photos, vision, tri des messages, pubs

1. **Base de données** : dans Supabase > SQL Editor, colle le contenu de `migration_v3.sql` puis Run (sans risque si tu le relances).
2. **Photos des produits** : elles s'envoient depuis le formulaire (changer / supprimer à tout moment). Elles sont gardées dans `static/uploads/products`. En production, mets `STORAGE_BACKEND=supabase` dans `.env` pour les garder dans Supabase Storage.
3. **Images des clients** : l'IA les regarde avec un modèle de vision (`VISION_MODEL`, par défaut `qwen/qwen3.8-27b` sur GROQ), retrouve le produit dans le catalogue et annonce prix et stock. Si le modèle de vision est indisponible, l'agent demande le nom du produit.
4. **Tri business / personnel** : l'agent ne répond qu'aux messages business. Les autres sont classés "Personnels" (onglet dans Conversations) et tu peux corriger le tri. Liste de numéros à ne jamais traiter dans "Mon agent".
5. **Bonjour / bonsoir** : dit au premier message et après plus de 6 h de silence ou un nouveau jour (fuseau `TIMEZONE`).
6. **Pubs Facebook / Instagram** : avec l'API officielle Meta, l'objet `referral` de la pub est lu. Avec WhatsApp Web (pont Node), l'agent reconnaît les messages pré-remplis de tes pubs (phrases à renseigner dans "Mon agent") et les mots-clés de pub de chaque produit.

## Mise à jour v4 : comptes séparés (plusieurs clients)

- Chaque personne qui crée un compte a ses propres produits, son agent, ses conversations, ses statistiques et son propre numéro WhatsApp (un QR Code par compte). Personne ne voit les données des autres.
- Ton compte (le propriétaire) est un compte comme les autres, avec tes données : tu peux t'en servir pour tester. Mets ton adresse dans `OWNER_EMAIL` (.env).
- `migration_v4.sql` (à exécuter une fois dans Supabase) ajoute `user_id` aux tables et attribue toutes les données existantes à ton compte.
- Pont WhatsApp : une session par compte (dossier `whatsapp-bridge/auth_info/<identifiant>`), protégé par `BRIDGE_TOKEN` (créé automatiquement dans `.env`, lu aussi par le pont). Nombre maximum de comptes branchés en même temps : `MAX_SESSIONS` (10 par défaut).
- API officielle Meta : un seul numéro, rattaché au compte propriétaire.
- Inscriptions : `ALLOW_SIGNUP=1`. Dans Supabase (Authentication), décide si l'adresse e-mail doit être confirmée.
- L'IA et la vision utilisent la clé du propriétaire (`LLM_API_KEY`) : chaque message de chaque client consomme ton quota.

## v5 : inscriptions contrôlées et langue de l'agent
- Les inscriptions sont fermées par défaut (`ALLOW_SIGNUP=0`). Le propriétaire (`OWNER_EMAIL`) voit une page **Inscriptions** dans le menu : "Autoriser 1 nouvelle personne" ouvre une place ; après l'inscription la porte se referme seule. `ALLOW_SIGNUP=1` = toujours ouvertes. Les places sont gardées dans `signup_state.json`.
- Page **Mon agent** : langue Français, English ou Automatique (suit la langue du client). Aucune migration SQL nécessaire.

## Mise en ligne sur Render
Un seul service Docker (Flask + pont WhatsApp) avec un disque persistant : voir `render.yaml`, `Dockerfile`, `start.sh`.
Plan gratuit non adapté (le service s'endort après 15 min et perd ses fichiers) : prendre une instance payante avec disque.

## v6 : Render gratuit sans perdre WhatsApp ni les photos
- `migration_v6.sql` (à exécuter une fois dans Supabase) crée `wa_auth` (session WhatsApp de chaque compte), `app_settings` (places d'inscription) et les dossiers de photos `product-images` (public) et `chat-images` (privé).
- `STORAGE_BACKEND=supabase` : photos produits, photos des prospects et places d'inscription dans Supabase. `AUTH_STORE=supabase` : le pont WhatsApp relit sa session dans Supabase au démarrage, sans nouveau QR Code.
- `python outils/migrer_photos.py` envoie dans Supabase les photos de produits déjà enregistrées sur ton ordinateur.
- Pour que Render gratuit ne s'endorme pas : un moniteur externe (UptimeRobot) ouvre `https://TON-SITE.onrender.com/health` toutes les 5 minutes.
