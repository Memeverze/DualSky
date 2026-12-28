'use strict';
window.dualskyAuth=(()=>{
 const el=id=>document.getElementById(id),gate=el('authGate'),shell=el('dashboardShell');
 let status=null,submitting=false,lastRole=null;
 const viewerTabs=new Set(['overview','coverage','aircraft','history']);
 function allowedTab(tab){return status?.role!=='viewer'||viewerTabs.has(tab)}
 function error(message){el('authError').textContent=message||'';el('authError').classList.toggle('hidden',!message)}
 async function request(path,body,csrf){
   const headers={'Content-Type':'application/json','X-DualSky-Auth':'1'};
   if(csrf)headers['X-DualSky-Token']=csrf;
   const res=await fetch(path,{method:'POST',headers,body:JSON.stringify(body)});
   const data=await res.json();if(!res.ok)throw Error(data.error||'Request rejected');return data;
 }
 async function refresh(){
   try{
     const response=await fetch('/api/auth/status',{cache:'no-store'});
     if(!response.ok)throw Error('Cannot reach the secure dashboard.');
     status=await response.json();
     const role=status.role;
     if(role){
       // Reload on privilege loss so prior admin telemetry isn't left in a shared browser.
       if(lastRole&&lastRole!==role){location.reload();return false}
       lastRole=role;
       gate.classList.add('hidden');shell.classList.remove('hidden');
       el('signOut').classList.toggle('hidden',role==='demo');
       el('signOut').textContent=role==='viewer'?'Viewer · Sign out':'Admin · Sign out';
       el('securityPanel').classList.toggle('hidden',role!=='admin');
       document.querySelectorAll('#nav button').forEach(b=>b.classList.toggle('hidden',!allowedTab(b.dataset.tab)));
       document.querySelectorAll('a[href="/api/aircraft.csv"],#historyCsv').forEach(a=>a.classList.toggle('hidden',role==='viewer'));
       return true;
     }
     if(lastRole){location.reload();return false}
     shell.classList.add('hidden');gate.classList.remove('hidden');
     const setup=!!status.setup;
     el('authTitle').textContent=setup?'Create administrator':'Sign in';
     el('authHint').textContent=setup?'Enter the private setup code from the DualSky console and choose a unique password (4 characters minimum; longer recommended).':status.error||(!status.transport_ok?'Remote administration requires HTTPS. Configure direct TLS on the receiver.':'Use your administrator or read-only viewer account.');
     el('authRoleField').classList.toggle('hidden',setup);
     el('setupCodeField').classList.toggle('hidden',!setup);
     el('confirmPasswordField').classList.toggle('hidden',!setup);
     el('authPassword').autocomplete=setup?'new-password':'current-password';
     el('authForm').classList.toggle('hidden',!status.transport_ok||!!status.error);
     el('authSubmit').textContent=setup?'Create administrator':'Sign in';
     return false;
   }catch(e){if(!lastRole){error(e.message)}return false}
 }
 el('authForm').addEventListener('submit',async e=>{
   e.preventDefault();if(submitting)return;submitting=true;error('');
   el('authSubmit').disabled=true;
   const password=el('authPassword').value;
   try{
     if(status?.setup){
       if(password!==el('confirmPassword').value)throw Error('Passwords do not match.');
       await request('/api/auth/setup',{code:el('setupCode').value.trim(),password});
       await request('/api/auth/login',{role:'admin',password});
     }else await request('/api/auth/login',{role:el('authRole').value,password});
     el('authPassword').value='';el('confirmPassword').value='';el('setupCode').value='';
     location.reload();
   }catch(e){error(e.message)}finally{submitting=false;el('authSubmit').disabled=false}
 });
 el('signOut').onclick=async()=>{try{await request('/api/auth/logout',{},status?.csrf);location.reload()}catch(e){window.alert(e.message)}};
 async function account(disable=false){
   try{
     const role=disable?'viewer':el('accountRole').value;
     if(!confirm(disable?'Disable the viewer account and revoke its sessions?':'Change this account password and revoke its current sessions?'))return;
     await request('/api/auth/account',{role,password:disable?null:el('accountPassword').value,current_password:el('currentPassword').value},status?.csrf);
     el('accountPassword').value='';el('currentPassword').value='';
     if(role==='admin')location.reload();else window.alert(disable?'Viewer disabled.':'Account updated.');
   }catch(e){window.alert(e.message)}
 }
 el('saveAccount').onclick=()=>account();
 el('disableViewer').onclick=()=>account(true);
 el('rotateMetrics').onclick=async()=>{try{if(!confirm('Revoke the previous monitoring token and issue a new one?'))return;const data=await request('/api/auth/metrics',{},status?.csrf);el('metricsToken').value=data.token;el('metricsTokenField').classList.remove('hidden');el('metricsToken').select()}catch(e){window.alert(e.message)}};
 return {refresh,allowedTab};
})();
