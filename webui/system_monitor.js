(() => {
  const $ = id => document.getElementById(id);
  const isNumber = value => typeof value === 'number' && Number.isFinite(value);
  const fmt = (value, digits=0) => isNumber(value) ? Number(value).toFixed(digits) : '--';
  const percent = (value, total) => isNumber(value) && isNumber(total) && total > 0 ? Math.round(value * 100 / total) : null;
  const chartConfig = {
    gpu:{id:'chart-gpu',field:'gpu',threshold:95}, temp:{id:'chart-temp',field:'temp',threshold:85},
    vram:{id:'chart-vram',field:'vram',threshold:90}, cpu:{id:'chart-cpu',field:'cpu',threshold:90},
    ram:{id:'chart-ram',field:'ram',threshold:90}, disk:{id:'chart-disk',field:'disk',threshold:90}, decode:{id:'chart-decode',field:'decode',threshold:null}
  };
  const history = Object.fromEntries(Object.keys(chartConfig).map(key => [key,[]]));
  let range = '1h';
  let refreshing = false, loadingHistory = false, lastSpeedUpdated = 0;

  function renderUsage(){
    let rows=[];try{rows=JSON.parse(localStorage.getItem('gwen_token_history')||'[]')}catch{}
    const now=Date.now(),cut=now-({ '1h':3600000,'6h':21600000,'24h':86400000,'7d':604800000 }[range]||3600000);
    rows=rows.filter(x=>x.ts>=cut);const total=rows.reduce((n,x)=>n+(Number(x.tokens)||0),0),last=rows.at(-1),svg=$('chart-usage-session');
    $('usage-session').textContent=total.toLocaleString();$('usage-last').textContent=last?`${last.tokens.toLocaleString()} tokens`:'--';$('usage-last-model').textContent=last?`${last.model} · ${last.source==='backend'?'measured':'estimated'}`:'No generations in this range';$('usage-rate').textContent=last&&last.rate?`${last.source==='backend'?'':'~'}${last.rate.toFixed(1)} tok/s`:'--';
    if(svg&&rows.length){const vals=rows.map(x=>x.tokens),max=Math.max(1,...vals),pts=vals.map((v,i)=>`${i*480/Math.max(1,vals.length-1)},${64-v/max*56}`).join(' ');svg.innerHTML=`<polyline points="${pts}" fill="none" stroke="#9bbcff" stroke-width="2"/>`;}
  }

  function draw(key) {
    const config = chartConfig[key], svg = $(config.id), values = history[key];
    const width = key === 'decode' ? 960 : 480, height = key === 'decode' ? 90 : 72;
    if (!svg || !values.length) return;
    let dataMin = Math.min(...values), dataMax = Math.max(...values);
    if (isNumber(config.threshold)) { dataMin = Math.min(dataMin,config.threshold); dataMax = Math.max(dataMax,config.threshold); }
    const padding = Math.max((dataMax-dataMin)*.14,key==='decode'?1:2);
    const min = Math.max(0,dataMin-padding), max = dataMax+padding, span = Math.max(1,max-min);
    const y = value => height-8-((value-min)/span)*(height-20);
    const points = values.length === 1
      ? [`0,${y(values[0]).toFixed(1)}`,`${width},${y(values[0]).toFixed(1)}`]
      : values.map((value,index) => `${(index*width/(values.length-1)).toFixed(1)},${y(value).toFixed(1)}`);
    const area = `0,${height} ${points.join(' ')} ${width},${height}`;
    const threshold = isNumber(config.threshold) ? `<line class="threshold" x1="0" y1="${y(config.threshold).toFixed(1)}" x2="${width}" y2="${y(config.threshold).toFixed(1)}"></line>` : '';
    svg.innerHTML = `<polygon class="area" points="${area}"></polygon><polyline class="line" points="${points.join(' ')}"></polyline>${threshold}`;
  }

  async function loadHistory() {
    if (loadingHistory) return;
    loadingHistory = true;
    try {
      const response = await fetch(`http://127.0.0.1:8766/history?range=${range}`,{cache:'no-store'});
      if (!response.ok) throw new Error('history unavailable');
      const data = await response.json();
      for (const [key,config] of Object.entries(chartConfig)) {
        const rows = key === 'decode' ? data.inference : data.samples;
        history[key] = (rows || []).map(row => row[config.field]).filter(isNumber);
        draw(key);
      }
      const hardwareCount = data.samples?.length || 0, inferenceCount = data.inference?.length || 0;
      $('history-status').textContent = `${range} · ${hardwareCount.toLocaleString()} samples · ${inferenceCount} generations`;
    } catch {
      $('history-status').textContent = 'History service offline';
    } finally { loadingHistory = false; }
  }

  function setHazard(key,value) {
    const config = chartConfig[key], svg = $(config.id), card = svg?.closest('.card');
    if (card) card.classList.toggle('warning',isNumber(value) && value >= config.threshold);
  }

  function renderHardware(data) {
    const c=data.cpu||{},g=data.gpu||{},m=data.memory||{},dsk=data.disk||{},net=data.network||{};
    const io=data.disk_io||{},battery=data.battery||{};
    const gpuPct=g.percent,gpuTemp=g.temp_c,vramPct=percent(g.vram_used_mib,g.vram_total_mib);
    $('gpu-util').textContent=fmt(gpuPct); $('gpu-name').textContent=g.name||'NVIDIA GPU';
    $('gpu-temp').textContent=fmt(gpuTemp); $('gpu-clocks').textContent=`Core ${fmt(g.clock_mhz)} MHz / Memory ${fmt(g.memory_clock_mhz)} MHz`;
    $('vram-percent').textContent=fmt(vramPct); $('vram-caption').textContent=`${fmt(g.vram_used_mib)} / ${fmt(g.vram_total_mib)} MiB`;
    $('cpu-util').textContent=fmt(c.percent); $('cpu-caption').textContent=`System-wide CPU / ${fmt(c.cpu_temp_c)} C / ${fmt(c.clock_mhz)} MHz`;
    $('ram-percent').textContent=fmt(m.percent); $('ram-caption').textContent=`${fmt(m.used_gib,1)} / ${fmt(m.total_gib,1)} GB`;
    const diskPct=percent(dsk.used_gib,dsk.total_gib);
    $('disk-percent').textContent=fmt(diskPct); $('disk-caption').textContent=`${fmt(dsk.used_gib,1)} / ${fmt(dsk.total_gib,1)} GB`;
    const fanText=[];
    if(isNumber(c.fans?.cpu_rpm))fanText.push(`CPU ${fmt(c.fans.cpu_rpm)} RPM`);
    if(isNumber(c.fans?.gpu_rpm))fanText.push(`GPU ${fmt(c.fans.gpu_rpm)} RPM`);
    $('fans').textContent=fanText.join(' / ')||'Sensor unavailable';
    const gpuPower=isNumber(g.power_w)?`${fmt(g.power_w)} W`:'--';
    $('gpu-power').textContent=isNumber(g.power_limit_w)?`${gpuPower} / ${fmt(g.power_limit_w)} W limit`:gpuPower;
    $('mode').textContent=c.mode||'Sensor unavailable';
    $('network').textContent=`D ${fmt(net.down_mbps,1)} / U ${fmt(net.up_mbps,1)} Mbps`;
    $('disk-io').textContent=isNumber(io.read_mbps)||isNumber(io.write_mbps)?`Read ${fmt(io.read_mbps,1)} / Write ${fmt(io.write_mbps,1)} MB/s`:'Sensor unavailable';
    const batteryParts=[];
    if(isNumber(battery.percent))batteryParts.push(`${fmt(battery.percent)}%`);
    if(typeof battery.ac_online==='boolean')batteryParts.push(battery.ac_online?'AC connected':'On battery');
    if(battery.charging)batteryParts.push('Charging');
    if(isNumber(battery.seconds_remaining)&&battery.seconds_remaining>0){const h=Math.floor(battery.seconds_remaining/3600),m=Math.floor((battery.seconds_remaining%3600)/60);batteryParts.push(`${h}h ${m}m remaining`);}
    $('battery').textContent=batteryParts.join(' / ')||'--';
    $('fps').textContent=isNumber(data.fps)?`${fmt(data.fps,1)} FPS`:'No FPS source';
    $('vram-free').textContent=isNumber(g.vram_used_mib)&&isNumber(g.vram_total_mib)?`${fmt(g.vram_total_mib-g.vram_used_mib)} MiB available`:'--';
    setHazard('gpu',gpuPct);setHazard('temp',gpuTemp);setHazard('vram',vramPct);setHazard('cpu',c.percent);setHazard('ram',m.percent);setHazard('disk',diskPct);
    const active=data.ollama?.active_models?.[0];
    if(active){
      const size=isNumber(active.size_gib)?`${fmt(active.size_gib,1)} GB model`:'Ollama model loaded';
      $('model-detail').textContent=`${size}${active.context_length?` / ${active.context_length.toLocaleString()} context`:''}`;
      $('gpu-allocation').textContent=isNumber(active.size_vram_gib)?`${fmt(active.size_vram_gib,1)} GB VRAM`:'--';
      $('model-context').textContent=active.context_length?`${Number(active.context_length).toLocaleString()} tokens`:'--';
      if(!$('model-name').dataset.fromStream)$('model-name').textContent=active.name||'Ollama model';
    }else{$('gpu-allocation').textContent='--';$('model-context').textContent='--';}
    const updated=`Updated ${new Date().toLocaleTimeString([],{hour:'numeric',minute:'2-digit',second:'2-digit'})}`;
    $('updated-at').textContent=updated;$('profile-updated-at').textContent=updated;
  }

  function renderSpeed() {
    let s=null;try{s=JSON.parse(localStorage.getItem('local_ai_hud_speed')||'null');}catch{}
    if(!s)return;
    if(s.model){$('model-name').textContent=s.model;$('model-name').dataset.fromStream='true';}
    $('inference-state').textContent=s.state==='running'?'Generating':s.state==='done'?'Last request':'Idle';
    $('inference-dot').classList.toggle('on',s.state==='running');
    $('decode-rate').textContent=s.state==='running'?(s.value||'-- tok/s'):(s.decode_tps?`${s.token_source==='backend'?'':'~'}${fmt(s.decode_tps,1)} tok/s`:'-- tok/s');
    $('prefill-rate').textContent=isNumber(s.prefill_tps)?`${fmt(s.prefill_tps,1)} tok/s`:'-- tok/s';
    $('request-rate').textContent=isNumber(s.request_tps)?`~${fmt(s.request_tps,1)} tok/s`:'-- tok/s';
    let output=0;try{const last=Number(localStorage.getItem('local_ai_session_output_updated'))||0;output=Date.now()-last<12*60*60*1000?Number(localStorage.getItem('local_ai_session_output_tokens'))||0:0;}catch{}
    $('output-tokens').textContent=`${output.toLocaleString()} tokens`;
    $('rate-note').textContent=s.note||'Live estimates are marked with ~. Backend token timings are used when available.';
    lastSpeedUpdated=s.updated||lastSpeedUpdated;
  }

  async function refresh() {
    if(refreshing)return;refreshing=true;
    try{const response=await fetch('http://127.0.0.1:8766/metrics',{cache:'no-store'});if(!response.ok)throw new Error('metrics unavailable');renderHardware(await response.json());$('live-dot').classList.add('on');$('live-label').textContent='LIVE';}
    catch{$('live-dot').classList.remove('on');$('live-label').textContent='OFFLINE';}
    finally{refreshing=false;}
    renderSpeed();renderUsage();
  }

  document.querySelectorAll('nav a').forEach(link=>link.addEventListener('click',()=>document.querySelectorAll('nav a').forEach(item=>item.classList.toggle('active',item===link))));
  document.querySelectorAll('[data-range]').forEach(button=>button.addEventListener('click',()=>{
    range=button.dataset.range;document.querySelectorAll('[data-range]').forEach(item=>item.classList.toggle('active',item===button));loadHistory();
  }));
  $('refresh').addEventListener('click',()=>{refresh();loadHistory();});
  window.addEventListener('storage',renderSpeed);
  window.addEventListener('storage',renderUsage);
  document.addEventListener('visibilitychange',()=>{if(!document.hidden){refresh();loadHistory();}});
  refresh();loadHistory();
  setInterval(refresh,1500);setInterval(renderSpeed,400);setInterval(loadHistory,5000);
})();
