/* =====================================================================
   Sign-in gate + Supabase connection for the Crop Insurance Database.
   Loaded in <head> of index.html, before the app.
   1. No session            -> send to login.html
   2. Session, not approved -> send to login.html (shows "waiting" or "not approved")
   3. Approved              -> show the app; give it a Supabase-backed data store
   ===================================================================== */
(function () {
  'use strict';
  var CFG = window.CIM_CONFIG || {};
  var root = document.documentElement;
  root.style.visibility = 'hidden';                       // nothing shows until access is confirmed

  function toLogin(state) {
    var q = state ? '?state=' + encodeURIComponent(state) : '';
    var next = location.hash && location.hash.length > 1 ? (q ? '&' : '?') + 'next=' + encodeURIComponent(location.hash) : '';
    location.replace('login.html' + q + next);
  }
  if (!window.supabase || !CFG.SUPABASE_URL || /YOUR-PROJECT-ID/.test(CFG.SUPABASE_URL)) {
    document.addEventListener('DOMContentLoaded', function () {
      root.style.visibility = 'visible';
      document.body.innerHTML = '<div style="max-width:560px;margin:12vh auto;font:16px/1.5 system-ui;padding:0 20px"><h1>Setup needed</h1><p>The Supabase settings in <code>assets/js/config.js</code> have not been filled in yet, or the Supabase library could not load. See step 5 of the setup guide.</p></div>';
    });
    return;
  }

  var client = window.supabase.createClient(CFG.SUPABASE_URL, (CFG.SUPABASE_KEY||CFG.SUPABASE_ANON_KEY), {
    auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: true }
  });
  window.CIM_SUPABASE = client;

  var ready = (async function () {
    var s = await client.auth.getSession();
    var session = s.data && s.data.session;
    if (!session) { toLogin(); throw new Error('signed out'); }
    var p = await client.from('profiles').select('id,email,full_name,office,status,role').eq('id', session.user.id).maybeSingle();
    if (p.error) { toLogin('error'); throw p.error; }
    var prof = p.data;
    if (!prof || prof.status !== 'approved') { toLogin(prof ? prof.status : 'pending'); throw new Error('not approved'); }
    root.style.visibility = 'visible';
    return { session: session, user: session.user, profile: prof };
  })();
  window.CIM_AUTH = ready;
  ready.catch(function () {});

  client.auth.onAuthStateChange(function (event) { if (event === 'SIGNED_OUT') toLogin(); });

  // Re-check access every 10 minutes and when the tab comes back into view, so a
  // removed person is signed out promptly.
  async function recheck() {
    try {
      var a = await ready;
      var p = await client.from('profiles').select('status').eq('id', a.user.id).maybeSingle();
      if (!p.data || p.data.status !== 'approved') { await client.auth.signOut(); toLogin(p.data ? p.data.status : 'denied'); }
    } catch (e) {}
  }
  setInterval(recheck, 10 * 60 * 1000);
  document.addEventListener('visibilitychange', function () { if (!document.hidden) recheck(); });

  /* ---------- account bar: who is signed in, Approvals (admins), Sign out ---------- */
  ready.then(function (a) {
    function bar() {
      var hdr = document.querySelector('header') || document.body;
      var el = document.createElement('div');
      el.className = 'cim-acct';
      el.innerHTML = '<span class="who"></span>' + (a.profile.role === 'admin' ? '<a href="admin.html">Approvals</a>' : '') + '<button type="button">Sign out</button>';
      el.querySelector('.who').textContent = a.profile.full_name || a.profile.email;
      el.querySelector('button').onclick = async function () { await client.auth.signOut(); toLogin(); };
      hdr.appendChild(el);
      var st = document.createElement('style');
      st.textContent = '.cim-acct{display:flex;gap:12px;align-items:center;justify-content:flex-end;font:13px/1.3 Inter,system-ui,sans-serif;padding:4px 0}.cim-acct .who{color:var(--mut,#666)}.cim-acct a,.cim-acct button{font:inherit;color:var(--teal,#0b6b6b);background:none;border:0;padding:0;cursor:pointer;text-decoration:underline}#navAccess,#gateMe{display:none!important}';
      document.head.appendChild(st);
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', bar); else bar();
  }).catch(function () {});

  /* ---------- data store: same calls the app already uses, saved in Supabase ---------- */
  var listeners = { doc: new Map(), coll: new Map() }, channel = null;
  // The app's old built-in team list is replaced by Supabase approval: always report it as "open to
  // every signed-in user", so an approved person is never blocked by it.
  var OPEN_LIST = { on: false, users: {} };
  function snapDoc(path, row) {
    if (path === 'access/list') row = { data: OPEN_LIST };
    return { id: path.split('/').slice(1).join('/'), exists: !!row, data: function () { return row ? row.data : undefined; }, metadata: { hasPendingWrites: false } };
  }
  function ensureChannel() {
    if (channel) return;
    channel = client.channel('app_docs_live')
      .on('postgres_changes', { event: '*', schema: 'public', table: 'app_docs' }, function (msg) {
        var row = msg.new && msg.new.path ? msg.new : null, path = (row || msg.old || {}).path;
        if (!path) return;
        var coll = path.split('/')[0];
        (listeners.doc.get(path) || []).forEach(function (l) { l.cb(snapDoc(path, msg.eventType === 'DELETE' ? null : row)); });
        (listeners.coll.get(coll) || []).forEach(function (l) { l.refresh(); });
      })
      .subscribe();
  }
  function doc(path) {
    var coll = path.split('/')[0];
    return {
      id: path.split('/').slice(1).join('/'),
      get: async function () {
        var r = await client.from('app_docs').select('path,data').eq('path', path).maybeSingle();
        if (r.error) throw r.error; return snapDoc(path, r.data);
      },
      set: async function (data) {
        if (path === 'access/list') return;            // managed on the Approvals page instead
        var r = await client.from('app_docs').upsert({ path: path, coll: coll, data: data });
        if (r.error) throw r.error;
      },
      delete: async function () {
        var r = await client.from('app_docs').delete().eq('path', path);
        if (r.error) throw r.error;
      },
      onSnapshot: function (cb, err) {
        var l = { cb: cb }, arr = listeners.doc.get(path) || [];
        arr.push(l); listeners.doc.set(path, arr); ensureChannel();
        client.from('app_docs').select('path,data').eq('path', path).maybeSingle().then(function (r) {
          if (r.error) { if (err) err(r.error); return; } cb(snapDoc(path, r.data));
        });
        return function () { listeners.doc.set(path, (listeners.doc.get(path) || []).filter(function (x) { return x !== l; })); };
      }
    };
  }
  function collection(name) {
    return {
      doc: function (id) { return doc(name + '/' + id); },
      onSnapshot: function (cb, err) {
        var t = null;
        var l = {
          refresh: function () {
            clearTimeout(t);
            t = setTimeout(async function () {
              var r = await client.from('app_docs').select('path,data').eq('coll', name);
              if (r.error) { if (err) err(r.error); return; }
              cb({ docs: (r.data || []).map(function (row) { return snapDoc(row.path, row); }), metadata: { hasPendingWrites: false } });
            }, 150);
          }
        };
        var arr = listeners.coll.get(name) || []; arr.push(l); listeners.coll.set(name, arr); ensureChannel(); l.refresh();
        return function () { listeners.coll.set(name, (listeners.coll.get(name) || []).filter(function (x) { return x !== l; })); };
      }
    };
  }
  var db = { doc: doc, collection: collection };

  var user = {
    id: async function () { return (await ready).user.id; },
    me: async function () { var a = await ready; return { id: a.user.id, name: a.profile.full_name || a.profile.email, email: a.profile.email }; },
    canEdit: async function () { return (await ready).profile.role === 'admin'; },
    can: async function () { await ready; return true; },
    profiles: async function () { return {}; },
    search: async function () { return []; }
  };

  var downloads = {
    save: async function (o) {
      var b = o.data instanceof Blob ? o.data : new Blob([o.data], { type: 'text/csv' });
      var u = URL.createObjectURL(b), a = document.createElement('a');
      a.href = u; a.download = o.filename; document.body.appendChild(a); a.click(); a.remove();
      setTimeout(function () { URL.revokeObjectURL(u); }, 5000);
      return { status: 'saved' };
    }
  };

  // The app asks for its data store, user info and downloads through window.claude.use(name).
  window.claude = {
    use: async function (name) {
      await ready;
      if (name === 'db') return db;
      if (name === 'user') return user;
      if (name === 'downloads') return downloads;
      return null;
    }
  };
})();
