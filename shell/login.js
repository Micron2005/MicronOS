async function go(){
  const p=document.getElementById('p').value;
  const r=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({password:p})});
  if(r.ok){location.reload();return;}
  const d=await r.json().catch(()=>({}));
  document.getElementById('e').textContent=r.status===429?(d.error||'Too many attempts; wait.'):'Incorrect.';
}
document.getElementById('p').addEventListener('keydown',e=>{if(e.key==='Enter')go()});
document.getElementById('go').addEventListener('click',go);
