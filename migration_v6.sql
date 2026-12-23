-- CLOSER AI v6 : tout ce qui doit survivre aux redémarrages de l'hébergeur va dans Supabase.
-- À exécuter UNE fois : Supabase > SQL Editor > New query > coller > Run.

-- 1. Session WhatsApp de chaque compte (le pont la relit au démarrage : pas de nouveau QR)
create table if not exists wa_auth (
  session_id text not null,
  key        text not null,
  value      text not null,
  updated_at timestamptz default now(),
  primary key (session_id, key)
);
alter table wa_auth enable row level security;   -- aucune règle publique : seul le serveur (clé secrète) y accède

-- 2. Réglages de l'application (places d'inscription ouvertes)
create table if not exists app_settings (
  key   text primary key,
  value text
);
alter table app_settings enable row level security;

-- 3. Dossiers de photos : produits (publics, affichés dans l'appli) et prospects (privés)
insert into storage.buckets (id, name, public) values ('product-images', 'product-images', true)
  on conflict (id) do nothing;
insert into storage.buckets (id, name, public) values ('chat-images', 'chat-images', false)
  on conflict (id) do nothing;

grant all on all tables in schema public to service_role;
