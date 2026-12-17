// ---------------------------------------------------------------------
// Supabase connection. Paste your two values from Supabase
// (setup guide, step 5):
//   SUPABASE_URL  = Project Settings > Data API > Project URL
//   SUPABASE_KEY  = Project Settings > API Keys > Publishable key
//                   (starts with sb_publishable_ ; an older project's
//                    "anon public" key also works)
// Both values are meant to be public: the database security rules
// (supabase/01_schema.sql) are what keep the data private.
// NEVER put a "secret" (sb_secret_...) or "service_role" key here.
// ---------------------------------------------------------------------
window.CIM_CONFIG = {
  SUPABASE_URL: 'https://ynusoziakdzbqeherbrp.supabase.co',
  SUPABASE_KEY: 'sb_publishable_PZvpHCUCZ0tLXUD7MPBwTg_Ja_lkLag',
  COMPANY: 'AgriSource',
  SITE_NAME: 'Crop Insurance Database'
};
