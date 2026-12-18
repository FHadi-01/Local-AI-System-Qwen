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
      <a href="/static/local-ai-system-monitor.html?v=7" target="_blank" rel="noopener">System monitor</a>
    </div>`;

  const mount = () => { if (!host.isConnected) (document.body || document.documentElement).appendChild(host); };
  mount();
  new MutationObserver(mount).observe(document.documentElement, { childList: true });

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
    } catch {}
    const prefill = state.promptTokens && state.promptDuration ? state.promptTokens / state.promptDuration : null;
    update('done', result, rate ? (exact ? 'Backend generated-token count and decode timing' : 'Estimated from generated text and elapsed response time') : 'No generated output text was captured', model,
      {decode_tps:rate, request_tps:endToEndRate, prefill_tps:prefill, output_tokens:sessionOutput, output_tokens_last:tokens, token_source:exact ? 'backend' : 'estimate'});
    if (rate) {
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
})();
