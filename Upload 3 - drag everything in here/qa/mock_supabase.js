// In-browser stand-in for supabase-js v2, used only for local tests. State lives in localStorage.
(function(){
 const K='mocksb';const L=()=>{try{return JSON.parse(localStorage.getItem(K))||null}catch(e){return null}};
 let S=L()||{users:[],profiles:[],pre:[],docs:{},session:null};const save=()=>localStorage.setItem(K,JSON.stringify(S));
 const uid=()=>'u'+Math.random().toString(36).slice(2,10);
 const me=()=>S.session?S.profiles.find(p=>p.id===S.session.user.id):null;
 const approved=()=>me()?.status==='approved',admin=()=>approved()&&me()?.role==='admin';
 const subs=[];const emit=(type,row,old)=>{for(const s of subs)try{s({eventType:type,new:row||{},old:old||{}})}catch(e){}};
 function q(table){let f=[],ord=null,op='select',payload=null,single=false;
  const api={select(){return api},eq(c,v){f.push([c,v]);return api},order(c,o){ord=[c,o?.ascending!==false];return api},maybeSingle(){single=true;return api},
   upsert(p){op='upsert';payload=p;return api},delete(){op='delete';return api},then(res,rej){return run().then(res,rej)}};
  async function run(){
   if(table==='profiles'){if(!S.session)return{data:single?null:[],error:null};let R=S.profiles.filter(p=>p.id===S.session.user.id||admin());for(const[c,v]of f)R=R.filter(r=>r[c]===v);if(ord)R=R.slice().sort((a,b)=>(a[ord[0]]>b[ord[0]]?1:-1)*(ord[1]?1:-1));return{data:single?(R[0]||null):R,error:null}}
   if(table==='preapproved_emails'){if(!admin())return{data:[],error:op==='select'?null:{message:'new row violates row-level security policy'}};
    if(op==='upsert'){S.pre=S.pre.filter(x=>x.email!==payload.email);S.pre.push({...payload,added_at:new Date().toISOString()});save();return{error:null}}
    if(op==='delete'){for(const[c,v]of f)S.pre=S.pre.filter(x=>x[c]!==v);save();return{error:null}}return{data:S.pre,error:null}}
   if(table==='app_docs'){if(!approved())return op==='select'?{data:single?null:[],error:null}:{error:{message:'new row violates row-level security policy'}};
    if(op==='upsert'){if(payload.coll==='access'&&!admin())return{error:{message:'rls'}};const old=S.docs[payload.path];S.docs[payload.path]={path:payload.path,coll:payload.coll,data:payload.data};save();emit(old?'UPDATE':'INSERT',S.docs[payload.path]);return{error:null}}
    if(op==='delete'){for(const[c,v]of f)if(c==='path'&&S.docs[v]){delete S.docs[v];save();emit('DELETE',null,{path:v})}return{error:null}}
    let R=Object.values(S.docs);for(const[c,v]of f)R=R.filter(r=>r[c]===v);return{data:single?(R[0]||null):R,error:null}}
   return{data:null,error:{message:'unknown table'}}}
  return api}
 const listeners=[];
 window.supabase={createClient(){return{
  auth:{async getSession(){S=L()||S;return{data:{session:S.session}}},
   async signInWithPassword({email,password}){const u=S.users.find(u=>u.email===email.toLowerCase()&&u.password===password);if(!u)return{error:{message:'Invalid login credentials'}};S.session={user:{id:u.id,email:u.email}};save();listeners.forEach(l=>l('SIGNED_IN'));return{data:{session:S.session},error:null}},
   async signUp({email,password,options}){email=email.toLowerCase();if(S.users.some(u=>u.email===email))return{error:{message:'User already registered'}};const id=uid();S.users.push({id,email,password});const pre=S.pre.find(x=>x.email===email);
    S.profiles.push({id,email,full_name:options?.data?.full_name||null,office:options?.data?.office||null,note:options?.data?.note||null,status:pre?'approved':'pending',role:pre?.role||'agent',created_at:new Date().toISOString()});save();return{data:{session:null,user:{id}},error:null}},
   async signOut(){S.session=null;save();listeners.forEach(l=>l('SIGNED_OUT'));return{error:null}},
   onAuthStateChange(cb){listeners.push(cb);return{data:{subscription:{unsubscribe(){}}}}},
   async resetPasswordForEmail(){return{error:null}},async updateUser(){return{error:null}}},
  from:q,
  async rpc(name,args){if(name!=='set_user_status')return{error:{message:'no fn'}};if(!admin())return{error:{message:'Only an admin can do this'}};if(args.target===S.session.user.id)return{error:{message:'You cannot change your own access'}};const p=S.profiles.find(p=>p.id===args.target);p.status=args.new_status;if(args.new_role)p.role=args.new_role;save();return{error:null}},
  channel(){const c={on(_e,_f,cb){subs.push(cb);return c},subscribe(){return c}};return c}
 }}};
 window.__mock={state:()=>S,reset:()=>{localStorage.removeItem(K);S={users:[],profiles:[],pre:[],docs:{},session:null}},
  setStatus:(email,status,role)=>{S=L()||S;const p=S.profiles.find(p=>p.email===email);p.status=status;if(role)p.role=role;save()},
  addUser:(email,pw,status,role,name)=>{S=L()||S;const id=uid();S.users.push({id,email,password:pw});S.profiles.push({id,email,full_name:name||null,status,role:role||'agent',created_at:new Date().toISOString()});save()}};
})();
