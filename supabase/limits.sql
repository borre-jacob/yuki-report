-- Yuki Report: limits, so that one member cannot fill the database (audit finding H5).
-- Run once in the Supabase dashboard: SQL Editor → New query → paste → Run. Safe to run again. Needs supabase/schema.sql and
-- supabase/alerts.sql first. It changes no data: it only adds limits and takes one right away.
--
-- Why: the free plan holds 500 MB. When it is full the database turns read-only and nobody can save a track or a
-- favourite. Before this, a member could add any number of favourites, tracks under invented resort names, and points
-- of any size inside a track.

-- 1. The pins table is not used any more (pins became tracks in schema.sql): nobody may write in it
revoke insert, update, delete on public.pins from authenticated;

-- 2. At most 300 favourites per member (the app has about 650 resorts; a member has some tens)
create or replace function public.favourites_limit() returns trigger language plpgsql as $$
begin
  -- The app saves with an upsert, which runs this before Postgres finds the row already there: let those through
  if exists (select 1 from public.favourites where user_id = new.user_id and resort = new.resort) then
    return new;
  end if;
  if (select count(*) from public.favourites where user_id = new.user_id) >= 300 then
    raise exception 'too many favourites';
  end if;
  return new;
end $$;
drop trigger if exists favourites_limit on public.favourites;
create trigger favourites_limit before insert on public.favourites for each row execute function public.favourites_limit();

-- 3. At most 200 tracks per member in all (schema.sql already has 100 per resort, but resort names can be invented)
create or replace function public.tracks_limit() returns trigger language plpgsql as $$
begin
  if (select count(*) from public.tracks where user_id = new.user_id and resort = new.resort) >= 100 then
    raise exception 'too many tracks for this resort';
  end if;
  if (select count(*) from public.tracks where user_id = new.user_id) >= 200 then
    raise exception 'too many tracks';
  end if;
  return new;
end $$;

-- 4. What a track may contain: a list of points [lat, lon, height] (the height may be null or left out), the whole list at
-- most 150 000 characters (3000 points take about 90 000)
create or replace function public.pts_ok(p jsonb) returns boolean language sql immutable as $$
  select jsonb_typeof(p) = 'array'
    and octet_length(p::text) <= 150000
    and not jsonb_path_exists(p, '$[*] ? (!(@.type() == "array" && @.size() >= 2 && @.size() <= 3
      && @[0].type() == "number" && @[1].type() == "number" && @[0] >= -90 && @[0] <= 90 && @[1] >= -180 && @[1] <= 180
      && (@.size() == 2 || @[2].type() == "number" || @[2].type() == "null")))')
$$;
alter table public.tracks drop constraint if exists tracks_pts_ok;
alter table public.tracks add constraint tracks_pts_ok check (public.pts_ok(pts));

-- 5. A powder alert names at most the four areas there are (the list could repeat the same one without end)
alter table public.powder_alerts drop constraint if exists powder_alerts_areas_len;
alter table public.powder_alerts add constraint powder_alerts_areas_len check (cardinality(areas) <= 4);

notify pgrst, 'reload schema';

-- Test the point check after step 4 (changes nothing). Run each line on its own and compare with the answer after the arrow:
--   select public.pts_ok('[[62.1,6.8,1000],[62.2,6.9,null],[62.3,7.0]]');   → true
--   select public.pts_ok('[[62.1,6.8,1000],["a",6.9,null]]');               → false (a text where a number belongs)
--   select public.pts_ok('[[95,6.8,10]]');                                  → false (latitude out of range)
--   select public.pts_ok('[[62.1,6.8,10,5]]');                              → false (four values)
--   select public.pts_ok('[[62.1,6.8,"x"]]');                               → false (the height is text)
--   select public.pts_ok('[5]');                                            → false (not a point)
--   select public.pts_ok('{"a":1}');                                        → false (not a list)
