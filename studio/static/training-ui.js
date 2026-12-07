import {userErrorMessage} from './ui-errors.js';

export function createTrainingPanel({$,E,S,api,toast,guard,openDevices}){
 let project=null,signature='',preparing=false,preflight=null,campaign=null,auditionSignature='',continueTraining=false;
 const setStep=index=>document.querySelectorAll('.wizard-steps li').forEach((li,i)=>li.className=i===index?'current':i<index?'done':'');
 const message=text=>{if($('#training-message'))$('#training-message').textContent=text};

 async function mount(host,voice){
  project=voice;signature='';preparing=false;preflight=null;campaign=null;auditionSignature='';continueTraining=false;
  host.innerHTML='<h2>准备训练</h2><p>正在读取训练位置和已有进度…</p>';
  if(voice.model_profile?.execution_available===false){
   host.innerHTML=`<h2>${E(voice.model_profile.name)}：录音数据已整理好</h2><p>本版已接入专用录音规划与数据导出。该模型的自动训练执行器尚未接入，后续将按本模型的三个独立实验运行。</p><p>配套工具：${E(voice.model_profile.tools.join(' → '))}</p><button id="model-data-export">导出这个模型的训练数据</button><div id="model-data-result" role="status"></div>`;
   $('#model-data-export').onclick=guard(async()=>{const button=$('#model-data-export');button.disabled=true;try{
    const result=await api('/workflows/'+voice.id+'/data-package','POST');$('#model-data-result').innerHTML=`<p>${E(result.message)}</p><a class="button" href="${E(result.download_url)}">下载专用数据包</a>${result.warnings.map(w=>`<p>${E(w)}</p>`).join('')}`;
   }finally{if(button.isConnected)button.disabled=false}});return;
  }
  const environment=await api('/engine');if(S.view!=='wizard'||!host.isConnected)return;
  host.innerHTML=`<h2>${E(voice.model_profile?.name||'VoxCPM2')}：独立训练三次</h2><p>同一基座、同一数据，每次重新开始，分别进行轻量、标准、充分训练。先做环境检查和小步试训。每组自动保留验证表现最好的候选，最后由你试听选择。</p>
  <details id="training-location"><summary>训练位置与首次准备</summary><p>当前使用：${environment.kind==='ssh'?'已连接的AutoDL实例':'本机'}。</p><button type="button" id="training-device-entry">AutoDL连接 / 本机检测</button><details><summary>高级环境设置</summary><form id="training-environment"><label>在哪里训练<select name="kind"><option value="local" ${environment.kind==='local'?'selected':''}>本机</option><option value="ssh" ${environment.kind==='ssh'?'selected':''}>AutoDL实例</option></select></label><div id="training-ssh-fields" ${environment.kind==='ssh'?'':'hidden'}><label>AutoDL提供的SSH指令<input name="ssh_command" value="${E(environment.ssh_command||'')}" placeholder="ssh -p 端口 root@主机"></label><label>本次实例密码<input name="password" type="password" autocomplete="off" placeholder="只保存在本次服务会话"></label><label>服务器指纹<input name="fingerprint" value="${E(environment.fingerprint||'')}"></label><p class="small">连接前，请与实例提供的主机指纹核对。</p><div class="row"><button type="button" id="training-host-fingerprint">读取主机指纹</button><button type="button" id="training-connect">确认指纹并连接</button></div></div><details><summary>使用已有组件或自定义安装位置（可选）</summary><label>独立训练目录<input name="work_root" value="${E(environment.work_root||'')}"></label><label>模型环境的Python<input name="python" value="${E(environment.python||'')}"></label><label>VoxCPM源码目录<input name="engine_root" value="${E(environment.engine_root||'')}"></label><label>VoxCPM2基座目录<input name="base_root" value="${E(environment.base_root||'')}"></label></details><button>保存训练位置</button></form></details><div class="hint">首次可自动安装组件并从魔搭下载约五GB的基座，使用独立目录。之后会重复使用已准备的环境。</div><div class="row"><button id="training-prepare-engine">自动准备训练组件</button></div></details>
  <p id="training-message" role="status">数据已校对完成，先检查当前训练位置。</p>
  <div class="row"><button id="training-check" class="primary">开始训练</button><button id="training-start" hidden class="primary">开始三次独立训练</button><button id="training-dry-run" hidden>进行小步试训</button></div>
  <div id="training-progress"></div><div id="training-auditions"></div>`;
  const form=$('#training-environment');
  $('#training-device-entry').onclick=guard(async()=>{if(openDevices)await openDevices()});
  form.elements.kind.onchange=()=>{$('#training-ssh-fields').hidden=form.elements.kind.value!=='ssh'};
  async function save(probing=false){
   const d=Object.fromEntries(new FormData(form));
   if(d.kind!==environment.kind)for(const key of ['work_root','engine_root','base_root','python'])d[key]='';
   if(probing)d.password='';
   try{
    const saved=await api('/engine','PUT',d);Object.assign(environment,saved);
    for(const key of ['work_root','engine_root','base_root','python'])form.elements[key].value=saved[key]||'';
    return saved;
   }finally{if(!probing)form.elements.password.value='';d.password=''}
  }
  form.onsubmit=guard(async()=>{await save();message('训练位置已保存，接下来检查环境。')});
  $('#training-host-fingerprint').onclick=guard(async()=>{await save(true);const row=await api('/engine/host-fingerprint','POST');form.elements.fingerprint.value=row.fingerprint;message('已读取指纹，请核对后再连接。')});
  $('#training-connect').onclick=guard(async()=>{await save();await api('/engine/connect','POST');message('实例已连接，可以准备组件或检查环境。')});
  $('#training-prepare-engine').onclick=guard(async()=>{await save();const result=await api('/engine/prepare','POST');preparing=true;message(result.message)});
  $('#training-check').onclick=guard(async()=>{continueTraining=true;try{await check()}catch(error){continueTraining=false;throw error}});
  $('#training-dry-run').onclick=guard(async()=>{const row=await api('/workflows/'+project.id+'/dry-run','POST');campaign=row;message('正在进行独立的小步试训…');await refresh(project)});
  $('#training-start').onclick=guard(async()=>{const button=$('#training-start');button.disabled=true;try{campaign=await api('/workflows/'+project.id+'/train','POST');await refresh(project)}finally{if(button.isConnected)button.disabled=false}});
  await refresh(project);
 }

 async function check(){
  const button=$('#training-check');if(button)button.disabled=true;
  try{
   if(!project.snapshot_id){const frozen=await api('/workflows/'+project.id+'/freeze','POST');project.snapshot_id=frozen.snapshot_id}
   preflight=await api('/workflows/'+project.id+'/preflight','POST');message(preflight.message);
   $('#training-start').hidden=preflight.status!=='ready';$('#training-dry-run').hidden=preflight.status!=='needs_dry_run';
   if(['needs_setup','needs_connection','needs_gpu'].includes(preflight.status))$('#training-location').open=true;
   if(continueTraining&&preflight.status==='needs_dry_run'){
    campaign=await api('/workflows/'+project.id+'/dry-run','POST');
    message('正在小步试训；通过后会自动依次开始三次独立训练。');await refresh(project);
   }else if(continueTraining&&preflight.status==='ready'){
    continueTraining=false;campaign=await api('/workflows/'+project.id+'/train','POST');await refresh(project);
   }else if(preflight.status!=='preparing')continueTraining=false;
  }finally{if(button?.isConnected)button.disabled=false}
 }

 async function refresh(voice){
  if(!$('#training-progress')||S.view!=='wizard'||voice.id!==project?.id)return;
  project=voice;
  if(preparing){const setup=await api('/engine/preparation');message(setup.message);
   if(setup.status==='completed'){preparing=false;await check()}else if(['failed','stopped','needs_connection'].includes(setup.status))preparing=false;
  }
  const all=await api('/campaigns?workflow_id='+encodeURIComponent(project.id));
  const rows=all.filter(c=>!project.snapshot_id||c.snapshot_id===project.snapshot_id);
  campaign=rows.filter(c=>c.mode==='training').at(-1)||rows.at(-1)||null;
  if(!campaign)return;
  const progress=campaign.progress||{},trials=progress.trials||[],phase=campaign.id+':'+campaign.status;
  if(campaign.connection==='unavailable')message(campaign.message);
  if(campaign.mode==='dry_run'){
   $('#training-progress').innerHTML=`<div class="hint">环境试训：${{running:['recovering','repairing_environment'].includes(progress.phase)?'系统正在自动处理，完成后继续':'进行中',starting:'正在启动',completed:'已完成',failed:'未完成，请检查环境',needs_attention:'需要处理设备或环境后继续',stopped:'已停止'}[campaign.status]||campaign.status}</div>${progress.message?`<p>${E(progress.message)}</p>`:''}${['failed','stopped','needs_attention'].includes(campaign.status)?'<button id="dry-recovery-devices">检查训练设备与环境</button><button id="dry-recovery-resume">已处理，继续试训</button>':''}`;
   if($('#dry-recovery-devices'))$('#dry-recovery-devices').onclick=guard(async()=>{if(openDevices)await openDevices()});
   if($('#dry-recovery-resume'))$('#dry-recovery-resume').onclick=guard(async()=>{continueTraining=true;await api('/campaigns/'+campaign.id+'/resume','POST');await refresh(project)});
   if(campaign.status==='completed'&&phase!==signature){signature=phase;await check()}
   if(['failed','stopped','needs_attention'].includes(campaign.status)){continueTraining=false;message(progress.message||'小步试训未完成，请检查环境或换一个合适的实例。')}
   return;
  }
  setStep(campaign.status==='completed'?5:4);
  $('#training-start').hidden=true;$('#training-dry-run').hidden=true;$('#training-check').hidden=true;
  const recovering=['recovering','repairing_environment'].includes(progress.phase),events=progress.recovery?.events||[];
  $('#training-progress').innerHTML=`<h2>${campaign.status==='completed'?'三次训练已完成':campaign.status==='running'?recovering?'系统正在自动处理，完成后继续训练':'正在训练第'+((progress.current_trial||0)+1)+'次，共三次':'训练'+({failed:'遇到问题',needs_attention:'需要你处理一项问题',stopped:'已停止'}[campaign.status]||'等待恢复')}</h2>
  <div class="grid">${['轻量适配','标准适配','充分适配'].map((name,index)=>{const t=trials.find(t=>t.index===index);return `<div class="card"><h3>${name}</h3><p>${!t?'等待前一次完成':({completed:'已完成',stopped:'已停止',recovering:'正在自动处理',needs_attention:'等待处理后继续'}[t.status]||'训练中')}</p><progress value="${t?.completed_updates||0}" max="${t?.total_steps||1}" aria-label="${name}进度"></progress>${t?`<p class="small">${t.completed_updates||0} / ${t.total_steps||'已完成'}</p>`:''}</div>`}).join('')}</div>
  ${progress.message?`<p role="status">${E(progress.message)}</p>`:''}<div class="row">${campaign.status==='running'?'<button id="training-stop">停止当前训练</button>':['failed','stopped','needs_attention'].includes(campaign.status)?'<button id="training-resume">已处理，继续训练</button><button id="recovery-devices">检查训练设备与环境</button>':''}</div>
  ${events.length?`<details><summary>自动处理记录（${events.length}次）</summary>${events.map(e=>`<p>第${e.trial_index+1}次训练：${E(e.summary)} ${E({planned:'处理中',applied:'处理完成，已安排继续',failed:'需要进一步处理',cancelled:'已按要求停止'}[e.status]||e.status)}${e.mode==='restart_current_trial'?' · 已保留旧输出，从基座重启本次实验':''}</p>`).join('')}</details>`:''}<details><summary>查看训练指标（可选）</summary><pre>${E(JSON.stringify(trials.map(t=>({方案:t.name,最低验证Loss:t.best?.loss??t.last_validation?.best?.loss,最近训练指标:t.last_training})),null,2))}</pre></details>`;
  if($('#training-stop'))$('#training-stop').onclick=guard(async()=>{const result=await api('/campaigns/'+campaign.id+'/stop','POST');message(result.message)});
  if($('#training-resume'))$('#training-resume').onclick=guard(async()=>{await api('/campaigns/'+campaign.id+'/resume','POST');await refresh(project)});
  if($('#recovery-devices'))$('#recovery-devices').onclick=guard(async()=>{if(openDevices)await openDevices()});
  if(campaign.status==='completed')await auditionPanel();
 }

 async function auditionPanel(){
  const host=$('#training-auditions');if(!host)return;
  const all=await api('/campaigns/'+campaign.id+'/auditions'),latest=all.at(-1);
  const key=campaign.id+':'+(latest?.id||'new')+':'+(latest?.status||'')+':'+(latest?.selected_variant_id||'');
  if(key===auditionSignature){if($('#audition-progress'))$('#audition-progress').textContent='已生成 '+(latest?.progress?.completed_count||0)+' / 3 份试听';return}
  if(document.activeElement?.closest?.('#audition-create'))return;
  auditionSignature=key;
  host.innerHTML=`<div class="divider"></div><h2>用同一句话，挑选你喜欢的声音</h2><p>每组取其验证表现最好的模型，使用相同参考录音、文字和推理条件生成试听。按听感选择即可。</p><form id="audition-create"><label>输入一段新的试听文字<textarea name="text" required minlength="2" maxlength="1500" placeholder="可以包含你常用的数字和专业名词">${E(S.auditionDraft||latest?.text||'')}</textarea></label><button class="primary">生成三份对比试听</button></form>
  ${latest?`<p id="audition-progress">已生成 ${latest.progress?.completed_count||0} / 3 份试听 · ${{running:'生成中',starting:'正在启动',completed:'可以试听',failed:'生成未完成'}[latest.status]||latest.status}</p>${latest.progress?.message?`<p>${E(latest.progress.message)}</p>`:''}`:''}
  ${latest?.status==='completed'?`<div class="grid">${latest.variants.map((variant,index)=>`<div class="card"><h3>声音 ${String.fromCharCode(65+index)}</h3><audio controls preload="none" src="/api/auditions/${latest.id}/audio/${variant.id}"></audio><button data-audition-select="${variant.id}">${latest.selected_variant_id===variant.id?'已选中':'我喜欢这个声音'}</button></div>`).join('')}</div><div class="row"><button id="save-voice-model" class="primary" ${latest.selected_variant_id?'':'disabled'}>保存选中的声音模型</button><button id="reject-voice-model">都不满意</button></div><div id="voice-package-result" role="status"></div>`:''}`;
  const form=$('#audition-create');form.elements.text.oninput=()=>{S.auditionDraft=form.elements.text.value};
  form.onsubmit=guard(async()=>{if(!form.reportValidity())return;const button=form.querySelector('button');button.disabled=true;try{
   await api('/campaigns/'+campaign.id+'/auditions','POST',{text:form.elements.text.value});auditionSignature='';await auditionPanel();
  }finally{if(button.isConnected)button.disabled=false}});
  host.querySelectorAll('[data-audition-select]').forEach(button=>button.onclick=guard(async()=>{await api('/auditions/'+latest.id+'/select','POST',{variant_id:button.dataset.auditionSelect});auditionSignature='';await auditionPanel()}));
  if($('#reject-voice-model'))$('#reject-voice-model').onclick=guard(async()=>{const result=await api('/auditions/'+latest.id+'/reject','POST');toast(result.message);auditionSignature='';await auditionPanel()});
  if($('#save-voice-model'))$('#save-voice-model').onclick=guard(async()=>{const button=$('#save-voice-model');button.disabled=true;try{
   $('#voice-package-result').textContent='正在校验并准备模型包…';const result=await api('/auditions/'+latest.id+'/package','POST');
   $('#voice-package-result').innerHTML=`<p>${E(result.message)}</p><a class="button" href="${E(result.download_url)}">下载我的声音模型包</a><p class="small">包含所选LoRA、参考录音和运行预设。若使用AutoDL，下载完成后请检查是否需要关闭计费实例。</p>`;
  }finally{if(button.isConnected)button.disabled=false}});
 }
 return {mount,refresh};
}
