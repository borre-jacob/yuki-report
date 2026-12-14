-- Yuki Report: the powder alert (tools/alerts/). Run once in the Supabase dashboard: SQL Editor → New query →
-- paste → Run. Safe to run again. Needs supabase/schema.sql (the favourites).
--
-- What is stored: that a member wants the alert, how much snow it takes, for which areas, in which language and time zone, and which powder days at which
-- resorts they have been told about (kept 30 days). All of it goes when the account is deleted.

create table if not exists public.powder_alerts (
  user_id uuid primary key default auth.uid() references auth.users (id) on delete cascade,
  lang    text not null default 'sv' check (lang in ('sv', 'en')),
  tz      text not null default 'Europe/Stockholm' check (char_length(tz) <= 64)
);
create table if not exists public.powder_sent (
  user_id uuid not null references auth.users (id) on delete cascade,
  resort  text not null check (resort ~ '^[a-z0-9]{1,40}$'),
  day     date not null,
  sent_on date not null,
  primary key (user_id, resort, day)
);
-- How many cm of new snow in a day it takes for this member (10 is the app's own limit for powder)
alter table public.powder_alerts add column if not exists min_cm smallint not null default 10 check (min_cm between 10 and 100);
-- Whole areas to be told about, besides the favourite resorts
alter table public.powder_alerts add column if not exists areas text[] not null default '{}'
  check (areas <@ array['japan', 'scandinavia', 'alps', 'namerica']);
alter table public.powder_alerts enable row level security;
alter table public.powder_sent enable row level security;

revoke all on public.powder_alerts, public.powder_sent from anon, authenticated;
grant select, insert, update, delete on public.powder_alerts to authenticated;
drop policy if exists "own powder alert" on public.powder_alerts;
create policy "own powder alert" on public.powder_alerts for all to authenticated
  using (user_id = auth.uid()) with check (user_id = auth.uid());
-- Only the sending worker (with the secret key) reads and writes what has been sent
grant select, delete on public.powder_alerts to service_role;
grant select, insert, delete on public.powder_sent to service_role;

-- Who to mail, with their favourites and what they have already been told. It gives out e-mail addresses, so only
-- the secret key may call it.
drop function if exists public.powder_recipients();
create function public.powder_recipients()
  returns table (user_id uuid, email text, lang text, tz text, min_cm smallint, areas text[], resorts text[], sent text[], last_sent date)
  language sql stable security definer set search_path = public, auth as $$
  select a.user_id, u.email::text, a.lang, a.tz, a.min_cm, a.areas,
    array(select f.resort from public.favourites f where f.user_id = a.user_id),
    array(select s.resort || '|' || s.day from public.powder_sent s where s.user_id = a.user_id and s.day >= current_date - 2),
    (select max(s.sent_on) from public.powder_sent s where s.user_id = a.user_id)
  from public.powder_alerts a join auth.users u on u.id = a.user_id
  where u.email is not null
$$;
revoke all on function public.powder_recipients() from public, anon, authenticated;
grant execute on function public.powder_recipients() to service_role;

notify pgrst, 'reload schema';
