import test from 'node:test';
import assert from 'node:assert/strict';
import {createWorkflowViews} from '../studio/static/workflow-ui.js';

function fixture(t,{editable=true,inlineRecordings,failGenerate=false,recordingProject={}}={}){
 let html='',projects=[];const nodes=new Map(),calls=[],content={};
 Object.defineProperty(content,'innerHTML',{get:()=>html,set:value=>{html=value;nodes.clear();
  for(const [,id] of value.matchAll(/\bid="([^"]+)"/g))nodes.set('#'+id,{value:'',checked:false,textContent:'',
   elements:{model_id:{value:'voxcpm2'},industry:{value:''},purpose:{value:''},include_english:{checked:false}},querySelectorAll:()=>[],reportValidity:()=>true});
  nodes.set('#content',content);
 }});nodes.set('#content',content);
 t.mock.method(globalThis,'setInterval',()=>1);t.mock.method(globalThis,'clearInterval',()=>{});
 const previous=Object.getOwnPropertyDescriptor(globalThis,'document');
 Object.defineProperty(globalThis,'document',{value:{activeElement:null},configurable:true});
 t.after(()=>{if(previous)Object.defineProperty(globalThis,'document',previous);else delete globalThis.document});
 const S={view:'wizard',data:{datasets:[]}};
 const api=async(path,method,body)=>{calls.push({path,method,body});
  if(path==='/models')return [{id:'voxcpm2',name:'VoxCPM2',execution_available:true},{id:'gpt-sovits-v2pro',name:'GPT-SoVITS v2Pro',execution_available:false},{id:'cosyvoice3',name:'CosyVoice3',execution_available:false}].map(m=>({...m,configuration_plan:{model_name:m.name,recording:{target_seconds:1200,segment_seconds:20,recommended_characters:[60,100],training_sample_rate:16000},data:{label:'测试格式',stages:[m.id]},environment:{python:m.id==='cosyvoice3'?'3.10':'3.11',torch:m.id==='cosyvoice3'?'2.3.1':'>=2.5.0',cuda:'驱动匹配',dependencies:[]},environments:{local:{recommendation:'本机检查'},autodl:{recommendation:'实例检查'}},capabilities:{auto_install:m.execution_available,auto_train:m.execution_available},checks:['小步试训'],sources:[]}}));
  if(path==='/api-profiles'||path==='/audio-profiles')return [];
  if(path==='/workflows'&&!method)return projects;
  if(path==='/workflows'&&method==='POST'){projects=[{id:'voice-one',...body,dataset_id:'dataset-one'}];
   return {...projects[0],setup_editable:editable,setup_revision:0,stage:'needs_text_api',segments:[],checks:[]};}
  if(path==='/workflows/voice-one')return {...projects[0],setup_editable:editable,setup_revision:0,stage:'needs_text_api',segments:[],checks:[],...recordingProject};
  if(path==='/workflows/voice-one/setup'&&method==='PUT'){projects=[{...projects[0],...body}];return {...projects[0],setup_editable:true,setup_revision:1,stage:'needs_text_api',segments:[],checks:[]};}
  if(path==='/workflows/voice-one/generate'){if(failGenerate)throw Error('synthetic network disconnect');return {};}
  if(path==='/workflows/voice-one/cancel'){projects=[];return {status:'cancelled',message:'项目已取消，素材保留。',jobs:[]};}
  throw Error('unexpected '+path);
 };
 const views=createWorkflowViews({$:s=>nodes.get(s),E:s=>String(s??''),S,api,load:async()=>{},toast:()=>{},guard:f=>f,options:()=>'',inlineRecordings});
 return {views,S,nodes,calls,html:()=>html};
}

test('beginner start page asks for industry and purpose without training configuration',async t=>{
 const f=fixture(t);await f.views.wizard();
 assert.match(f.html(),/行业或职业/);assert.match(f.html(),/主要用途/);assert.match(f.html(),/生成我的录音稿/);
 assert.doesNotMatch(f.html(),/name="(?:count|categories|learning_rate|lora_rank|split|seed)"/);
});

test('recording flow shows status lights, separate progress and a filter without rebuilding recorders',async t=>{
 const mounted=[];
 const segments=[['good','accepted'],['yellow','needs_confirmation'],['red','needs_recording'],['gray','unrecorded']].map(([id,state],i)=>({
  id,plan_id:'plan',title:id,spoken_text:'这是用于录音的完整句子。',direction:'自然朗读。',recording_state:state,
  check:i<3?{status:id==='red'?'accepted':state,source_id:'source-'+id}:null,clip_id:id==='good'?'clip':null,
 }));
 const inlineRecordings={leave:async()=>{},mount:(host,target)=>mounted.push(target),session:{}};
 const f=fixture(t,{editable:false,inlineRecordings,recordingProject:{stage:'recording',segments,checks:[],accepted_count:1,total_count:4}});
 await f.views.wizard();let form=f.nodes.get('#workflow-create');form.elements.industry.value='教育';form.elements.purpose.value='口播';await form.onsubmit();
 assert.match(f.html(),/采纳进度 1\/4/);assert.match(f.html(),/25%/);
 assert.match(f.html(),/录音已提交 3\/4/);
 assert.match(f.html(),/value="1" max="4" aria-label="合格录音采纳进度"/);
 for(const color of ['green','yellow','red','gray'])assert.match(f.html(),new RegExp('status-'+color));
 assert.equal(mounted.find(target=>target.segment_id==='red').initialTake.status,'needs_recording');
 assert.match(mounted.find(target=>target.segment_id==='red').initialTake.message,/失效/);
 const card=f.nodes.get('#workflow-task-good'),before=f.calls.length,filter=f.nodes.get('#workflow-attention-only');
 inlineRecordings.session.active={};filter.checked=true;filter.onchange();
 assert.notEqual(card.hidden,true);
 inlineRecordings.session.active=null;filter.onchange();
 assert.equal(card.hidden,true);assert.equal(f.nodes.get('#workflow-task-red').hidden,false);
 assert.equal(f.nodes.get('#workflow-task-gray').hidden,true);
 assert.equal(f.nodes.get('#workflow-task-good'),card);assert.equal(f.calls.length,before);
});

test('step two can return to setup with the purpose intact and change the selected model',async t=>{
 const f=fixture(t);await f.views.wizard();
 let form=f.nodes.get('#workflow-create');form.elements.industry.value='教育';form.elements.purpose.value='课程口播';
 await form.onsubmit();assert.match(f.html(),/id="workflow-step-1"/);
 await f.nodes.get('#workflow-step-1').onclick();
 form=f.nodes.get('#workflow-create');assert.ok(form);
 assert.match(f.html(),/value="教育"/);assert.match(f.html(),/课程口播/);
 form.elements.industry.value='教育';form.elements.purpose.value='课程口播';form.elements.model_id.value='voxcpm2';
 await form.onsubmit();
 const saved=f.calls.find(c=>c.path==='/workflows/voice-one/setup');
 assert.equal(saved.body.model_id,'voxcpm2');assert.equal(saved.body.setup_revision,0);
 assert.ok(f.calls.some(c=>c.path==='/workflows/voice-one/generate'));
});

test('third step has no backward controls but cancellation returns to an empty first step',async t=>{
 const f=fixture(t,{editable:false});await f.views.wizard();
 const form=f.nodes.get('#workflow-create');form.elements.industry.value='教育';form.elements.purpose.value='课程';await form.onsubmit();
 assert.doesNotMatch(f.html(),/id="workflow-step-1"/);
 assert.doesNotMatch(f.html(),/id="workflow-edit"/);
 await f.nodes.get('#workflow-cancel-project').onclick();
 assert.equal(f.nodes.get('#workflow-cancel-panel').hidden,false);
 await f.nodes.get('#workflow-cancel-confirm').onclick();
 assert.equal(f.S.workflow,null);assert.ok(f.nodes.get('#workflow-create'));
 assert.equal(f.S.workflowRequestId,null);
 assert.match(f.html(),/项目已取消，素材保留/);
});

test('returning to step two without saving preserves the pending edit and makes no write request',async t=>{
 const f=fixture(t);await f.views.wizard();let form=f.nodes.get('#workflow-create');
 form.elements.industry.value='教育';form.elements.purpose.value='原用途';await form.onsubmit();
 await f.nodes.get('#workflow-step-1').onclick();form=f.nodes.get('#workflow-create');
 form.elements.industry.value='教育';form.elements.purpose.value='修改后的用途';form.oninput();
 await f.nodes.get('#workflow-step-2').onclick();await f.nodes.get('#workflow-step-1').onclick();
 assert.match(f.html(),/修改后的用途/);
 assert.equal(f.calls.filter(c=>c.method==='PUT').length,0);
});

test('a local recording draft blocks setup changes while keeping cancellation available',async t=>{
 const inlineRecordings={leave:async()=>{},session:{store:{list:async()=>[{meta:{dataset_id:'dataset-one'}}]}}};
 const f=fixture(t,{inlineRecordings});await f.views.wizard();const form=f.nodes.get('#workflow-create');
 form.elements.industry.value='教育';form.elements.purpose.value='口播';await form.onsubmit();
 await f.nodes.get('#workflow-step-1').onclick();
 assert.ok(!f.nodes.get('#workflow-create'));assert.ok(f.nodes.get('#workflow-cancel-project'));
});

test('a generation failure after saving setup leaves the user on step two instead of submitting a new project',async t=>{
 const f=fixture(t,{failGenerate:true});await f.views.wizard();let form=f.nodes.get('#workflow-create');
 form.elements.industry.value='教育';form.elements.purpose.value='口播';await form.onsubmit();
 await f.nodes.get('#workflow-step-1').onclick();form=f.nodes.get('#workflow-create');
 form.elements.industry.value='教育';form.elements.purpose.value='口播';
 await assert.rejects(form.onsubmit(),/synthetic network/);
 assert.ok(!f.nodes.get('#workflow-create'));assert.equal(f.S.workflow,'voice-one');
 assert.equal(f.calls.filter(c=>c.path==='/workflows'&&c.method==='POST').length,1);
});

test('unconnected API saves purpose and shows the next connection action',async t=>{
 const f=fixture(t);await f.views.wizard();
 const form=f.nodes.get('#workflow-create');form.elements.industry.value='AI工具讲解';form.elements.purpose.value='短视频口播';
 await form.onsubmit({preventDefault(){}});
 assert.equal(f.S.workflow,'voice-one');
 assert.match(f.html(),/用途已保存/);assert.match(f.html(),/连接并测试文本API/);
 assert.ok(f.calls.some(c=>c.path==='/workflows'&&c.method==='POST'&&c.body.industry==='AI工具讲解'));
});

test('selecting an engine submits one model and explains three independent experiments',async t=>{
 const f=fixture(t);await f.views.wizard();
 assert.match(f.html(),/可准备数据，训练待接入/);
 assert.match(f.html(),/同一模型训练三次/);
 const form=f.nodes.get('#workflow-create');form.elements.model_id.value='gpt-sovits-v2pro';
 form.elements.industry.value='教育';form.elements.purpose.value='课程口播';
 await form.onsubmit({preventDefault(){}});
 const request=f.calls.find(c=>c.path==='/workflows'&&c.method==='POST');
 assert.equal(request.body.model_id,'gpt-sovits-v2pro');assert.equal(typeof request.body.model_id,'string');
 assert.doesNotMatch(f.html(),/name="model_id"/); // model cannot silently change after creation
});


test('changing selected model updates its environment plan and keeps the occupation draft',async t=>{
 const f=fixture(t);await f.views.wizard();assert.match(f.html(),/PyTorch >=2.5.0/);
 const form=f.nodes.get('#workflow-create');form.elements.industry.value='教育';form.elements.purpose.value='课程口播';form.elements.model_id.value='cosyvoice3';
 const calls=f.calls.length;f.nodes.get('#workflow-model').onchange();
 assert.match(f.nodes.get('#workflow-model-note').innerHTML,/PyTorch 2.3.1/);
 assert.match(f.nodes.get('#workflow-model-note').innerHTML,/自动安装尚未接入/);
 assert.equal(f.S.wizardDraft.model_id,'cosyvoice3');assert.equal(f.S.wizardDraft.industry,'教育');
 assert.equal(f.calls.length,calls);
});
