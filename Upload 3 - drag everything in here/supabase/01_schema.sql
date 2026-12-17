-- =====================================================================
-- AgriSource Crop Insurance Database: Supabase setup (run once)
-- Paste this whole file into Supabase > SQL Editor > New query > Run.
-- Safe to run again: it only creates what is missing.
-- =====================================================================

-- 1. PROFILES: one row per person who creates an account.
--    status: pending (new), approved (can use the site), denied (blocked)
--    role:   agent (normal user) or admin (can approve people)
create table if not exists public.profiles (
  id          uuid primary key references auth.users (id) on delete cascade,
  email       text not null,
  full_name   text,
  office      text,
  note        text,                       -- "why I need access", typed at sign-up
  status      text not null default 'pending' check (status in ('pending','approved','denied')),
  role        text not null default 'agent'   check (role in ('agent','admin')),
  created_at  timestamptz not null default now(),
  decided_at  timestamptz,
  decided_by  uuid references auth.users (id)
);

-- 2. PRE-APPROVED EMAILS: admins can approve someone before they sign up.
create table if not exists public.preapproved_emails (
  email      text primary key,
  role       text not null default 'agent' check (role in ('agent','admin')),
  added_by   uuid references auth.users (id),
  added_at   timestamptz not null default now()
);

-- 3. APP DATA: everything agents save in the database (clients, notes,
--    scenarios, saved maps, settings, market prices). One row per record.
create table if not exists public.app_docs (
  path        text primary key,            -- e.g. 'clients/abc123' or 'shared/markets'
  coll        text not null,               -- first part of the path, e.g. 'clients'
  data        jsonb not null default '{}'::jsonb,
  updated_at  timestamptz not null default now(),
  updated_by  uuid references auth.users (id) default auth.uid()
);
create index if not exists app_docs_coll_idx on public.app_docs (coll);

-- 4. HELPER CHECKS used by the security rules below.
create or replace function public.is_approved() returns boolean
language sql stable security definer set search_path = public as $$
  select exists (select 1 from public.profiles where id = auth.uid() and status = 'approved');
$$;

create or replace function public.is_admin() returns boolean
language sql stable security definer set search_path = public as $$
  select exists (select 1 from public.profiles where id = auth.uid() and status = 'approved' and role = 'admin');
$$;

-- 5. NEW ACCOUNT -> PROFILE. Runs automatically when someone signs up.
--    Pre-approved emails are approved at once; everyone else waits.
create or replace function public.handle_new_user() returns trigger
language plpgsql security definer set search_path = public as $$
declare pre public.preapproved_emails%rowtype;
begin
  select * into pre from public.preapproved_emails where lower(email) = lower(new.email);
  insert into public.profiles (id, email, full_name, office, note, status, role, decided_at)
  values (
    new.id,
    lower(new.email),
    nullif(new.raw_user_meta_data ->> 'full_name', ''),
    nullif(new.raw_user_meta_data ->> 'office', ''),
    left(nullif(new.raw_user_meta_data ->> 'note', ''), 300),
    case when pre.email is not null then 'approved' else 'pending' end,
    coalesce(pre.role, 'agent'),
    case when pre.email is not null then now() end
  )
  on conflict (id) do nothing;
  return new;
end $$;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created
  after insert on auth.users
  for each row execute function public.handle_new_user();

-- 6. ADMIN ACTIONS (approve, deny, change role). Admins call these from the
--    Approvals page; nobody can change their own status or role.
create or replace function public.set_user_status(target uuid, new_status text, new_role text default null)
returns void language plpgsql security definer set search_path = public as $$
begin
  if not public.is_admin() then raise exception 'Only an admin can do this'; end if;
  if target = auth.uid() then raise exception 'You cannot change your own access'; end if;
  if new_status not in ('pending','approved','denied') then raise exception 'Bad status'; end if;
  if new_role is not null and new_role not in ('agent','admin') then raise exception 'Bad role'; end if;
  update public.profiles
     set status = new_status,
         role = coalesce(new_role, role),
         decided_at = now(),
         decided_by = auth.uid()
   where id = target;
end $$;

-- 7. SECURITY RULES (row-level security). Without these, nothing is protected.
alter table public.profiles           enable row level security;
alter table public.preapproved_emails enable row level security;
alter table public.app_docs           enable row level security;

-- profiles: you can see your own row; admins see everyone. No direct edits
-- (changes go through set_user_status above).
drop policy if exists "read own profile or admin" on public.profiles;
create policy "read own profile or admin" on public.profiles
  for select to authenticated using (id = auth.uid() or public.is_admin());

-- pre-approved emails: admins only.
drop policy if exists "admins manage preapproved" on public.preapproved_emails;
create policy "admins manage preapproved" on public.preapproved_emails
  for all to authenticated using (public.is_admin()) with check (public.is_admin());

-- app data: approved users read and write; settings under 'access/' are admin-only to change.
drop policy if exists "approved read app data" on public.app_docs;
create policy "approved read app data" on public.app_docs
  for select to authenticated using (public.is_approved());

drop policy if exists "approved add app data" on public.app_docs;
create policy "approved add app data" on public.app_docs
  for insert to authenticated with check (public.is_approved() and (coll <> 'access' or public.is_admin()));

drop policy if exists "approved change app data" on public.app_docs;
create policy "approved change app data" on public.app_docs
  for update to authenticated using (public.is_approved() and (coll <> 'access' or public.is_admin()))
  with check (public.is_approved() and (coll <> 'access' or public.is_admin()));

drop policy if exists "approved delete app data" on public.app_docs;
create policy "approved delete app data" on public.app_docs
  for delete to authenticated using (public.is_approved() and (coll <> 'access' or public.is_admin()));

-- keep updated_at / updated_by current on every save
create or replace function public.touch_app_doc() returns trigger
language plpgsql as $$
begin new.updated_at = now(); new.updated_by = auth.uid(); return new; end $$;
drop trigger if exists app_docs_touch on public.app_docs;
create trigger app_docs_touch before insert or update on public.app_docs
  for each row execute function public.touch_app_doc();

-- 8. LIVE UPDATES: lets every open copy of the site see changes within a second or two.
do $$ begin
  alter publication supabase_realtime add table public.app_docs;
exception when duplicate_object then null; end $$;

-- 9. The app's built-in team list is replaced by the approval system above,
--    so tell the app that every approved user may enter.
insert into public.app_docs (path, coll, data)
values ('access/list', 'access', '{"on": false, "users": {}}'::jsonb)
on conflict (path) do nothing;

-- 10. Who may call what.
revoke all on function public.set_user_status(uuid, text, text) from public, anon;
grant execute on function public.set_user_status(uuid, text, text) to authenticated;
grant execute on function public.is_approved() to authenticated;
grant execute on function public.is_admin() to authenticated;

-- 11. Table access for signed-in users (the security rules above still decide
--     which rows each person can see or change). Listed explicitly in case your
--     project doesn't expose new tables automatically.
grant usage on schema public to authenticated;
grant select on public.profiles to authenticated;
grant select, insert, update, delete on public.preapproved_emails to authenticated;
grant select, insert, update, delete on public.app_docs to authenticated;
