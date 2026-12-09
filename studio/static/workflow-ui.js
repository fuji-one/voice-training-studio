import {serviceStatusHtml,serviceConnection,audioStatusHtml,resumeAdoptedChecks} from './service-status.js?v=review-feedback-060a3';
import {recorderPanelHtml} from './inline-recording.js?v=review-feedback-060a3';
import {recordingGuideHtml,readingHintsHtml} from './recording-guide.js?v=review-feedback-060a3';
import {userErrorMessage} from './ui-errors.js';
import {createTrainingPanel} from './training-ui.js?v=review-feedback-060a3';
import {modelPlanHtml} from './model-plan-ui.js?v=review-feedback-060a3';
import {reviewStatus,statusBadgeHtml,paintStatus,recordingSummary,currentVerification} from './recording-status.js?v=review-feedback-060a3';

export function createWorkflowViews({$,E,S,api,load,toast,guard,options,inlineRecordings}){
 const trainingPanel=createTrainingPanel({$,E,S,api,toast,guard,openDevices:async()=>{S.deviceModelId=current?.model_id||'voxcpm2';S.view='devices';await load()}});
 let serviceProfile=null,timer=null,current=null,generation=0,polling=false,reviewSignature='',summarySignature='',renderedStage=null,editingSetup=false,setupDraft=null,editingRevision=0;

 function summaryHtml(segments){
  const s=recordingSummary(segments);
  return `<p>采纳进度 ${s.green}/${s.required} · ${s.percent}%</p><progress value="${s.green}" max="${s.required||1}" aria-label="合格录音采纳进度"></progress><p class="small">录音已提交 ${s.submitted}/${s.required}。仅校验通过并入集的绿灯录音计入采纳进度。</p><div class="row">${[['green','已通过',s.green],['yellow','待确认/重试',s.yellow],['red','需重录/修复',s.red],['gray','未录/待校验',s.gray]].map(([tone,label,count])=>statusBadgeHtml(E,{tone,label:label+' '+count})).join('')}</div><p class="small">${s.skipped?'已跳过 '+s.skipped+' 段，不计本次需完成数量。':''}绿色表示当前检查已通过，不代表已完成全面噪声或声调诊断。</p>`;
 }

 function applyAttentionFilter(){
  const checkbox=$('#workflow-attention-only');if(!checkbox||!current)return;
  const session=inlineRecordings?.session;if(session?.active||session?.starting||session?.saving)return;
  let visible=0;
  for(const segment of current.segments){const card=$('#workflow-task-'+segment.id);if(!card)continue;
   card.hidden=checkbox.checked&&!reviewStatus(segment.recording_state).attention;if(!card.hidden)visible++;
  }
  const notice=$('#workflow-no-attention');if(notice)notice.hidden=!checkbox.checked||visible>0;
 }

 function refreshSummary(){
  const host=$('#workflow-recording-summary');if(!host||!current)return;
  const key=JSON.stringify(recordingSummary(current.segments));if(key===summarySignature)return;
  summarySignature=key;host.innerHTML=summaryHtml(current.segments);
 }

 function modelNote(profile,plan=profile?.configuration_plan){
  if(!profile)return '';
    return `<p>${E(profile.status||'按模型专用方案准备录音。')}</p>${profile.execution_available===false?'<p>可以生成录音稿、校对并导出专用数据；本版暂不能自动训练这个模型。</p>':''}${modelPlanHtml(plan,E)}<p class="small">录音长度与覆盖由系统安排；前两步可修改，第三步起固定方案。</p>`;
 }

 function openSettings(){
  S.returnToWorkflow=true;S.view='settings';
  load().catch(error=>toast(userErrorMessage(error),true));
 }

 async function wizard(){
  generation++;summarySignature='';clearInterval(timer);await inlineRecordings?.leave();
  const revision=generation;
  const [projects,profiles,audioProfiles,models]=await Promise.all([api('/workflows'),api('/api-profiles'),api('/audio-profiles'),api('/models')]);
  if(S.view!=='wizard'||revision!==generation)return;
  if(S.workflow===undefined)S.workflow=projects.at(-1)?.id||null;
  if(S.workflow&&!projects.some(p=>p.id===S.workflow))S.workflow=null;
  current=S.workflow?await api('/workflows/'+S.workflow):null;
  if(S.view!=='wizard'||revision!==generation)return;
  if(current)S.dataset=current.dataset_id;renderedStage=current?.stage;
  if(current&&S.resumeAudioChecks){
   S.resumeAudioChecks=false;
   await resumeAdoptedChecks(api,current);
  }
  if(!current){editingSetup=false;setupDraft=null}
  const canEdit=!!current&&current.setup_editable===true;
  const draft=(editingSetup?setupDraft:current)||S.wizardDraft||{},textReady=profiles.some(p=>p.has_key&&p.test_status==='passed'),audioReady=audioProfiles.some(p=>p.has_key&&p.test_status==='passed');
  serviceProfile=profiles.find(p=>p.is_default)||profiles.filter(p=>p.has_key&&p.test_status==='passed').at(-1);
  const audioPending=serviceConnection(serviceProfile,audioProfiles)?.state==='pending_recording';
  const stages=['选择模型与用途','生成录音稿','按稿录音与校对','准备训练','同一模型训练三次','试听并保存'];
  const step=editingSetup||!current?0:current.stage==='needs_text_api'||current.stage.startsWith('writing')?1:current.stage==='ready_to_train'?3:2;
  $('#content').innerHTML=`<div class="intro">选择一个模型并填写用途，照着专用稿件录音。训练时用这个模型独立训练三次，再试听挑选。</div>
  <div class="card" id="workflow-service-status">${serviceStatusHtml(E,serviceProfile,audioProfiles)}</div>
  <ol class="wizard-steps" aria-label="声音训练步骤">${stages.map((name,i)=>`<li class="${i===step?'current':i<step?'done':''}" ${i===step?'aria-current="step"':''}>${i<2&&(!current||canEdit)?`<button type="button" id="workflow-step-${i+1}" ${i===1&&!current?'disabled':''}><span>${i+1}</span>${name}</button>`:`<span>${i+1}</span>${name}`}</li>`).join('')}</ol>
  <div class="card"><div class="row"><label class="grow">我的声音用途<select id="workflow-select">${options(projects.map(p=>({...p,name:p.industry+' · '+p.purpose})),S.workflow,'新建声音用途')}</select></label><button id="new-workflow">新建声音用途</button><button id="workflow-services">连接模型服务</button><button id="workflow-devices">AutoDL连接 / 本机检测</button>${current?'<button id="workflow-cancel-project">取消当前项目</button>':''}</div>
  ${current?'<div id="workflow-cancel-panel" class="hint" hidden><p>取消后回到第一步。已有录音、稿件和模型结果保留，并请求停止本项目的后续任务；不会关闭AutoDL计费实例。</p><div class="row"><button id="workflow-cancel-confirm">确认取消，回到第一步</button><button id="workflow-cancel-keep">保留项目，继续当前步骤</button></div></div>':''}</div>
  ${S.cancelNotice?`<div class="hint" role="status">${E(S.cancelNotice)}${S.cancelPending?'<button id="workflow-retry-cancel">重试发送停止请求</button>':''}</div>`:''}
  ${!current||editingSetup?`<div class="card"><h2>${editingSetup?'修改模型与用途':'你的声音准备用来做什么？'}</h2><form id="workflow-create"><label>选择一个声音模型<select name="model_id" id="workflow-model">${models.map(m=>`<option value="${m.id}" ${(draft.model_id||'voxcpm2')===m.id?'selected':''}>${E(m.name)}${m.id==='voxcpm2'?'（推荐）':m.execution_available?'':'（可准备数据，训练待接入）'}</option>`).join('')}</select></label><div id="workflow-model-note" class="hint">${modelNote(models.find(m=>m.id===(draft.model_id||'voxcpm2')))}</div><label>行业或职业<input name="industry" required maxlength="300" placeholder="例如：AI工具讲解、财经、教育" value="${E(draft.industry||'')}"></label><label>主要用途<textarea name="purpose" required maxlength="2000" placeholder="例如：制作自然、有重点的短视频口播">${E(draft.purpose||'')}</textarea></label><label><input name="include_english" type="checkbox" ${draft.include_english?'checked':''}> 我能准确朗读少量英语（可选）</label><button id="workflow-submit" class="primary">${editingSetup?'保存并继续第二步':'生成我的录音稿'}</button>${editingSetup?'<button type="button" id="workflow-edit-keep">保留原方案，返回第二步</button>':''}</form><p id="workflow-edit-warning" role="status"></p><p class="small">${textReady?'文本服务已连接。段数、内容覆盖和每段长度由系统安排。':'尚未连接文本服务。用途会先保存，再引导你连接并测试API。'}</p></div>`:''}
  ${current&&!editingSetup?`<div class="card"><h2>当前模型：${E(current.model_profile?.name||'VoxCPM2')}</h2><p>${canEdit?'当前还在前两步，可以返回修改模型与用途。':'已进入第三步，模型与录音方案固定；如需重选，请取消项目后新建。'}同一基座、同一份数据，分别独立训练三次，再用同稿试听选择。</p>${canEdit?'<button id="workflow-edit">返回第一步，修改模型与用途</button>':''}${modelNote(current.model_profile,current.model_plan)}<details><summary>这个模型的数据和配套工具</summary><p>工具：${E((current.model_profile?.tools||[]).join(' → '))}</p><p>保留原录音，校对使用独立副本；训练数据按所选模型转换。</p></details></div>`:''}
  ${current&&!editingSetup&&['needs_text_api','writing','writing_failed'].includes(current.stage)?`<div class="card"><h2>${current.stage==='needs_text_api'?'用途已保存，连接文本服务后开始':current.stage==='writing'?'正在准备整套录音稿':'稿件生成尚未完成'}</h2><p>${E(current.industry)} · ${E(current.purpose)}</p><progress id="workflow-writing-progress" value="${current.course?.generated_count||0}" max="${current.course?.target_count||1}"></progress><p id="workflow-writing-label">已保存${current.course?.generated_count||0}/${current.course?.target_count||'待规划'}段</p>${current.course?.error?`<p>${E(current.course.error)}</p>`:''}<div class="row">${!textReady?'<button id="workflow-text-api" class="primary">连接并测试文本API</button>':''}${current.stage!=='writing'&&textReady?'<button id="workflow-generate" class="primary">生成或继续录音稿</button>':''}</div></div>`:''}
  ${current&&!editingSetup&&step>=2&&current.segments.length?`<div class="card"><div class="row spread"><h2>照着下面的稿件录音</h2><span id="workflow-count" class="badge good">已入集 ${current.accepted_count} 段</span></div><p>每段下面开始录音，结束试听后采用。系统会把录音发送到你连接的音频服务核对，匹配的内容自动入集，只把歧义交给你确认。</p><div id="workflow-rerecord-notice" class="hint" role="status" hidden><span id="workflow-rerecord-label"></span> <button id="workflow-rerecord-locate" type="button">前往重录</button></div><div id="workflow-recording-summary" aria-live="polite">${summaryHtml(current.segments)}</div><label><input type="checkbox" id="workflow-attention-only"> 只看待确认/需处理的录音</label><p id="workflow-no-attention" class="small" hidden>当前没有待处理项，关闭筛选可继续录音。</p>${recordingGuideHtml(E)}<div class="row">${!audioReady&&!audioPending?'<button id="workflow-audio-api">连接模型服务以启用录音核对</button>':''}<button id="workflow-retry-checks">继续未完成的自动校对</button></div></div>
  <div id="workflow-ambiguities"></div>
  ${current.segments.map((segment,index)=>`<article id="workflow-task-${E(segment.id)}" class="card" data-workflow-task="${segment.id}"><div class="row spread"><h2>${String(index+1).padStart(2,'0')} · ${E(segment.title)}</h2>${statusBadgeHtml(E,segment.recording_state,{taskId:segment.id})}</div><p class="caption">提示（不读出）：${E(segment.direction)}</p>${readingHintsHtml(E,segment)}${segment.recording_role==='val'?'<p class="small">这一段请单独录制一个文件，帮助系统检查训练效果。</p>':''}<p class="recording-script">${E(segment.spoken_text)}</p>${recorderPanelHtml(E,{key:'workflow:'+current.id+':'+segment.id,title:segment.title})}</article>`).join('')}
  <div id="workflow-next" class="card"></div>`:''}`;
  $('#workflow-select').onchange=guard(async event=>{editingSetup=false;setupDraft=null;S.workflow=event.target.value||null;await wizard()});
  $('#new-workflow').onclick=guard(async()=>{editingSetup=false;setupDraft=null;S.workflow=null;S.wizardDraft=null;S.workflowSignature=null;S.workflowRequestId=null;await wizard()});
  async function editSetup(){
   if(!canEdit)return;
   const session=inlineRecordings?.session;
   if(session?.active||session?.starting||session?.saving){toast('请先结束当前录音；已有录音后可取消项目，再重新选择模型。');return}
   const drafts=await session?.store?.list?.()||[];
   if(drafts.some(d=>d.meta?.dataset_id===current.dataset_id)){toast('本项目已有本地录音草稿，请保留草稿并取消项目，再重新选择模型。');return}
   editingSetup=true;editingRevision=current.setup_revision||0;setupDraft=setupDraft||{model_id:current.model_id,industry:current.industry,purpose:current.purpose,include_english:current.include_english};await wizard();
  }
  if($('#workflow-step-1'))$('#workflow-step-1').onclick=guard(editSetup);
  if($('#workflow-edit'))$('#workflow-edit').onclick=guard(editSetup);
  if($('#workflow-step-2'))$('#workflow-step-2').onclick=guard(async()=>{if(current){editingSetup=false;await wizard()}});
  if($('#workflow-edit-keep'))$('#workflow-edit-keep').onclick=guard(async()=>{editingSetup=false;setupDraft=null;await wizard()});
  if($('#workflow-cancel-project'))$('#workflow-cancel-project').onclick=()=>{$('#workflow-cancel-panel').hidden=false};
  if($('#workflow-cancel-keep'))$('#workflow-cancel-keep').onclick=()=>{$('#workflow-cancel-panel').hidden=true};
  if($('#workflow-cancel-confirm'))$('#workflow-cancel-confirm').onclick=guard(async()=>{
   const button=$('#workflow-cancel-confirm');button.disabled=true;
   try{
    const id=current.id;await inlineRecordings?.leave();const result=await api('/workflows/'+id+'/cancel','POST');
    S.cancelNotice=result.message;S.cancelPending=result.jobs?.some(j=>j.status==='needs_connection')?id:null;
    editingSetup=false;setupDraft=null;S.workflow=null;S.wizardDraft=null;S.workflowSignature=null;S.workflowRequestId=null;await wizard();
   }finally{if(button.isConnected)button.disabled=false}
  });
  if($('#workflow-retry-cancel'))$('#workflow-retry-cancel').onclick=guard(async()=>{
   const result=await api('/workflows/'+S.cancelPending+'/cancel','POST');S.cancelNotice=result.message;
   if(!result.jobs?.some(j=>j.status==='needs_connection'))S.cancelPending=null;await wizard();
  });
  $('#workflow-services').onclick=()=>openSettings(false);
  $('#workflow-devices').onclick=guard(async()=>{S.deviceModelId=current?.model_id||S.wizardDraft?.model_id||'voxcpm2';S.view='devices';await load()});
  if($('#workflow-text-api'))$('#workflow-text-api').onclick=()=>openSettings(false);
  if($('#workflow-audio-api'))$('#workflow-audio-api').onclick=()=>openSettings(true);
  if($('#workflow-generate'))$('#workflow-generate').onclick=guard(async()=>{await api('/workflows/'+current.id+'/generate','POST');await wizard()});
  const createForm=$('#workflow-create');
  if(createForm){
   const editingForm=editingSetup;
   const values=()=>({model_id:createForm.elements.model_id?.value||'voxcpm2',industry:createForm.elements.industry.value,purpose:createForm.elements.purpose.value,include_english:createForm.elements.include_english.checked});
   const remember=()=>{if(editingForm)setupDraft=values();else S.wizardDraft=values()};
   createForm.oninput=remember;
   if($('#workflow-model'))$('#workflow-model').onchange=()=>{remember();$('#workflow-model-note').innerHTML=modelNote(models.find(m=>m.id===values().model_id))};
   createForm.onsubmit=guard(async()=>{
    if(!createForm.reportValidity())return;const body=values(),signature=JSON.stringify(body);
    if(editingForm){
     const button=$('#workflow-submit');if(button.disabled)return;button.disabled=true;setupDraft=body;
     let saved=false;
     try{
      const row=await api('/workflows/'+current.id+'/setup','PUT',{...body,setup_revision:editingRevision});
      saved=true;editingSetup=false;setupDraft=null;S.workflow=row.id;
      await api('/workflows/'+row.id+'/generate','POST');
     }finally{if(button.isConnected)button.disabled=false;if(saved)await wizard()}
     return;
    }
    if(S.workflowSignature!==signature){S.workflowSignature=signature;S.workflowRequestId=crypto.randomUUID()}
    const row=await api('/workflows','POST',body,{'Idempotency-Key':S.workflowRequestId});S.workflow=row.id;await wizard();
   });
  }
  if(current?.segments.length&&!editingSetup&&step>=2){
   for(const segment of current.segments){
    const key='workflow:'+current.id+':'+segment.id,workflowId=current.id;
    inlineRecordings?.mount($(`[data-inline-recorder="${key}"]`),{key,plan_id:segment.plan_id,segment_id:segment.id,dataset_id:current.dataset_id,
     initialTake:segment.check?{...currentVerification(segment),meta:{title:segment.title,plan_id:segment.plan_id,segment_id:segment.id,
       dataset_id:current.dataset_id,text_sha256:segment.text_sha256,spoken_text:segment.spoken_text}}:null,
     resolveTask:async()=>{
      const plan=await api(`/script-plans/${segment.plan_id}/segments/${segment.id}`,'PATCH',{
       spoken_text:segment.spoken_text,direction:segment.direction,review_status:'confirmed'});
      const saved=plan.segments.find(s=>s.id===segment.id);
      return {dataset_id:current.dataset_id,plan_id:segment.plan_id,segment_id:saved.id,title:saved.title,
       spoken_text:saved.spoken_text,text_sha256:saved.text_sha256};
     },
     onSaved:async source=>{
      let job=await api('/workflows/'+workflowId+'/recordings','POST',{source_id:source.id});
      if(['failed','interrupted','needs_audio_api'].includes(job.status))job=await api('/auto-checks/'+job.id+'/resume','POST');
      return job;
     },
    });
   }
   $('#workflow-retry-checks').onclick=guard(async()=>{
    for(const job of current.checks.filter(j=>['failed','interrupted','needs_audio_api'].includes(j.status)))await api('/auto-checks/'+job.id+'/resume','POST');
    toast('已继续未完成的校对。');await refresh();
   });
   const filter=$('#workflow-attention-only');if(filter)filter.onchange=applyAttentionFilter;
   reviewSignature='';renderReviews();renderRerecordNotice();await renderNext();
  }
  timer=setInterval(()=>{if(S.view!=='wizard'){clearInterval(timer);return}if(!polling)refresh().catch(error=>toast(userErrorMessage(error),true))},2000);
 }

 function locateRecorder(segmentId){
  for(const media of document.querySelectorAll?.('audio,video')||[])media.pause?.();
  const card=$('#workflow-task-'+segmentId);
  if(!card)return false;
  card.hidden=false;card.scrollIntoView?.({behavior:'smooth',block:'start'});
  card.querySelector?.('[data-rec-again]')?.focus?.({preventScroll:true});return true;
 }

 function renderRerecordNotice(){
  const notice=$('#workflow-rerecord-notice');if(!notice||!current)return;
  const tasks=current.segments.filter(s=>s.recording_state==='needs_recording');notice.hidden=!tasks.length;
  if(!tasks.length)return;
  $('#workflow-rerecord-label').textContent='有'+tasks.length+'段需要重录，先处理《'+tasks[0].title+'》。原录音已保留。';
  $('#workflow-rerecord-locate').onclick=()=>{locateRecorder(tasks[0].id);toast('已定位对应稿件，请点击“重录这段”开始。')};
 }

 function renderReviews(force=false){
  const host=$('#workflow-ambiguities');if(!host||!current)return;
  const pending=current.checks.filter(j=>j.status==='needs_confirmation');
  const signature=JSON.stringify(pending.map(j=>[j.id,j.status,j.review_id]));if(signature===reviewSignature)return;
  if(!force&&document.activeElement?.closest?.('[data-wizard-decision]'))return;
  const drafts=new Map(Array.from(host.querySelectorAll('[data-wizard-decision]')).map(form=>[form.dataset.wizardDecision,form.elements.text.value]));
  reviewSignature=signature;
  host.innerHTML=pending.map(job=>`<div class="card ambiguity-card"><h2>这段有歧义，请按实际读法确认</h2><p class="caption">对应稿件：${E(current.segments.find(s=>s.id===job.segment_id&&s.plan_id===job.plan_id)?.title||'当前稿件')}</p><audio controls preload="none" src="/api/audio/clips/${job.clip_id}"></audio><p>原稿：${E(job.review?.expected_text)}</p><p>识别：${E(job.review?.transcript)}</p>${(job.review?.warnings||[]).map(w=>`<p>${E(w)}</p>`).join('')}<form data-wizard-decision="${job.id}"><label>实际读出的内容<textarea name="text">${E(drafts.get(job.id)??job.review?.transcript)}</textarea></label><div class="row"><button name="choice" value="manual" class="primary">按上面文字确认</button><button name="choice" value="keep_expected">我读的就是原稿</button><button name="choice" value="rerecord">这段重新录</button><button name="choice" value="skip">跳过这一段</button></div></form></div>`).join('');
  host.querySelectorAll('[data-wizard-decision]').forEach(form=>{form.onsubmit=guard(async event=>{
   if(form.dataset.submitting)return;
   const job=current.checks.find(j=>j.id===form.dataset.wizardDecision),workflowId=current.id;
   const decision=event.submitter?.value||'manual',buttons=Array.from(form.querySelectorAll('button'));
   form.dataset.submitting='true';buttons.forEach(b=>b.disabled=true);
   try{
    await api('/auto-checks/'+form.dataset.wizardDecision+'/resolve','POST',{decision,text:form.elements.text.value});
    if(S.view!=='wizard'||S.workflow!==workflowId)return;
    reviewSignature='';await refresh();
    if(S.view!=='wizard'||S.workflow!==workflowId)return;
    renderReviews(true);
    if(decision==='rerecord'){
     const located=locateRecorder(job?.segment_id);
     toast(located?'已标记待重录并定位到对应稿件，请点击“重录这段”开始。原录音仍保留。':'已标记待重录，原录音仍保留；请在稿件列表找到对应录音。');
    }else toast(decision==='skip'?'已跳过这段录音。':'实际读法已确认，已加入训练数据。');
   }finally{delete form.dataset.submitting;buttons.forEach(b=>{if(b.isConnected)b.disabled=false})}
  })});
 }

 async function renderNext(){
  const host=$('#workflow-next');if(!host||!current)return;
  if(current.stage==='ready_to_train'){
   await trainingPanel.mount(host,current);
  }else host.innerHTML='<h2>下一步：准备训练</h2><p>完成录音和待确认项后，系统会自动整理数据并给出训练建议。</p>';
 }

 async function refresh(){
  if(!S.workflow||S.view!=='wizard')return;polling=true;
  const revision=generation;
  try{
   const next=await api('/workflows/'+S.workflow);if(S.view!=='wizard'||next.id!==S.workflow||revision!==generation)return;
   const stageChanged=next.stage!==renderedStage;current=next;
   if(next.stage==='cancelled'){editingSetup=false;setupDraft=null;S.workflow=null;S.cancelNotice='项目已取消，已有素材与结果保留。';await wizard();return}
   if(editingSetup){
    if(next.setup_editable===false){if($('#workflow-edit-warning'))$('#workflow-edit-warning').textContent='稿件已进入第三步，方案已固定。如需重选模型，请取消当前项目。';if($('#workflow-submit'))$('#workflow-submit').disabled=true}
    return;
   }
   if(stageChanged&&!inlineRecordings?.session.active&&!inlineRecordings?.session.starting&&!inlineRecordings?.session.saving){await wizard();return}
   if($('#workflow-writing-progress')){$('#workflow-writing-progress').value=next.course?.generated_count||0;$('#workflow-writing-progress').max=next.course?.target_count||1}
   if($('#workflow-writing-label'))$('#workflow-writing-label').textContent='已保存'+(next.course?.generated_count||0)+'/'+(next.course?.target_count||'待规划')+'段';
   if($('#workflow-count'))$('#workflow-count').textContent='已入集 '+next.accepted_count+' 段';
   for(const segment of next.segments){
    paintStatus($(`[data-workflow-badge="${segment.id}"]`),reviewStatus(segment.recording_state));
    if(segment.check)inlineRecordings?.updateVerification('workflow:'+next.id+':'+segment.id,currentVerification(segment));
   }
   if(next.audio_connection&&(next.audio_connection.state==='ready'||next.audio_connection.source_text_profile_id===serviceProfile?.id)){const status=$('#connected-audio-status');if(status)status.innerHTML=audioStatusHtml(E,next.audio_connection);const message=$('#connected-service-message');if(message)message.textContent=next.audio_connection.state==='ready'?'录音核对已验证，后续采用的录音将发送至上方服务核对。':'采用第一段录音时验证；有歧义会保留录音并请你确认实际读法。'}
   refreshSummary();applyAttentionFilter();renderReviews();renderRerecordNotice();await trainingPanel.refresh(next);
  }finally{polling=false}
 }
 return {wizard};
}
