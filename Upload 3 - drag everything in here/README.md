# AgriSource Crop Insurance Database

Private web app for AgriSource crop insurance agents. Only approved accounts can open it.

The full setup guide (every click, with the text to copy) is the "AgriSource Crop Database: Website Setup Guide" document.

## What's in this folder

| Folder / file | What it is |
|---|---|
| `public/` | The website. Everything in here is what visitors download. |
| `public/index.html` | The database app itself. |
| `public/login.html` | Sign in and Request access page. |
| `public/admin.html` | Approvals page (admins only). |
| `public/assets/js/config.js` | **The only file you edit**: your Supabase Project URL and publishable key. |
| `public/assets/js/auth.js` | Keeps the app hidden until the person is signed in and approved; stores shared data in Supabase. |
| `supabase/01_schema.sql` | Run once in Supabase > SQL Editor. Creates the tables and the security rules. |
| `supabase/02_make_me_admin.sql` | Run once, after you create your own account, to make yourself the first admin. |
| `supabase/03_optional_company_emails_only.sql` | Optional: refuse sign-ups that aren't @agrisourceonline.com. |
| `pipeline/` | Python scripts that rebuild the USDA data files in `public/`. |
| `qa/` | Automatic checks. GitHub runs them every weekday (see `.github/workflows/qa.yml`). |
| `vercel.json` | Tells Vercel to publish the `public/` folder. |

## How access works

1. A new person opens the site, clicks **Request access**, and creates an account.
2. They land on "Waiting for approval". They can't see anything else.
3. An admin opens **Approvals** (top right of the app), clicks **Approve**.
4. The next time that person signs in (or clicks **Check again**), the app opens.

Admins can also pre-approve an email address, so that person gets in as soon as they sign up, and can remove anyone's access at any time (they are signed out within 10 minutes, or immediately on their next page load).

The rules are enforced by the database (Row Level Security), not just by the web page: an unapproved account gets no data back from Supabase even if someone edits the page in their browser.

Note: the USDA reference files in `public/` (yields, prices, maps) are public government data and can be downloaded by anyone who knows the file names. Your team's saved data (shared prices, saved maps, notes, settings) lives in Supabase and is only readable by approved accounts.

## Never put these in this folder

- A Supabase **secret** key (`sb_secret_...`) or **service_role** key.
- Your database password.
- Any password or client personal information.

## Running the checks on your own computer (optional)

```
pip install playwright && python -m playwright install chromium
cd public && python -m http.server 8777 &
cd .. && python qa/qa_signin.py http://localhost:8777/
python qa/qa_sweep.py http://localhost:8777/ qa_sweep.json --quick
```
