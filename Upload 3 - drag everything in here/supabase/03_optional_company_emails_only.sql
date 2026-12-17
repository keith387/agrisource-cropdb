-- OPTIONAL. Run only if you want to refuse sign-ups from any email address
-- that is not @agrisourceonline.com. People with other addresses (for example
-- a partner agency) could then never create an account, even with approval.
-- Leave this out if you might approve outside people.

create or replace function public.only_company_emails() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  if lower(new.email) not like '%@agrisourceonline.com' then
    raise exception 'Please sign up with your @agrisourceonline.com email address';
  end if;
  return new;
end $$;

drop trigger if exists only_company_emails on auth.users;
create trigger only_company_emails
  before insert on auth.users
  for each row execute function public.only_company_emails();
