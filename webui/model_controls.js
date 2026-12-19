(() => {
  if (window.__gwenModelControls) return;
  window.__gwenModelControls = true;
  const endpoint = 'http://127.0.0.1:8768';
  const labels = { '4b': 'Qwen 4B', '9b': 'Qwen 9B', fable: 'Fable 4' };
  const host = document.createElement('div');
  host.id = 'gwen-model-controls';
  host.style.cssText = 'position:fixed;right:18px;bottom:47px;z-index:2147483647;font:12px system-ui,sans-serif;color:#eee';
  const shadow = host.attachShadow({mode:'open'});
  shadow.innerHTML = `<style>
    *{box-sizing:border-box}button{font:inherit;cursor:pointer}
    .toggle{background:#202020;border:1px solid #454545;border-radius:8px;color:#eee;padding:8px 12px}
    .panel{display:none;position:absolute;right:0;bottom:42px;width:290px;padding:12px;background:#1a1a1a;border:1px solid #454545;border-radius:10px;box-shadow:0 12px 30px #0009}
    .panel.open{display:block}.title{font-weight:700;margin-bottom:3px}.hint{color:#aaa;font-size:10px;margin-bottom:9px}
    .row{display:flex;align-items:center;gap:7px;padding:7px 0;border-top:1px solid #333}
    .name{flex:1}.state{font-size:10px;color:#aaa;min-width:48px;text-transform:capitalize}
    .state.running{color:#69d9a8}.state.idle{color:#e6c579}.state.offline{color:#e48b8b}
    .action{background:#303030;border:1px solid #555;border-radius:6px;color:#fff;padding:5px 8px}
    .action:disabled{opacity:.4;cursor:wait}.error{color:#f0a0a0;min-height:14px;font-size:10px}
  </style><button class="toggle" type="button" aria-expanded="false">Models ▴</button>
  <div class="panel" role="region" aria-label="Model controls"><div class="title">Model controls</div>
    <div class="hint">Running = loaded · Idle = installed, unloaded · Offline = server unavailable</div>
    <div class="rows"></div><div class="error" role="status"></div></div>`;
  const toggle = shadow.querySelector('.toggle'), panel = shadow.querySelector('.panel');
  const rows = shadow.querySelector('.rows'), error = shadow.querySelector('.error');
  let busy = false;
  async function refresh() {
    if (busy) return;
    try {
      const response = await fetch(endpoint + '/models', {cache:'no-store'});
      if (!response.ok) throw new Error('Controller unavailable');
      const data = await response.json();
      rows.replaceChildren();
      for (const key of ['4b','9b','fable']) {
        const state = data.models[key]?.state || 'offline';
        const row = document.createElement('div'); row.className='row';
        const name=document.createElement('span');name.className='name';name.textContent=labels[key];
        const badge=document.createElement('span');badge.className='state '+state;badge.textContent=state;
        const button=document.createElement('button');button.className='action';button.type='button';
        const action=state==='running'?'stop':'start';button.textContent=action==='start'?'Start':'Stop';
        button.onclick=async()=>{busy=true;button.disabled=true;error.textContent='Working…';try{
          const result=await fetch(endpoint+'/models/'+key+'/'+action,{method:'POST',headers:{'Content-Type':'application/json'}});
          const body=await result.json();if(!result.ok)throw new Error(body.error||'Action failed');error.textContent='';
        }catch(e){error.textContent=e.message||'Action failed';}finally{busy=false;await refresh();}};
        row.append(name,badge,button);rows.append(row);
      }
    } catch(e) { error.textContent='Model controller offline'; }
  }
  toggle.onclick=()=>{const open=!panel.classList.contains('open');panel.classList.toggle('open',open);toggle.setAttribute('aria-expanded',String(open));if(open)refresh();};
  document.addEventListener('click',e=>{if(!host.contains(e.target)&&!e.composedPath().includes(host)){panel.classList.remove('open');toggle.setAttribute('aria-expanded','false');}});
  const mount=()=>{if(!host.isConnected)(document.body||document.documentElement).appendChild(host);};
  mount();new MutationObserver(mount).observe(document.documentElement,{childList:true});
  setInterval(()=>{if(panel.classList.contains('open'))refresh();},5000);
})();
