import test from 'node:test';
import assert from 'node:assert/strict';
import {createTrainingPanel} from '../studio/static/training-ui.js';

test('one start action freezes data, probes, dry-runs and then launches the ordered campaign',async t=>{
 const nodes=new Map(),calls=[];let phase='new';
 const add=selector=>{const node={isConnected:true,hidden:false,disabled:false,textContent:''};let html='';
  Object.defineProperty(node,'innerHTML',{get:()=>html,set:value=>{html=value;for(const [,id] of value.matchAll(/\bid="([^"]+)"/g))if(!nodes.has('#'+id))add('#'+id)}});
  nodes.set(selector,node);return node;
 };
 const host=add('#host');
 const original=globalThis.document;globalThis.document={querySelectorAll:()=>[]};
 t.after(()=>{if(original===undefined)delete globalThis.document;else globalThis.document=original});
 const api=async(path,method,body)=>{
  calls.push({path,method,body});
  if(path==='/engine')return {kind:'local'};
  if(path.endsWith('/freeze'))return {snapshot_id:'snapshot-one'};
  if(path.endsWith('/preflight'))return {status:phase==='done'?'ready':'needs_dry_run',message:'检测通过'};
  if(path.endsWith('/dry-run')){phase='dry';return {id:'dry-one'}}
  if(path.endsWith('/train')){phase='training';return {id:'training-one'}}
  if(path.startsWith('/campaigns?'))return phase==='new'?[]:[phase==='training'?{
   id:'training-one',snapshot_id:'snapshot-one',mode:'training',status:'running',progress:{current_trial:0,trials:[{index:0,total_steps:30,completed_updates:2,status:'running'}]},
  }:{id:'dry-one',snapshot_id:'snapshot-one',mode:'dry_run',status:phase==='done'?'completed':'running'}];
  throw Error(path);
 };
 const panel=createTrainingPanel({$:s=>nodes.get(s),E:s=>String(s??''),S:{view:'wizard'},api,toast:()=>{},guard:f=>f});
 // The DOM boundary supplies form elements; this test never requests a microphone or GPU.
 const form=add('#training-environment');form.elements={kind:{value:'local'}};
 const voice={id:'voice-one',snapshot_id:null};
 await panel.mount(host,voice);
 assert.match(host.innerHTML,/开始训练/);
 await nodes.get('#training-check').onclick();
 assert.equal(phase,'dry');assert.ok(calls.some(c=>c.path.endsWith('/freeze')));
 assert.equal(calls.filter(c=>c.path.endsWith('/train')).length,0);
 phase='done';await panel.refresh({...voice});
 assert.equal(phase,'training');
 assert.equal(calls.filter(c=>c.path.endsWith('/train')).length,1);
 await panel.refresh({...voice});
 assert.equal(calls.filter(c=>c.path.endsWith('/train')).length,1);
 assert.match(nodes.get('#training-progress').innerHTML,/正在训练第1次/);
 assert.match(nodes.get('#training-progress').innerHTML,/value="2" max="30"/);
});

test('planning-only engine cannot accidentally invoke VoxCPM setup or training',async()=>{
 const nodes=new Map(),calls=[],host={isConnected:true};
 Object.defineProperty(host,'innerHTML',{set:value=>{host.html=value;for(const [,id] of value.matchAll(/\bid="([^"]+)"/g))nodes.set('#'+id,{})}});
 const panel=createTrainingPanel({$:s=>nodes.get(s),E:s=>String(s??''),S:{view:'wizard'},
  api:async path=>{calls.push(path);throw Error('must not call '+path)},toast:()=>{},guard:f=>f});
 await panel.mount(host,{id:'cosy-project',model_profile:{name:'CosyVoice3',execution_available:false,tools:['语音token提取']}});
 assert.match(host.html,/自动训练执行器尚未接入/);assert.match(host.html,/导出这个模型的训练数据/);
 assert.deepEqual(calls,[]);
});

test('recovery is automatic in the UI and only unresolved issues offer a continue action',async t=>{
 const nodes=new Map(),calls=[];let attention=false;
 const add=selector=>{const node={isConnected:true};let html='';Object.defineProperty(node,'innerHTML',{get:()=>html,set:value=>{
  html=value;for(const [,id] of value.matchAll(/\bid="([^"]+)"/g))if(!nodes.has('#'+id))add('#'+id);
 }});nodes.set(selector,node);return node};
 const host=add('#host'),form=add('#training-environment');form.elements={kind:{value:'local'}};
 const original=globalThis.document;globalThis.document={querySelectorAll:()=>[]};
 t.after(()=>{if(original===undefined)delete globalThis.document;else globalThis.document=original});
 const voice={id:'voice-recovery',snapshot_id:'frozen'};
 const api=async(path,method)=>{calls.push({path,method});if(path==='/engine')return {kind:'local'};
  if(path.startsWith('/campaigns?'))return [{id:'job',snapshot_id:'frozen',mode:'training',status:attention?'needs_attention':'running',
   progress:{phase:attention?'needs_attention':'recovering',message:attention?'需要释放空间':'系统正在自动处理',trials:[{index:0,status:attention?'needs_attention':'recovering',total_steps:20,completed_updates:4}],
    recovery:{events:[{trial_index:0,status:'applied',summary:'端口占用，已调整'}]}}}];
  if(path==='/campaigns/job/resume')return {};
  throw Error(path);
 };
 const panel=createTrainingPanel({$:s=>nodes.get(s),E:s=>String(s??''),S:{view:'wizard'},api,toast:()=>{},guard:f=>f,openDevices:async()=>calls.push({device:true})});
 await panel.mount(host,voice);
 assert.match(nodes.get('#training-progress').innerHTML,/系统正在自动处理/);
 assert.match(nodes.get('#training-progress').innerHTML,/自动处理记录/);
 assert.doesNotMatch(nodes.get('#training-progress').innerHTML,/id="training-resume"/);
 attention=true;await panel.refresh(voice);
 assert.match(nodes.get('#training-progress').innerHTML,/已处理，继续训练/);
 assert.match(nodes.get('#training-progress').innerHTML,/需要释放空间/);
 await nodes.get('#training-resume').onclick();
 assert.equal(calls.filter(c=>c.path==='/campaigns/job/resume').length,1);
});
