-- Tables de l'agent FanTravel (à exécuter une fois dans Supabase > SQL Editor).
-- Préfixe agent_ pour ne pas se mélanger avec les tables de l'app.
-- Accès réservé à la clé service_role (RLS activé, aucune policy publique).

create table if not exists agent_seen_events (
  id         text primary key,
  platform   text,
  kind       text,
  seen_at    timestamptz not null default now()
);

create table if not exists agent_actions_log (
  id         bigserial primary key,
  created_at timestamptz not null default now(),
  day        date not null,
  event_id   text,
  platform   text,
  kind       text,
  action     text,
  text       text,
  reason     text,
  status     text,
  note       text,
  permalink  text
);
create index if not exists agent_actions_log_day on agent_actions_log (day);

create table if not exists agent_daily_usage (
  day          date primary key,
  claude_calls integer not null default 0,
  cost_usd     numeric(10,4) not null default 0,
  replies      integer not null default 0,
  likes        integer not null default 0,
  dms          integer not null default 0,
  hides        integer not null default 0,
  proposals    integer not null default 0
);

create table if not exists agent_pending_approvals (
  id         text primary key,
  payload    jsonb not null,
  status     text not null default 'waiting',
  created_at timestamptz not null default now(),
  closed_at  timestamptz
);

create table if not exists agent_kv (
  key   text primary key,
  value jsonb
);

alter table agent_seen_events       enable row level security;
alter table agent_actions_log       enable row level security;
alter table agent_daily_usage       enable row level security;
alter table agent_pending_approvals enable row level security;
alter table agent_kv                enable row level security;

-- Nettoyage conseillé de temps en temps :
-- delete from agent_seen_events where seen_at < now() - interval '60 days';
