-- CLOSER AI - mise à jour v4 : comptes séparés (chaque client a ses propres données)
-- A coller dans Supabase > SQL Editor > New query > Run. Sans risque si tu le relances.
-- Le script de mise à jour remplace automatiquement l'adresse e-mail ci-dessous par la tienne.

alter table products      add column if not exists user_id uuid;
alter table agent_config  add column if not exists user_id uuid;
alter table conversations add column if not exists user_id uuid;

create index if not exists idx_products_user      on products(user_id);
create index if not exists idx_agent_config_user  on agent_config(user_id);
create index if not exists idx_conversations_user on conversations(user_id);

-- Toutes les données existantes deviennent celles de TON compte (le propriétaire)
do $$
declare owner uuid;
begin
  select id into owner from auth.users where lower(email) = lower('kemezerael@gmail.com') limit 1;
  if owner is null then
    raise exception 'Compte introuvable pour kemezerael@gmail.com : remplace cette adresse par celle de ton compte CLOSER AI, puis relance.';
  end if;
  update products      set user_id = owner where user_id is null;
  update agent_config  set user_id = owner where user_id is null;
  update conversations set user_id = owner where user_id is null;
end $$;

grant all on all tables in schema public to service_role;
