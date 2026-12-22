-- Yuki Report: put a backup (tools/backup/backup.sql) back. NOT TESTED YET: try it in an empty test project first.
-- 1. In the new project, run supabase/schema.sql, then supabase/alerts.sql, then supabase/limits.sql.
-- 2. Every member logs in once (the login makes the account). Accounts get new ids, so the data is matched on e-mail.
-- 3. Paste the whole backup file in place of PASTE_THE_BACKUP_HERE below and run this. It can be run again: what is
--    already there is left as it is.
create temp table _b as select $backup$PASTE_THE_BACKUP_HERE$backup$::json as j;
create temp table _map as
  select (u->>'id')::uuid as old_id, a.id as new_id
  from _b, json_array_elements(_b.j->'users') u
  join auth.users a on lower(a.email) = lower(u->>'email');

insert into public.favourites (user_id, resort)
  select m.new_id, f.resort from _b, json_populate_recordset(null::public.favourites, _b.j->'favourites') f
  join _map m on m.old_id = f.user_id
  on conflict do nothing;

insert into public.tracks (id, user_id, resort, kind, shared, pts, drawn, name, grade, note)
  select t.id, m.new_id, t.resort, t.kind, t.shared, t.pts, t.drawn, t.name, t.grade, t.note
  from _b, json_populate_recordset(null::public.tracks, _b.j->'tracks') t
  join _map m on m.old_id = t.user_id
  on conflict do nothing;

insert into public.powder_alerts (user_id, lang, tz, min_cm, areas)
  select m.new_id, a.lang, a.tz, a.min_cm, a.areas
  from _b, json_populate_recordset(null::public.powder_alerts, _b.j->'powder_alerts') a
  join _map m on m.old_id = a.user_id
  on conflict do nothing;

insert into public.powder_sent (user_id, resort, day, sent_on)
  select m.new_id, s.resort, s.day, s.sent_on
  from _b, json_populate_recordset(null::public.powder_sent, _b.j->'powder_sent') s
  join _map m on m.old_id = s.user_id
  on conflict do nothing;

select (select count(*) from _map) as members_found, (select json_array_length(j->'users') from _b) as members_in_backup;
