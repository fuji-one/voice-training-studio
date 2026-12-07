import {userErrorMessage} from './ui-errors.js';

export function createDeviceViews({$,E,S,api,load,toast,guard}){
 let revision=0,operation=0,timer=null,connection=null;
 const current=version=>S.view==='devices'&&version===revision;
 const reportLabels={needs_gpu:'当前GPU条件不足',needs_check:'还需进一步检测',needs_setup:'需要准备模型环境',needs_resources:'需要调整资源',memory_constrained:'显存偏紧，建议AutoDL',needs_trial:'初检通过，待小步试训',adapter_pending:'训练执行器待接入',probe_failed:'检测未完成'};
 function paintConnection(state){
  connection=state;
  if($('#device-connection-state'))$('#device-connection-state').textContent=state.connected?'AutoDL已连接 · '+(state.endpoint||''):'未连接AutoDL · 当前使用本机';
  if($('#device-disconnect'))$('#device-disconnect').hidden=!state.connected;
  if($('#device-fingerprint'))$('#device-fingerprint').textContent=state.fingerprint||'首次有效连接后自动记录';
 }
 function paintReport(report){
  if(!$('#device-report'))return;
  const source=report.target==='autodl'?'AutoDL'+(report.connection?.endpoint?' · '+report.connection.endpoint:''):'本机';
  $('#device-report').innerHTML=`<h2>当前评估：${E(source)}</h2><p>${E(report.model_name||S.deviceModelId)} · ${E(reportLabels[report.status]||'检测结果')}</p><p>${E(report.message)}</p>
  <div class="grid two">${(report.checks||[]).map(c=>`<div class="card"><div class="row spread"><h3>${E(c.label)}</h3><span class="badge ${c.status==='passed'?'good':'warning'}">${{passed:'已检测',missing:'需处理',warning:'需留意',unknown:'待确认'}[c.status]||'待确认'}</span></div><p>${E(c.detail)}</p></div>`).join('')}</div>
  <div class="hint">${(report.next_steps||[]).map(s=>`<p>${E(s)}</p>`).join('')}</div><p class="small">检测时间：${E(report.observed_at?new Date(report.observed_at).toLocaleString():'刚刚')}。检测不会开始训练或安装组件。</p>`;
 }

 async function devices(){
  const version=++revision;clearInterval(timer);
  const [models,state,workflow]=await Promise.all([api('/models'),api('/devices'),S.workflow?api('/workflows/'+S.workflow):null]);
  if(!current(version))return;
  S.deviceModelId=workflow?.model_id||S.wizardDraft?.model_id||S.deviceModelId||'voxcpm2';
  if(!models.some(m=>m.id===S.deviceModelId))S.deviceModelId='voxcpm2';
  $('#content').innerHTML=`<div class="intro">AutoDL连接有效时检查远端实例；未连接时检查本机。按所选模型评估硬件和软件环境，正式训练前再做小步试训。</div>
  <div class="card"><div class="row"><label class="grow">评估哪个模型<select id="device-model">${models.map(m=>`<option value="${m.id}" ${m.id===S.deviceModelId?'selected':''}>${E(m.name)}</option>`).join('')}</select></label><button id="device-refresh">重新检测当前设备</button><button id="device-back">返回声音向导</button></div><p id="device-connection-state" role="status"></p></div>
  <div class="card"><h2>连接AutoDL</h2><form id="device-connect"><label>AutoDL提供的SSH指令<input name="ssh_command" required maxlength="500" placeholder="ssh -p 端口 root@主机" value="${E(S.sshCommandDraft||state.ssh_command||'')}"></label><label>实例密码<input name="password" type="password" autocomplete="off" required maxlength="4000"></label><div class="row"><button id="device-connect-button" class="primary">连接并检测</button><button id="device-disconnect" type="button" ${state.connected?'':'hidden'}>断开AutoDL，改用本机</button><button id="device-new-instance" type="button" hidden>按新实例重新连接</button></div></form><p id="device-connect-message" role="status"></p><details><summary>连接信息</summary><p>主机指纹：<span id="device-fingerprint"></span></p><p class="small">首次连接自动记录指纹，后续变化会中止连接。密码只存当前服务会话。断开连接不会关闭远端任务或计费实例。</p></details></div><div class="card" id="device-report" role="status">正在检测当前设备…</div>`;
  paintConnection(state);
  const form=$('#device-connect');form.elements.ssh_command.oninput=()=>{S.sshCommandDraft=form.elements.ssh_command.value};
  const model=()=>S.deviceModelId;
  async function assess(){
   const sequence=++operation,ident=model();$('#device-report').textContent='正在检测当前设备，请稍候…';
   const button=$('#device-refresh');button.disabled=true;
   try{const report=await api('/devices/assess','POST',{model_id:ident});if(current(version)&&operation===sequence&&model()===ident){if(report.connection)paintConnection(report.connection);paintReport(report)}}
   catch(error){if(current(version)&&operation===sequence)paintReport({target:connection?.target,status:'probe_failed',message:userErrorMessage(error),checks:[],next_steps:[]})}
   finally{if(button.isConnected)button.disabled=false}
  }
  async function connect(replace=false){
   if(!form.reportValidity())return;
   const sequence=++operation,ident=model(),body={ssh_command:form.elements.ssh_command.value,password:form.elements.password.value,model_id:ident,replace_host_key:replace};
   const button=$('#device-connect-button');button.disabled=true;$('#device-connect-message').textContent='正在连接并检查远端配置…';
   try{
    const result=await api('/devices/connect','POST',body);
    if(!current(version))return;
    paintConnection(result.connection);$('#device-new-instance').hidden=true;$('#device-connect-message').textContent=result.connection.connected?'SSH连接已建立，以下为远端检测结果。':'连接已中断，请重新检查连接后检测。';
    if(operation===sequence&&model()===ident)paintReport(result.assessment);else await assess();
   }catch(error){
    if(current(version)){const message=userErrorMessage(error);$('#device-connect-message').textContent=message;$('#device-new-instance').hidden=!message.includes('主机指纹');}
   }finally{body.password='';form.elements.password.value='';if(button.isConnected)button.disabled=false}
  }
  form.onsubmit=guard(()=>connect(false));$('#device-new-instance').onclick=guard(()=>connect(true));
  $('#device-refresh').onclick=guard(assess);
  $('#device-model').onchange=guard(async event=>{S.deviceModelId=event.target.value;await assess()});
  $('#device-disconnect').onclick=guard(async()=>{
   const sequence=++operation,result=await api('/devices/disconnect','POST',{model_id:model()});
   if(!current(version))return;paintConnection(result.connection);if(sequence===operation)paintReport(result.assessment);toast(result.message);
  });
  $('#device-back').onclick=guard(async()=>{S.view='wizard';await load()});
  await assess();
  timer=setInterval(async()=>{
   if(!current(version)){clearInterval(timer);return}
   try{const state=await api('/devices');if(!current(version))return;
    if(state.target!==connection?.target||state.endpoint!==connection?.endpoint||state.fingerprint!==connection?.fingerprint){
     ++operation;paintConnection(state);$('#device-connect-message').textContent=state.connected?'连接目标已变化，正在检测当前实例。':'AutoDL当前未连接，正在改为检测本机。';await assess();
    }
   }catch{/* leave the last measured report and allow an explicit retry */}
  },10000);
 }
 return {devices};
}
