import {userErrorMessage} from './ui-errors.js';
import {recordingGuideHtml} from './recording-guide.js';
import {recorderPanelHtml} from './inline-recording.js';

export function createCorpusViews({$,E,S,api,load,toast,guard,inlineRecordings}){
 let material=null;
 async function corpus(){
  await inlineRecordings?.leave();
  material=material||await api('/corpus');
  if(S.view!=='corpus')return;
  const chinese=material.segments.filter(s=>s.category!=='english');
  const english=material.segments.filter(s=>s.category==='english');
  const activeDataset=S.data.datasets.find(d=>d.id===S.dataset)||S.data.datasets.at(-1);
  const taskKey=s=>'builtin:'+(activeDataset?.id||'new')+':'+s.builtin_id;
  const visible=material.segments.filter(s=>S.corpusEnglish||s.category!=='english');
  $('#content').innerHTML=`<div class="intro">内置中文录音稿可直接浏览、照读，无需连接API。在每段稿件下面开始录音，采用后自动关联，再核对内容。</div>
  <div class="card"><div class="row spread"><h2>内置录音稿库</h2><span class="badge good">${chinese.length}段中文 · ${english.length}段可选英语</span></div>
  <p>覆盖数字与单位、符号与编号、常用口播、中文专业名词、语气与节奏，以及多音字、同音词和易混读音。数字、符号和读音练习提供建议读法，拼音与录音提示不读出。</p>
  <p class="small">读音练习请先看提示，录后回听。文字核对不能代替声调核验；同音词要结合上下文确认字形。补录效果需要用新句子试听验证。</p>
  ${recordingGuideHtml(E)}
  <label><input id="corpus-english" type="checkbox" ${S.corpusEnglish?'checked':''}> 我能准确朗读少量英语，显示英语与中英混读稿</label>
  <div class="row"><button id="use-builtin-corpus" class="primary">创建本次内置稿录音任务</button><button id="go-corpus-tasks">查看已有录音任务</button></div>
  <p id="corpus-result" class="small" role="status"></p>
  <div class="hint">不用填写职业或用途。系统按当前数据安排本次任务，并跳过已安排的重复稿；本页可浏览全部内置稿。通用素材有限，后续可按用途连接API补充，不用重复稿凑训练时长。</div></div>
  ${Object.entries(material.categories).filter(([category])=>visible.some(s=>s.category===category)).map(([category,label])=>`<section><div class="row spread"><h2>${E(label)}</h2><span class="caption">${visible.filter(s=>s.category===category).length}段</span></div>
  ${visible.filter(s=>s.category===category).map(s=>`<article class="card"><h3>${E(s.title)}</h3><p class="caption">录音提示（不读出）：${E(s.direction)}</p><p class="recording-script" data-corpus-body>${E(s.spoken_text)}</p>${s.readings.length?`<details><summary>查看原始写法与建议读法</summary><p>${E(s.original_text)}</p>${s.readings.map(r=>`<p class="small">${E(r.written)} → ${E(r.spoken)}</p>`).join('')}</details>`:''}${recorderPanelHtml(E,{key:taskKey(s),title:s.title})}</article>`).join('')}</section>`).join('')}`;
  if(inlineRecordings)for(const item of visible){
   const host=$(`[data-inline-recorder="${taskKey(item)}"]`);let displayedText=item.spoken_text;
   inlineRecordings.mount(host,{key:taskKey(item),builtin_id:item.builtin_id,dataset_id:activeDataset?.id,
    resolveTask:async()=>{
     const task=await api('/script-plans/builtin/segment','POST',{builtin_id:item.builtin_id,
      dataset_id:S.dataset||activeDataset?.id||null,include_english:!!S.corpusEnglish});
     S.dataset=task.dataset_id;
     if(task.segment.spoken_text!==displayedText){displayedText=task.segment.spoken_text;
      host.closest('article').querySelector('[data-corpus-body]').textContent=displayedText;
      throw Error('这段稿件已有保存的修改，已显示最新正文。请确认后再次点击开始录音。');
     }
     const saved=await api(`/script-plans/${task.plan_id}/segments/${task.segment.id}`,'PATCH',{
      spoken_text:task.segment.spoken_text,direction:task.segment.direction,review_status:'confirmed'});
     const segment=saved.segments.find(s=>s.id===task.segment.id);
     return {dataset_id:task.dataset_id,plan_id:task.plan_id,segment_id:segment.id,builtin_id:item.builtin_id,
      title:segment.title,spoken_text:segment.spoken_text,text_sha256:segment.text_sha256};
    },
   });
  }
  $('#corpus-english').onchange=guard(async event=>{S.corpusEnglish=event.target.checked;await corpus()});
  $('#go-corpus-tasks').onclick=guard(async()=>{S.view='scripts';await load()});
  $('#use-builtin-corpus').onclick=guard(async()=>{
   const button=$('#use-builtin-corpus'),result=$('#corpus-result');button.disabled=true;result.textContent='正在安排录音任务…';
   const dataset=S.data.datasets.find(d=>d.id===S.dataset)||S.data.datasets.at(-1);
   const draft=dataset&&S.scriptDraft?.dataset_id===dataset.id?S.scriptDraft:null;
   const body={profession:draft?.profession?.trim()||'中文口播创作者',
    purpose:draft?.purpose?.trim()||'录制中文通用口播，练习数字、符号、常用语、专业名词和语气。',
    weak_points:draft?.weak_points||'',terms:draft?.terms||'',include_english:!!S.corpusEnglish,dataset_id:dataset?.id||null};
   try{
    const plan=await api('/script-plans/builtin','POST',body);
    S.plan=plan.id;S.course=null;S.dataset=plan.request.dataset_id;S.scriptDraft={...body,dataset_id:S.dataset};
    S.view='scripts';await load();toast('已安排'+plan.segments.length+'段内置稿，请确认读法后录音。');
   }catch(error){if(result.isConnected)result.textContent=userErrorMessage(error);toast(userErrorMessage(error));}
   finally{if(button.isConnected)button.disabled=false}
  });
 }
 return {corpus};
}
