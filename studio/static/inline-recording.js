import {DraftStore,RecorderController} from './recorder.js?v=review-feedback-060a3';
import {userErrorMessage} from './ui-errors.js';
import {mediaPlaying,playbackMessage} from './playback-guard.js?v=review-feedback-060a3';
import {inlineStatus,paintStatus,statusBadgeHtml} from './recording-status.js?v=review-feedback-060a3';

const sha256=async blob=>Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',await blob.arrayBuffer())),n=>n.toString(16).padStart(2,'0')).join('');

export class InlineRecordingSession{
 constructor({api,store=new DraftStore(),makeRecorder,onChange=()=>{},hashBlob=sha256,isPlaybackActive=mediaPlaying}={}){
  Object.assign(this,{api,store,onChange,hashBlob,isPlaybackActive});this.makeRecorder=makeRecorder||((options)=>new RecorderController({store,...options}));
  this.states=new Map();this.active=null;this.starting=false;this.saving=false;this.generation=0;
 }
 state(target){if(!this.states.has(target.key))this.states.set(target.key,{status:'idle',blob:null,meta:null,draftId:null,source:null,level:0});return this.states.get(target.key)}
 emit(target,updates){Object.assign(this.state(target),updates);this.onChange(target,this.state(target));return this.state(target)}
 async start(target){
  if(this.isPlaybackActive())throw Error(playbackMessage);
  if(this.saving)throw Error('正在保存录音，请完成后再开始下一段。');
  if(this.starting)throw Error('正在准备麦克风，请稍候。');
  if(this.active)await this.stop();
  this.starting=true;const generation=this.generation;let recorder;
  try{
   this.emit(target,{status:'preparing',error:null});
   const task=await target.resolveTask();
   if(this.isPlaybackActive())throw Error(playbackMessage);
   if(generation!==this.generation||target.isCurrent?.()===false)return this.emit(target,{status:'idle'});
   const meta={...task,target_key:target.key};
   if(!meta.dataset_id||!meta.plan_id||!meta.segment_id||!meta.text_sha256)throw Error('稿件尚未保存完整，请刷新后重新开始。');
   target.onTask?.(meta);
   recorder=this.makeRecorder({onLevel:level=>this.emit(target,{level}),onError:error=>{
    if(this.active?.recorder===recorder)this.active=null;
    this.emit(target,{status:'error',error:userErrorMessage(error),level:0});
   }});
   this.active={target,recorder};
   await recorder.start(meta);
   if(generation!==this.generation||target.isCurrent?.()===false){
    const blob=await recorder.stop();
    return this.emit(target,{status:'preview',meta,blob,draftId:recorder.currentId,level:0});
   }
   return this.emit(target,{status:'recording',meta,blob:null,draftId:recorder.currentId,source:null,verification:null,startedAt:Date.now(),level:0});
  }catch(error){
   if(recorder?.active)await recorder.stop();
   this.emit(target,{status:'error',error:userErrorMessage(error),level:0});throw error;
  }finally{
   this.starting=false;if(this.active?.recorder===recorder&&!recorder?.active)this.active=null;
  }
 }
 async stop(){
  const active=this.active;if(!active||!active.recorder.active)return null;
  this.active=null;
  const blob=await active.recorder.stop();
  this.emit(active.target,{status:'preview',blob,level:0});return blob;
 }
 async leave(){this.generation++;await this.stop()}
 async draftsFor(target){
  return (await this.store.list()).filter(row=>{
   const m=row.meta||{};
   return m.target_key===target.key||
    (target.plan_id&&m.plan_id===target.plan_id&&m.segment_id===target.segment_id)||
    (target.builtin_id&&m.builtin_id===target.builtin_id&&(!target.dataset_id||m.dataset_id===target.dataset_id));
  }).sort((a,b)=>b.created_at-a.created_at);
 }
 async restore(target,id){
  if(this.saving)throw Error('正在保存录音，请完成后再恢复草稿。');
  if(this.active||this.starting)throw Error('请先结束当前录音，再恢复草稿。');
  const row=(await this.draftsFor(target)).find(r=>r.id===id);
  if(!row)throw Error('这份草稿不属于当前稿件，请刷新后重试。');
  const blob=await this.store.blob(id);
  if(!blob.size)throw Error('草稿尚未保存到有效声音，请重新录制。');
  return this.emit(target,{status:'preview',draftId:id,meta:{...row.meta},blob,source:null,
    error:row.finished?null:'这是中断后恢复的部分录音，请回听完整性再采用。'});
 }
 async adopt(target){
  if(this.saving)throw Error('正在保存录音，请稍候，不必重复采用。');
  this.saving=true;
  try{
   const ctx=this.state(target);
   if(ctx.blob&&ctx.meta)this.emit(target,{status:'uploading',error:null});
   return await this.uploadTake(target);
  }catch(error){this.emit(target,{status:this.state(target).blob?'preview':'error',error:userErrorMessage(error)});throw error}
  finally{this.saving=false}
 }
 async validateText(meta,target){
  if(target.isTextCurrent?.(meta)===false)throw Error('录音后正文已修改，请恢复录音时的正文或重新录制。');
  const plans=await this.api('/script-plans');
  const plan=plans.find(p=>p.id===meta.plan_id),segment=plan?.segments.find(s=>s.id===meta.segment_id);
  if(plan?.request.dataset_id!==meta.dataset_id||segment?.text_sha256!==meta.text_sha256||segment.review_status!=='confirmed'){
   throw Error('录音后正文或确认状态已改变，请恢复录音时的正文或重新录制。');
  }
  if(target.isTextCurrent?.(meta)===false)throw Error('录音后正文已修改，请恢复录音时的正文或重新录制。');
 }
 async uploadTake(target){
  if(this.active||this.starting)throw Error('请先结束录音并试听，再确认采用。');
  const ctx=this.state(target);if(!ctx.blob?.size||!ctx.meta)throw Error('请先录制或恢复这段稿件的录音。');
  const meta={...ctx.meta},blob=ctx.blob;
  if(!meta.text_sha256)throw Error('旧版草稿没有保存正文版本，请下载录音后在录音箱回听、确认关联。');
  await this.validateText(meta,target);
  this.emit(target,{status:'uploading',error:null});
  try{
   let source=ctx.source;
   if(source?.status==='conversion_failed')source=await this.api('/sources/'+source.id+'/retry','POST');
   if(!source){
    const data=new FormData(),ext=blob.type.includes('mp4')?'m4a':blob.type.includes('ogg')?'ogg':'webm';
    data.set('audio',blob,'recording-'+ctx.draftId+'.'+ext);
    data.set('origin','recorder');data.set('plan_id',meta.plan_id);data.set('segment_id',meta.segment_id);
    data.set('expected_text_sha256',meta.text_sha256);
    try{source=await this.api('/datasets/'+meta.dataset_id+'/sources','POST',data)}
    catch(error){
     // A response can be lost after a successful upload. Recover only an exact hash and task match.
     try{const hash=await this.hashBlob(blob),sources=await this.api('/datasets/'+meta.dataset_id+'/sources');
      source=sources.find(s=>s.sha256===hash&&s.plan_id===meta.plan_id&&s.segment_id===meta.segment_id&&s.recorded_text_sha256===meta.text_sha256);
     }catch{/* keep the original error and local draft */}
     if(!source)throw error;
    }
   }
   if(source.plan_id!==meta.plan_id||source.segment_id!==meta.segment_id)throw Error('录音关联返回异常，草稿已保留，请刷新后检查。');
   ctx.source=source;await this.validateText(meta,target);
   return this.emit(target,{status:source.status==='ready'?'saved':'conversion_failed',source,
    error:source.status==='ready'?null:source.error||'原件已收到，转换尚未成功；可重试。'});
  }catch(error){this.emit(target,{status:'preview',error:userErrorMessage(error)});throw error}
 }
}

export function recorderPanelHtml(E,target){
 return `<div class="inline-recorder" data-inline-recorder="${E(target.key)}"><div class="row spread"><h3>录制这段稿件</h3>${statusBadgeHtml(E,inlineStatus({status:'idle'}),{inline:true})}</div>
 <p class="small">开始录音即确认上面的正文；录音会自动关联本稿，采用后还需内容核对。</p>
 <div class="row"><span data-rec-time>00:00</span><meter data-rec-level min="0" max="1" value="0" aria-label="本段录音音量"></meter></div>
 <div class="row"><button type="button" class="primary" data-rec-start>开始录音</button><button type="button" data-rec-stop disabled>结束并试听</button><button type="button" data-rec-again disabled>重录这段</button></div>
 <p data-rec-playback class="small" role="status" hidden>正在播放录音，请暂停或等待播放结束后再重录。</p>
 <audio data-rec-preview controls hidden></audio><div class="row"><button type="button" data-rec-adopt disabled>确认采用并关联本稿</button><a data-rec-download class="button small" hidden>下载此录音</a></div>
 <p data-rec-message role="status" class="small">录音和草稿均归属于这段稿件。</p><button type="button" data-rec-check hidden>继续自动校对</button><div data-rec-drafts></div></div>`;
}

export function createInlineRecordings({api,toast,store=new DraftStore(),makeRecorder}={}){
 const bindings=new Map();let viewGeneration=0;
 const session=new InlineRecordingSession({api,store,makeRecorder,onChange:target=>{const b=bindings.get(target.key);if(b)paint(b)}});
 function paint(b){
  if(!b.host.isConnected)return;
  const s=session.state(b.target),q=selector=>b.host.querySelector(selector);
  const busy=['preparing','recording','uploading'].includes(s.status),playing=mediaPlaying();
  const retry=q('[data-rec-check]');if(retry){retry.hidden=!b.target.onSaved||s.status!=='saved'||!s.source||['accepted','queued','running','needs_confirmation'].includes(s.verification?.status);retry.disabled=busy}
  q('[data-rec-start]').disabled=busy||playing;q('[data-rec-stop]').disabled=s.status!=='recording';
  q('[data-rec-again]').disabled=busy||playing||(!s.blob&&!s.source);q('[data-rec-adopt]').disabled=busy||!s.blob||s.status==='saved';
  if(q('[data-rec-playback]'))q('[data-rec-playback]').hidden=!playing;
  q('[data-rec-level]').value=s.level;
  paintStatus(q('[data-rec-state]'),inlineStatus(s));
  q('[data-rec-message]').textContent=s.error||(s.status==='saved'&&s.verification?s.verification.message+(['failed','interrupted','needs_audio_api'].includes(s.verification.status)?' 录音已保存；服务未连接时先连接，已连接可点继续校对，不需要重录。':''):s.status==='saved'?'已关联《'+s.meta.title+'》，可以继续录下一段；此录音仍待内容核对。':
   s.status==='recording'?'正在录制《'+s.meta.title+'》，读错可停一两秒后整句重读。':
   s.status==='preview'?'请试听后确认采用。采用后会直接关联《'+(s.meta?.title||'当前稿件')+'》。':'录音和草稿均归属于这段稿件。');
  if(s.blob&&s.blob!==b.blob){if(b.url)URL.revokeObjectURL(b.url);b.blob=s.blob;b.sourcePreviewId=null;b.url=URL.createObjectURL(s.blob);
   q('[data-rec-preview]').src=b.url;q('[data-rec-preview]').hidden=false;
   const link=q('[data-rec-download]');link.href=b.url;link.download='recording-'+s.draftId+'.'+(s.blob.type.includes('mp4')?'m4a':s.blob.type.includes('ogg')?'ogg':'webm');link.hidden=false;
  }
  if(!s.blob&&s.source&&b.sourcePreviewId!==s.source.id){b.sourcePreviewId=s.source.id;q('[data-rec-preview]').src='/api/sources/'+s.source.id+'/audio'}
  q('[data-rec-preview]').hidden=!(s.blob||s.source)||['preparing','recording'].includes(s.status);
  if(s.status==='recording'&&!b.clock)b.clock=setInterval(()=>{if(!b.host.isConnected)return;const seconds=Math.floor((Date.now()-s.startedAt)/1000);
   q('[data-rec-time]').textContent=String(Math.floor(seconds/60)).padStart(2,'0')+':'+String(seconds%60).padStart(2,'0');
   if(seconds>=3600)session.stop().catch(showError);
  },250);
  if(s.status!=='recording'){clearInterval(b.clock);b.clock=null}
  b.target.onLock?.(busy);
 }
 function showError(error){toast(userErrorMessage(error),true)}
 async function refreshDrafts(b){
  try{
   const rows=await session.draftsFor(b.target);if(!b.host.isConnected)return;
   const node=b.host.querySelector('[data-rec-drafts]');node.replaceChildren();
   if(!rows.length)return;
   const details=document.createElement('details'),summary=document.createElement('summary');summary.textContent='本稿暂存录音（'+rows.length+'）';details.append(summary);
   for(const row of rows){const line=document.createElement('p'),button=document.createElement('button');button.type='button';button.textContent='恢复试听';
    line.append(document.createTextNode(new Date(row.created_at).toLocaleString()+' · '+(row.finished?'已结束':'曾中断')+' '));
    button.onclick=()=>session.restore(b.target,row.id).catch(showError);line.append(button);details.append(line);
   }node.append(details);
  }catch(error){if(b.host.isConnected)b.host.querySelector('[data-rec-message]').textContent='本地暂存暂不可用：'+userErrorMessage(error)}
 }
 function mount(host,target){
  if(!host)return;const generation=viewGeneration;
  target={...target,isCurrent:()=>generation===viewGeneration&&host.isConnected};
  const b={host,target,url:null,blob:null,clock:null};bindings.set(target.key,b);
  if(target.initialTake&&session.state(target).status==='idle'){
   Object.assign(session.state(target),{status:'saved',meta:target.initialTake.meta,source:{id:target.initialTake.source_id},verification:target.initialTake});
  }
  else if(target.initialTake&&session.state(target).status==='saved'&&session.state(target).source?.id===target.initialTake.source_id){
   Object.assign(session.state(target),{verification:target.initialTake,error:null});
  }
  const bind=(selector,fn)=>{host.querySelector(selector).onclick=async()=>{try{await fn()}catch(error){showError(error)}finally{paint(b);await refreshDrafts(b)}}};
  bind('[data-rec-start]',()=>session.start(target));bind('[data-rec-again]',()=>session.start(target));
  bind('[data-rec-stop]',()=>session.stop());bind('[data-rec-adopt]',async()=>{
   const take=await session.adopt(target);
   if(target.onSaved&&take.status==='saved'){
    const job=await target.onSaved(take.source,take.meta);session.emit(target,{verification:job});
   }
  });
  if(host.querySelector('[data-rec-check]'))bind('[data-rec-check]',async()=>{
   const take=session.state(target);if(target.onSaved&&take.source){const job=await target.onSaved(take.source,take.meta);session.emit(target,{verification:job,error:null})}
  });
  paint(b);refreshDrafts(b);
 }
 async function leave(){viewGeneration++;try{await session.leave()}finally{
  for(const b of bindings.values()){b.host.querySelector('[data-rec-preview]')?.pause?.();clearInterval(b.clock);if(b.url)URL.revokeObjectURL(b.url);b.target.onLock?.(false)}bindings.clear();
 }}
 const playbackChanged=event=>{
  if(event.type==='play'&&(session.active||session.starting)){event.target?.pause?.();toast('正在录音，请结束后再播放。',true)}
  for(const b of bindings.values())paint(b);
 };
 for(const name of ['play','pause','ended','emptied'])globalThis.document?.addEventListener?.(name,playbackChanged,true);
 if(typeof window!=='undefined')window.addEventListener('pagehide',()=>{leave().catch(()=>{})});
 function updateVerification(key,job){const target=bindings.get(key)?.target;if(!target)return;
  const state=session.state(target);if(state.status==='saved'&&state.source?.id===job.source_id)session.emit(target,{verification:job,error:null});
 }
 return {mount,leave,session,updateVerification};
}
