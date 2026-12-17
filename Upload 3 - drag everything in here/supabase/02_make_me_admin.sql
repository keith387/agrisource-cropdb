-- Run this ONCE, after you have created your own account on the login page
-- and confirmed your email. Replace the email address with yours.
-- It approves you and makes you an admin, so you can approve everyone else.

update public.profiles
   set status = 'approved', role = 'admin', decided_at = now()
 where email = lower('YOUR-EMAIL@agrisourceonline.com');

-- Check it worked: this should show one row with status approved and role admin.
select email, status, role from public.profiles where role = 'admin';
