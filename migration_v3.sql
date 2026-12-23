-- CLOSER AI - mise à jour v3 : photos, tri business/personnel, pubs Facebook / Instagram
-- A coller dans Supabase > SQL Editor > New query > Run. Tu peux l'exécuter plusieurs fois sans risque.

-- Produits : mots-clés de la pub (pour reconnaître le produit d'une campagne)
alter table products add column if not exists ad_keywords text;

-- Agent : réglages du tri des messages et des pubs
alter table agent_config add column if not exists business_description text;
alter table agent_config add column if not exists reply_mode text default 'all_business';
alter table agent_config add column if not exists ignored_numbers text;
alter table agent_config add column if not exists ad_phrases text;

-- Conversations : origine (direct / pub) et catégorie (business / personnel)
alter table conversations add column if not exists source text default 'direct';
alter table conversations add column if not exists ad_info jsonb default '{}'::jsonb;
alter table conversations add column if not exists category text default 'business';
create index if not exists idx_conv_category on conversations(category);

-- Messages : image envoyée par le prospect et ce que l'IA y a vu
alter table messages add column if not exists image_url text;
alter table messages add column if not exists image_note text;

-- Droits pour la clé service_role (au cas où)
grant all on all tables in schema public to service_role;
