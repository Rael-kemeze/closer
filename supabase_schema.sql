-- CLOSER AI - schéma Supabase (PostgreSQL)
-- A coller dans Supabase > SQL Editor > New query > Run.

create extension if not exists "pgcrypto";

create table if not exists products (
  id uuid primary key default gen_random_uuid(),
  category text,
  name text not null,
  description text,
  image_url text,
  fixed_price numeric not null check (fixed_price > 0),
  stock integer default 0,
  benefits text,
  comparison text,
  proofs text,
  user_id uuid,                         -- compte propriétaire du produit
  ad_keywords text,                     -- mots-clés de la pub (reconnaître le produit d'une campagne)
  created_at timestamptz default now()
);

create table if not exists product_bonuses (
  id uuid primary key default gen_random_uuid(),
  product_id uuid not null references products(id) on delete cascade,
  name text not null,
  normal_price numeric not null default 0,
  min_price numeric not null default 0,
  type text not null default 'Payant' check (type in ('Payant', 'Offert', 'Réduction')),
  benefit text,
  check (min_price <= normal_price)
);

create table if not exists product_quantity_tiers (
  id uuid primary key default gen_random_uuid(),
  product_id uuid not null references products(id) on delete cascade,
  min_quantity integer not null check (min_quantity >= 2),
  offer_description text not null,
  discount_or_bonus text
);

create table if not exists agent_config (
  id uuid primary key default gen_random_uuid(),
  agent_name text default 'Closer',
  tone text default 'Amical',
  do_list text,
  dont_list text,
  language text default 'Français',
  max_bonuses integer default 2,
  user_id uuid,                         -- une config par compte
  business_description text,
  reply_mode text default 'all_business',  -- all_business | ads_only
  ignored_numbers text,
  ad_phrases text
);

create table if not exists conversations (
  id uuid primary key default gen_random_uuid(),
  prospect_name text default 'Prospect',
  prospect_phone text,
  product_id uuid references products(id) on delete set null,
  quantity integer default 1,
  total_amount numeric default 0,
  status text default 'Nouveau' check (status in ('Nouveau', 'En négociation', 'Gagné', 'Perdu', 'À relancer')),
  deal jsonb default '{}'::jsonb,       -- offre en cours (quantité, bonus, total)
  manual boolean default false,         -- true = le vendeur a repris en manuel
  last_action text,                     -- dernière action décidée par l'IA
  user_id uuid,                         -- compte propriétaire de la conversation
  source text default 'direct',         -- direct | facebook_ad | instagram_ad
  ad_info jsonb default '{}'::jsonb,    -- infos de la pub d'origine
  category text default 'business',     -- business | personnel
  created_at timestamptz default now()
);

create table if not exists messages (
  id uuid primary key default gen_random_uuid(),
  conversation_id uuid not null references conversations(id) on delete cascade,
  sender text not null check (sender in ('prospect', 'agent', 'vendeur')),
  content text not null,
  image_url text,
  image_note text,
  created_at timestamptz default now()
);

create index if not exists idx_bonuses_product on product_bonuses(product_id);
create index if not exists idx_tiers_product on product_quantity_tiers(product_id);
create index if not exists idx_messages_conv on messages(conversation_id, created_at);
create index if not exists idx_conv_status on conversations(status);
create index if not exists idx_conv_phone on conversations(prospect_phone);

-- Sécurité : RLS activée. Le serveur Flask utilise la clé service_role (elle contourne la RLS).
-- Sans politique, la clé anon publique ne peut rien lire ni écrire.
alter table products enable row level security;
alter table product_bonuses enable row level security;
alter table product_quantity_tiers enable row level security;
alter table agent_config enable row level security;
alter table conversations enable row level security;
alter table messages enable row level security;

-- Config agent par défaut
insert into agent_config (agent_name, tone, do_list, dont_list, language, max_bonuses)
select 'Closer', 'Amical',
  E'Comprendre\nJustifier le prix par les bénéfices\nRassurer\nProposer des bonus\nProposer des packs quantité\nDemander la confirmation',
  E'Baisser le prix fixe\nMentir sur le stock\nPromettre un bonus non configuré\nDescendre sous le prix minimum d''un bonus\nForcer le client',
  'Français', 2
where not exists (select 1 from agent_config);


-- Comptes séparés : index sur user_id
create index if not exists idx_products_user on products(user_id);
create index if not exists idx_agent_config_user on agent_config(user_id);
create index if not exists idx_conversations_user on conversations(user_id);
