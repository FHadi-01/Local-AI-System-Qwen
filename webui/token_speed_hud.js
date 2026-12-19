(() => {
  if (window.__localAiSpeedHudInstalled) return;
  window.__localAiSpeedHudInstalled = true;

  const host = document.createElement('div');
  host.id = 'local-ai-token-speed-hud';
  host.style.cssText = 'position:fixed;z-index:2147483647;right:18px;bottom:88px;pointer-events:auto';
  const root = host.attachShadow({ mode: 'open' });
  root.innerHTML = `
    <style>
      .bar { display:flex; align-items:center; gap:9px; padding:7px 10px; border:1px solid #383838; border-radius:8px;
        background:rgba(24,24,24,.96); color:#dedede; box-shadow:0 4px 14px rgba(0,0,0,.2); font:500 11px/1 system-ui,sans-serif; }
      .speed { color:#f5f5f5; font:600 11px/1 ui-monospace,Consolas,monospace; white-space:nowrap; }
      .sep { width:1px; height:14px; background:#444; }
      a { color:#c7c7c7; text-decoration:none; white-space:nowrap; }
      a:hover { color:#fff; }
      @media (max-width:600px) { .bar { padding:7px 8px; gap:7px; } }
    </style>
    <div class="bar" role="group" aria-label="AI speed and system monitor">
      <span class="speed">-- tok/s</span><span class="sep"></span>
      <a href="/static/local-ai-system-monitor.html?v=8" target="_blank" rel="noopener">G.W.E.N. 2.0 · Analytics</a>
    </div>`;

  const mount = () => { if (!host.isConnected) (document.body || document.documentElement).appendChild(host); };
  mount();
  new MutationObserver(mount).observe(document.documentElement, { childList: true });

  // Dashboard workflow cards return to chat with a prepared, unsent task prompt.
  const workflowPrompts={research:'Deep research: investigate the topic thoroughly, use reliable sources, compare evidence, cite URLs, and state uncertainty.\n\n',coding:'Coding task: clarify requirements, outline an implementation, then provide complete usable code.\n\n',debug:'Debug this issue: inspect the symptoms and evidence, identify the root cause, propose a minimal fix, and explain how to verify it.\n\n',review:'Review the code for correctness, security, maintainability, and missing tests. Prioritize actionable findings with file and line references where possible.\n\n',plan:'Create a practical project plan with ordered steps, dependencies, milestones, and risks.\n\n',explain:'Explain the topic clearly, define unfamiliar terms, and include a concrete example.\n\n'};
  const applyWorkflow=()=>{const key=new URLSearchParams(location.search).get('gwen-task');if(!key||!workflowPrompts[key])return;const input=document.querySelector('#chat-input');if(!input)return;const prefix=workflowPrompts[key];if(input.isContentEditable)input.textContent=prefix+input.textContent;else{const setter=Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value')?.set||Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value')?.set;if(setter)setter.call(input,prefix+(input.value||''));else input.value=prefix+(input.value||'');}input.dispatchEvent(new Event('input',{bubbles:true}));history.replaceState({},'',location.pathname);};
  new MutationObserver(applyWorkflow).observe(document.documentElement,{subtree:true,childList:true});
  setTimeout(applyWorkflow,500);

  // Prepare a research request in the composer; never send it automatically.
  const attachResearchButton = () => {
    const input = document.querySelector('#chat-input');
    const model = document.querySelector('#model-selector-model-button');
    const slot = model?.parentElement;
    if (!input || !model || !slot || slot.querySelector('[data-gwen-tools]')) return;
    const wrap = document.createElement('div');
    wrap.dataset.gwenTools = 'true';
    wrap.style.cssText = 'position:relative;display:inline-flex;align-items:center;margin-right:4px';
    const button = document.createElement('button');
    button.type = 'button'; button.textContent = 'Tools'; button.title = 'Choose a task mode';
    const modelChevron = model.querySelector('svg:last-of-type');
    if (modelChevron) {
      const chevron = modelChevron.cloneNode(true);
      chevron.setAttribute('aria-hidden', 'true');
      button.appendChild(chevron);
    } else {
      const chevron = document.createElementNS('http://www.w3.org/2000/svg','svg');
      chevron.setAttribute('viewBox','0 0 24 24'); chevron.setAttribute('width','16'); chevron.setAttribute('height','16');
      chevron.setAttribute('fill','none'); chevron.setAttribute('stroke','currentColor'); chevron.setAttribute('stroke-width','1.8');
      chevron.setAttribute('aria-hidden','true');
      chevron.innerHTML='<path d="m6 9 6 6 6-6"/>';
      button.appendChild(chevron);
    }
    // Reuse the actual model selector's classes so font, size, spacing and hover
    // behavior stay identical to the native Qwen control.
    button.className = model.className;
    button.setAttribute('aria-haspopup', 'menu'); button.setAttribute('aria-expanded', 'false');
    const menu = document.createElement('div');
    menu.setAttribute('role', 'menu');
    menu.style.cssText = 'display:none;position:fixed;z-index:2147483647;box-sizing:border-box;width:320px;max-width:calc(100vw - 16px);padding:4px;border:1px solid #383838;border-radius:14px;background:#262626;color:#d1d1d1;box-shadow:0 10px 30px rgba(0,0,0,.35);font-family:Arial,Helvetica,sans-serif;font-size:13px;line-height:18px';
    const modes = [
      ['Deep research','Investigate this topic thoroughly. Search for reliable sources, compare findings, cite links, and explain uncertainty.\n\n'],
      ['Coding','Help me implement this coding task. Outline the approach, then provide complete, usable code.\n\n'],
      ['Debug','Debug this problem. Find the likely cause, explain the reasoning, and propose a verifiable fix.\n\n'],
      ['Code review','Review the code for correctness, security, maintainability, and missing tests. Prioritize actionable findings.\n\n'],
      ['Plan','Create a practical plan with ordered steps, dependencies, and risks.\n\n'],
      ['Explain','Explain this clearly, define unfamiliar terms, and give a small example.\n\n'],
      ['Calculate','Calculate this carefully and show the key steps.\n\n']
    ];
    for (const [label,prompt] of modes) {
      const item=document.createElement('button'); item.type='button'; item.textContent=label;
      item.setAttribute('role','menuitem');
      item.style.cssText='display:flex;align-items:center;box-sizing:border-box;width:100%;height:32px;padding:0 10px;border:0;border-radius:9px;background:transparent;color:#dedede;text-align:left;font-family:Arial,Helvetica,sans-serif;font-size:13px;font-weight:500;line-height:18px;white-space:nowrap;cursor:pointer';
      item.onmouseenter=()=>item.style.background='var(--ui-menu-hover,#ffffff14)'; item.onmouseleave=()=>item.style.background='transparent';
      item.onclick=()=>{menu.style.display='none';button.setAttribute('aria-expanded','false');input.focus();if(input.isContentEditable){input.textContent=prompt+input.textContent;}else{const setter=Object.getOwnPropertyDescriptor(Object.getPrototypeOf(input),'value')?.set;if(setter)setter.call(input,prompt+input.value);else input.value=prompt+input.value;}input.dispatchEvent(new Event('input',{bubbles:true}));};
      menu.appendChild(item);
    }
    const syncStyle = () => {
      const modelStyle = getComputedStyle(model);
      const labelStyle = getComputedStyle(model.querySelector('span') || model);
      button.style.cssText = `display:inline-flex;align-items:center;justify-content:center;gap:6px;height:${model.offsetHeight || 36}px;padding:0 8px;border:0;border-radius:10px;background:transparent;color:${labelStyle.color};font-family:${labelStyle.fontFamily};font-size:${labelStyle.fontSize};font-weight:${labelStyle.fontWeight};line-height:${labelStyle.lineHeight};white-space:nowrap;cursor:pointer;opacity:${modelStyle.opacity};outline:none`;
    };
    syncStyle();
    button.addEventListener('click',e=>{e.preventDefault();e.stopPropagation();const open=menu.style.display==='none';if(open){const rect=button.getBoundingClientRect();const width=Math.min(320,innerWidth-16);menu.style.left=`${Math.max(8,Math.min(rect.right-width,innerWidth-width-8))}px`;menu.style.top=`${rect.bottom+8}px`;menu.style.bottom='auto';}menu.style.display=open?'block':'none';button.setAttribute('aria-expanded',String(open));});
    document.addEventListener('click',e=>{if(!wrap.contains(e.target)&&!menu.contains(e.target)){menu.style.display='none';button.setAttribute('aria-expanded','false');}});
    wrap.append(button); document.body.appendChild(menu); slot.insertBefore(wrap,model);
    new MutationObserver(syncStyle).observe(model,{attributes:true,attributeFilter:['class','style']});
  };  attachResearchButton();
  new MutationObserver(attachResearchButton).observe(document.body, {childList:true, subtree:true});

  const originalFetch = window.fetch;
  const speed = root.querySelector('.speed');
  const update = (state, value, note, model='', extra={}) => {
    speed.textContent = value;
    try { localStorage.setItem('local_ai_hud_speed', JSON.stringify({state, value, note, model, ...extra, updated: Date.now()})); } catch {}
  };
  const modelName = () => String(document.querySelector('#model-selector-model-button')?.textContent || 'Local model').trim().split('/').pop();
  const readText = value => {
    if (typeof value === 'string') return value;
    if (Array.isArray(value)) return value.map(readText).join('');
    if (!value || typeof value !== 'object') return '';
    for (const key of ['content','text','output_text','response','delta','message','data','choices']) {
      if (value[key] != null) { const text = readText(value[key]); if (text) return text; }
    }
    return '';
  };
  const addPayload = (data, state) => {
    const text = readText(data.choices?.[0]?.delta?.content ?? data.choices?.[0]?.delta?.reasoning_content ?? data.choices?.[0]?.message?.content ?? data.choices?.[0]?.text ?? data.message?.content ?? data.response ?? data.content ?? data.data ?? data);
    if (text) state.chars += [...text].length;
    if (typeof data.usage?.completion_tokens === 'number') state.tokens = data.usage.completion_tokens;
    if (typeof data.usage?.output_tokens === 'number') state.tokens = data.usage.output_tokens;
    if (typeof data.usage?.eval_count === 'number') state.tokens = data.usage.eval_count;
    if (typeof data.eval_count === 'number') state.tokens = data.eval_count;
    if (typeof data.timings?.predicted_n === 'number') state.tokens = data.timings.predicted_n;
    if (typeof data.eval_duration === 'number' && data.eval_duration > 0) state.duration = data.eval_duration / 1e9;
    if (typeof data.timings?.predicted_ms === 'number' && data.timings.predicted_ms > 0) state.duration = data.timings.predicted_ms / 1000;
    if (typeof data.usage?.eval_duration === 'number' && data.usage.eval_duration > 0) state.duration = data.usage.eval_duration / 1e9;
    if (typeof data.prompt_eval_count === 'number') state.promptTokens = data.prompt_eval_count;
    if (typeof data.timings?.prompt_n === 'number') state.promptTokens = data.timings.prompt_n;
    if (typeof data.prompt_eval_duration === 'number' && data.prompt_eval_duration > 0) state.promptDuration = data.prompt_eval_duration / 1e9;
    if (typeof data.timings?.prompt_ms === 'number' && data.timings.prompt_ms > 0) state.promptDuration = data.timings.prompt_ms / 1000;
    if (typeof data.usage?.prompt_eval_count === 'number') state.promptTokens = data.usage.prompt_eval_count;
    if (typeof data.usage?.prompt_eval_duration === 'number' && data.usage.prompt_eval_duration > 0) state.promptDuration = data.usage.prompt_eval_duration / 1e9;
  };

  const isChatRequest = (url, method) => {
    if (method !== 'POST') return false;
    try {
      const path = new URL(url, location.href).pathname;
      return /\/api\/(?:chat(?:\/completions)?|v\d+\/chat\/completions|v\d+\/(?:chats\/[^/]+\/runs(?:\/resume)?|runs))(?:\/|$)/i.test(path);
    } catch { return false; }
  };

  const readEventStream = async (body, state) => {
    const reader = body.getReader();
    const decoder = new TextDecoder();
    let pending = '';
    const consume = line => {
      const payload = (line.startsWith('data:') ? line.slice(5) : line).trim();
      if (!payload || payload === '[DONE]') return;
      try { addPayload(JSON.parse(payload), state); } catch {}
    };
    while (true) {
      const {value, done} = await reader.read();
      if (done) break;
      pending += decoder.decode(value, {stream:true});
      const lines = pending.split(/\r?\n/);
      pending = lines.pop() || '';
      lines.forEach(consume);
    }
    pending += decoder.decode();
    if (pending) consume(pending);
  };

  const finish = (state, started, model) => {
    const elapsed = Math.max((performance.now() - started) / 1000, .001);
    const tokens = state.tokens ?? (state.chars ? Math.max(1, Math.round(state.chars / 4)) : 0);
    const duration = state.duration || elapsed;
    const rate = tokens > 0 ? tokens / duration : null;
    const endToEndRate = tokens > 0 ? tokens / elapsed : null;
    const exact = state.tokens != null && state.duration != null;
    if (!state.chars && !state.tokens) return;
    const result = rate ? `${exact ? '' : '~'}${rate.toFixed(1)} tok/s` : 'No rate';
    let sessionOutput = 0;
    try {
      const last = Number(localStorage.getItem('local_ai_session_output_updated')) || 0;
      sessionOutput = Date.now() - last < 12 * 60 * 60 * 1000 ? Number(localStorage.getItem('local_ai_session_output_tokens')) || 0 : 0;
    } catch {}
    if (tokens > 0) sessionOutput += tokens;
    try {
      localStorage.setItem('local_ai_session_output_tokens', String(sessionOutput));
      localStorage.setItem('local_ai_session_output_updated', String(Date.now()));
      const usage=JSON.parse(localStorage.getItem('gwen_token_history')||'[]');
      usage.push({ts:Date.now(),tokens,model,rate,source:exact?'backend':'estimate'});
      localStorage.setItem('gwen_token_history',JSON.stringify(usage.slice(-2000)));
    } catch {}
    const prefill = state.promptTokens && state.promptDuration ? state.promptTokens / state.promptDuration : null;
    update('done', result, rate ? (exact ? 'Backend generated-token count and decode timing' : 'Estimated from generated text and elapsed response time') : 'No generated output text was captured', model,
      {decode_tps:rate, request_tps:endToEndRate, prefill_tps:prefill, output_tokens:sessionOutput, output_tokens_last:tokens, token_source:exact ? 'backend' : 'estimate'});
    // Keep approximate UI-derived rates out of the hardware monitor's decode
    // history. Only Ollama's token count and decode duration are comparable.
    if (rate && exact) {
      try { originalFetch('http://127.0.0.1:8766/inference', {method:'POST', mode:'cors', keepalive:true, headers:{'Content-Type':'application/json'}, body:JSON.stringify({decode_tps:rate})}).catch(()=>{}); } catch {}
    }
  };

  window.fetch = async function(input, init) {
    const url = typeof input === 'string' ? new URL(input, location.href).href : input instanceof URL ? input.href : input?.url || '';
    const method = (init?.method || input?.method || 'GET').toUpperCase();
    const tracked = isChatRequest(url, method);
    const response = await originalFetch.apply(this, arguments);
    if (!tracked || !response.ok || !response.body) return response;

    mount();
    const started = performance.now();
    const model = modelName();
    const state = {chars:0,tokens:null,duration:null,promptTokens:null,promptDuration:null};
    const contentType = response.headers?.get('content-type') || '';
    const isStream = /text\/event-stream|application\/(?:x-)?ndjson/i.test(contentType);
    (async () => {
      const timer = setInterval(() => {
        const elapsed = Math.max((performance.now() - started) / 1000, .15);
        if (state.chars) {
          const estimate = state.chars / 4 / elapsed;
          update('running', `~${estimate.toFixed(1)} tok/s`, 'Live estimate from streamed text', model,
            {decode_tps:estimate,request_tps:estimate,token_source:'estimate'});
        }
      }, 250);
      try {
        if (isStream || /\/api\/v\d+\/chats\/[^/]+\/runs/i.test(url)) {
          await readEventStream(response.clone().body, state);
        } else if (/application\/json/i.test(contentType)) {
          addPayload(await response.clone().json(),state);
        }
      } catch {}
      clearInterval(timer);
      finish(state, started, model);
    })();
    return response;
  };

  // Some Open WebUI builds stream runs through XMLHttpRequest. Observe only
  // chat/run POSTs and parse complete SSE/NDJSON lines as they arrive.
  const xhrOpen = XMLHttpRequest.prototype.open;
  const xhrSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function(method, url) {
    this.__localAiTrack = {method:String(method || 'GET').toUpperCase(), url:String(url || '')};
    return xhrOpen.apply(this, arguments);
  };
  XMLHttpRequest.prototype.send = function() {
    const meta = this.__localAiTrack;
    if (!meta || !isChatRequest(meta.url, meta.method)) return xhrSend.apply(this, arguments);
    const started = performance.now(), model = modelName();
    const state = {chars:0,tokens:null,duration:null,promptTokens:null,promptDuration:null};
    let offset = 0, pending = '';
    const consumeAvailable = final => {
      let text = '';
      try { text = this.responseText.slice(offset); offset = this.responseText.length; } catch { return; }
      pending += text;
      const lines = pending.split(/\r?\n/);
      pending = final ? '' : (lines.pop() || '');
      if (final && lines.length === 0 && text) lines.push(pending);
      for (const line of lines) {
        const payload = (line.startsWith('data:') ? line.slice(5) : line).trim();
        if (!payload || payload === '[DONE]') continue;
        try { addPayload(JSON.parse(payload), state); } catch {}
      }
    };
    this.addEventListener('progress', () => consumeAvailable(false));
    this.addEventListener('load', () => {
      if (this.getResponseHeader('content-type')?.includes('json')) {
        try { addPayload(JSON.parse(this.responseText), state); } catch {}
      } else consumeAvailable(true);
      finish(state, started, model);
    }, {once:true});
    return xhrSend.apply(this, arguments);
  };
  // Fallback for WebUI versions whose response stream is not exposed through
  // fetch/XHR. This uses visible assistant text and clearly marks the rate as estimated.
  let uiRun = null;
  let uiRunSequence = 0;
  const assistantMessage = () => {
    const heading = document.querySelector('#chat-conversation');
    const conversation = heading?.parentElement || document;
    const messages = [...conversation.querySelectorAll('li,[role="listitem"]')];
    const node = messages.reverse().find(item => item.querySelector('[role="heading"],h1,h2,h3,h4'));
    if (!node) return null;
    const copy = node.cloneNode(true);
    copy.querySelectorAll('button,time,[role="button"],svg').forEach(item => item.remove());
    copy.querySelector('[role="heading"],h1,h2,h3,h4')?.remove();
    const text = String(copy.innerText || copy.textContent || '').split(/\n\s*Follow up\s*\n/i)[0].trim();
    return {node,text};
  };
  const beginUiRun = () => {
    uiRun = {started:performance.now(), baseline:assistantMessage()?.node || null, node:null, text:'', changedAt:0, model:modelName(), sequence:++uiRunSequence};
    update('running', 'Generating…', 'Waiting for response text', uiRun.model, {token_source:'ui-estimate'});
    speed.textContent = 'Generating…';
  };
  const recordUiRate = () => {
    if (!uiRun) return;
    const latest = assistantMessage();
    if (latest && latest.node !== uiRun.baseline && latest.text && latest.text !== uiRun.text) {
      uiRun.node = latest.node;
      uiRun.text = latest.text;
      uiRun.changedAt = performance.now();
      const elapsed = Math.max((uiRun.changedAt - uiRun.started) / 1000, .15);
      const estimate = Math.max(.1, [...latest.text].length / 4 / elapsed);
      uiRun.rate = estimate;
      update('running', `~${estimate.toFixed(1)} tok/s`, 'Estimated from visible assistant response text', uiRun.model,
        {decode_tps:estimate,request_tps:estimate,token_source:'ui-estimate'});
      return;
    }
    // A pause can be long while thinking. The Info action appears after completion.
    const complete = uiRun.node?.querySelector('button[id^="info-"]');
    if (complete && uiRun.changedAt && performance.now() - uiRun.changedAt > 850) {
      const completed = uiRun;
      uiRun = null;
      const elapsed = Math.max((completed.changedAt - completed.started) / 1000, .15);
      const tokens = Math.max(1, Math.round([...completed.text].length / 4));
      const rate = completed.rate || tokens / elapsed;
      update('done', `~${rate.toFixed(1)} tok/s`, 'Estimated from visible response text; exact backend token timing unavailable', completed.model,
        {decode_tps:rate,request_tps:rate,output_tokens_last:tokens,token_source:'ui-estimate'});
      try {
        const previous = JSON.parse(localStorage.getItem('local_ai_hud_speed') || '{}');
        const now = Date.now();
        const lastUpdated = Number(localStorage.getItem('local_ai_session_output_updated')) || 0;
        let session = now - lastUpdated < 12 * 60 * 60 * 1000 ? Number(localStorage.getItem('local_ai_session_output_tokens')) || 0 : 0;
        session += tokens;
        localStorage.setItem('local_ai_session_output_tokens', String(session));
        localStorage.setItem('local_ai_session_output_updated', String(now));
        localStorage.setItem('local_ai_hud_speed', JSON.stringify({...previous,output_tokens:session,updated:now}));
      } catch {}
      // Saved Ollama replies retain measured counts and nanosecond durations.
      // Resolve those through the authenticated current-user chat API; never
      // send the session token to the metrics service.
      const messageId = complete.id.slice(5);
      const chatId = location.pathname.match(/^\/c\/([^/]+)/)?.[1];
      (async () => {
        let measured = null;
        if (chatId && messageId) {
          try {
            const token = localStorage.getItem('token');
            const response = await originalFetch(`/api/v1/chats/${encodeURIComponent(chatId)}`, {
              headers: token ? {Authorization:`Bearer ${token}`} : {}, credentials:'same-origin'
            });
            if (response.ok) {
              const chat = await response.json();
              const usage = chat?.chat?.history?.messages?.[messageId]?.usage;
              if (!usage?.incomplete && Number(usage?.eval_count) > 0 && Number(usage?.eval_duration) > 0)
                measured = Number(usage.eval_count) * 1e9 / Number(usage.eval_duration);
            }
          } catch {}
        }
        if (completed.sequence !== uiRunSequence) return;
        if (measured) {
          let current = {};
          try { current = JSON.parse(localStorage.getItem('local_ai_hud_speed') || '{}'); } catch {}
          update('done', `${measured.toFixed(1)} tok/s`, 'Measured from Ollama output tokens and decode duration', completed.model,
            {...current, state:'done', value:`${measured.toFixed(1)} tok/s`, note:'Measured from Ollama output tokens and decode duration', model:completed.model, decode_tps:measured, token_source:'backend'});
        }
        // Temporary chats have no saved chat record to query, so their visible
        // text-rate fallback is only an estimate and must not enter TPS history.
        if (measured) {
          try { originalFetch('http://127.0.0.1:8766/inference',{method:'POST',mode:'cors',keepalive:true,headers:{'Content-Type':'application/json'},body:JSON.stringify({decode_tps:measured})}).catch(()=>{}); } catch {}
        }
      })();
    }
  };
  document.addEventListener('click', event => {
    if (event.target?.closest?.('#send-message-button')) beginUiRun();
  }, true);
  document.addEventListener('submit', event => {
    if (event.target?.querySelector?.('#chat-input')) beginUiRun();
  }, true);
  document.addEventListener('keydown', event => {
    if (event.key === 'Enter' && !event.shiftKey && event.target?.closest?.('#chat-input')) beginUiRun();
  }, true);
  const uiObserver = new MutationObserver(recordUiRate);
  uiObserver.observe(document.documentElement, {subtree:true,childList:true,characterData:true});
  setInterval(recordUiRate, 100);

})();
