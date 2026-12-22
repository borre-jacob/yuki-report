-- Yuki Report: backup of the members' data. Only reads, changes nothing.
-- Supabase dashboard → SQL Editor → New query → paste → Run. Copy the one cell of the result and save it as
-- yuki-databas-ÅÅÅÅ-MM-DD.json somewhere private (never in this public repository: it holds the members' e-mail addresses).
-- Restore: tools/backup/restore.sql. The tables themselves come from supabase/schema.sql and supabase/alerts.sql.
select json_build_object(
  'taken_at', now(),
  'users', (select coalesce(json_agg(json_build_object('id', id, 'email', email, 'created_at', created_at)), '[]') from auth.users),
  'favourites', (select coalesce(json_agg(t), '[]') from public.favourites t),
  'tracks', (select coalesce(json_agg(t), '[]') from public.tracks t),
  'pins', (select coalesce(json_agg(t), '[]') from public.pins t),
  'powder_alerts', (select coalesce(json_agg(t), '[]') from public.powder_alerts t),
  'powder_sent', (select coalesce(json_agg(t), '[]') from public.powder_sent t)
) as backup;
