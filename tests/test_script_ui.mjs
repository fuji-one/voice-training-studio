import test from 'node:test';
import assert from 'node:assert/strict';
import {createScriptViews} from '../studio/static/script-ui.js';

// View-unit fixture: render the actual module with only its DOM/API boundaries replaced.
// This does not claim browser-layout or physical-device acceptance.
function fixture(t,{datasets=[],profiles=[],plans=[],...initial}={}){
 const nodes=new Map(),forms=new Map(),calls=[],messages=[];
 function element(){return {value:'',checked:false,disabled:false,isConnected:true,textContent:'',
  focus(){},reportValidity(){return true},elements:Object.fromEntries(
   ['profession','purpose','weak_points','terms','include_english'].map(k=>[k,{value:'',checked:false}]))}}
 let markup='';const content=element();
 Object.defineProperty(content,'innerHTML',{get:()=>markup,set:html=>{markup=html;nodes.clear();
  for(const [,id] of html.matchAll(/\bid="([^"]+)"/g))nodes.set('#'+id,element());
  nodes.set('#content',content);
  const button=nodes.get('#generate-api');if(button)button.disabled=/<button id="generate-api"[^>]*\bdisabled\b/.test(html);
 }});
 nodes.set('#content',content);
 t.mock.method(globalThis,'setInterval',()=>1);
 t.mock.method(globalThis,'clearInterval',()=>{});
 const oldFormData=Object.getOwnPropertyDescriptor(globalThis,'FormData');
 Object.defineProperty(globalThis,'FormData',{value:class{constructor(form){this.form=form}get(k){return this.form.elements[k]?.value??''}},configurable:true});
 t.after(()=>Object.defineProperty(globalThis,'FormData',oldFormData));
 const oldDocument=Object.getOwnPropertyDescriptor(globalThis,'document');
 Object.defineProperty(globalThis,'document',{value:{querySelectorAll:()=>[]},configurable:true});
 t.after(()=>{if(oldDocument)Object.defineProperty(globalThis,'document',oldDocument);else delete globalThis.document});
 const S={view:'scripts',data:{datasets},...initial};
 const api=async(path,...args)=>{calls.push([path,...args]);
  if(path==='/api-profiles')return profiles;if(path==='/script-plans')return plans;if(path==='/courses')return [];
  if(path==='/script-plans/builtin')return {id:'builtin-plan',request:{dataset_id:'created-dataset'}};
  if(path==='/script-plans/preview')return {model:'VoxCPM2',training_method:'LoRA',dataset_name:'声音',
   target_total_seconds:1200,accepted_seconds:0,pending_estimated_seconds:0,message:'录音安排',
   category_allocation:{common:12},recommended_characters:[60,100],batch_count:12,
   target_seconds_per_segment:20,reasons:[],basis:'起步规划'};
  throw Error('Unexpected API call: '+path);
 };
 const views=createScriptViews({$:selector=>nodes.get(selector)||null,E:s=>String(s??''),S,api,
  load:async()=>{},toast:(text,error=false)=>messages.push({text,error}),
  guard:fn=>fn,form:(id,fn)=>forms.set(id,fn),buttons:()=>{},options:()=>''});
 return {views,S,nodes,forms,calls,messages,html:()=>markup};
}

test('new workspace renders API guidance with no plan, dataset, or key',async t=>{
 const f=fixture(t);
 await assert.doesNotReject(f.views.scripts());
 assert.match(f.html(),/尚未连接文本API/);
 assert.ok(f.nodes.get('#setup-api'));
 assert.equal(f.nodes.get('#generate-api').disabled,true);
 assert.ok(f.nodes.get('#generate-builtin'));
 await f.forms.get('script-generate')();
 assert.ok(!f.calls.some(([path,method])=>path==='/courses'&&method==='POST'));
 assert.match(f.messages.at(-1).text,/设置并测试/);
 assert.equal(f.messages.at(-1).error,false);
});

for(const [name,profile,notice] of [
 ['session key is missing',{has_key:false,test_status:'not_tested'},/密钥.*(填写|失效)/],
 ['configuration has not been tested',{has_key:true,test_status:'not_tested'},/尚未测试通过/],
 ['connection test failed',{has_key:true,test_status:'failed'},/连接测试失败/],
]){
 test(name+' displays an actionable prompt and blocks generation',async t=>{
  const f=fixture(t,{datasets:[{id:'dataset-one'}],profiles:[{id:'profile-one',name:'My API',...profile}]});
  await f.views.scripts();
  assert.match(f.html(),notice);
  assert.equal(f.nodes.get('#generate-api').disabled,true);
  await f.forms.get('script-generate')();
  assert.ok(!f.calls.some(([path,method])=>path==='/courses'&&method==='POST'));
  assert.equal(f.messages.at(-1).error,false);
  f.nodes.get('#setup-api').onclick();
  assert.equal(f.S.view,'settings');
  assert.equal(f.S.apiProfile,'profile-one');
 });
}

test('connected API and an empty workspace render a blank usable form',async t=>{
 const f=fixture(t,{profiles:[{id:'ready',name:'Tested API',has_key:true,test_status:'passed'}]});
 await assert.doesNotReject(f.views.scripts());
 assert.match(f.html(),/文本API已连接/);
 assert.equal(f.nodes.get('#generate-api').disabled,false);
 assert.equal(f.nodes.get('#script-generate').elements.profession.value,'');
});

test('stale task and dataset selection safely fall back to an empty workspace',async t=>{
 const f=fixture(t,{plan:'deleted-plan',dataset:'deleted-dataset'});
 await assert.doesNotReject(f.views.scripts());
 assert.match(f.html(),/尚未连接文本API/);
 assert.equal(f.nodes.get('#script-generate').elements.purpose.value,'');
});

test('saved draft is restored only for its existing dataset',async t=>{
 const f=fixture(t,{datasets:[{id:'dataset-one'}],dataset:'dataset-one',scriptDraft:{
  dataset_id:'dataset-one',profession:'中文讲解创作者',purpose:'讲解工具',weak_points:'年份',terms:'神经网络',include_english:false}});
 await f.views.scripts();
 assert.equal(f.nodes.get('#script-generate').elements.profession.value,'中文讲解创作者');
 assert.equal(f.nodes.get('#script-generate').elements.purpose.value,'讲解工具');
});

test('offline practice still generates when the API is disconnected',async t=>{
 const f=fixture(t);
 await f.views.scripts();
 f.nodes.get('#script-generate').elements.profession.value='中文讲解创作者';
 f.nodes.get('#script-generate').elements.purpose.value='讲解工具';
 await f.nodes.get('#generate-builtin').onclick();
 assert.ok(f.calls.some(([path,method])=>path==='/script-plans/builtin'&&method==='POST'));
 assert.ok(!f.calls.some(([path,method])=>path==='/courses'&&method==='POST'));
 assert.equal(f.S.plan,'builtin-plan');
});

test('each saved task renders its own recording panel below the script without a recording-page redirect',async t=>{
 const segment={id:'segment-one',title:'完整口播',category:'common',spoken_text:'这是保留完整语境的一段口播正文。',
  direction:'自然朗读。',original_text:'练习稿',estimated_seconds:10,review_status:'pending',readings:[]};
 const plan={id:'plan-one',name:'录音任务',source:'builtin',request:{dataset_id:'dataset-one',profession:'创作者',purpose:'讲解工具'},
  segments:[segment],coverage:{common:1},estimated_seconds:10};
 const f=fixture(t,{datasets:[{id:'dataset-one'}],plans:[plan],plan:plan.id});
 await f.views.scripts();
 assert.match(f.html(),/data-inline-recorder="task:segment-one"/);
 assert.ok(f.html().indexOf('data-inline-recorder="task:segment-one"')>f.html().indexOf(segment.spoken_text));
 assert.match(f.html(),/确认采用并关联本稿/);
 assert.doesNotMatch(f.html(),/data-open-recorder=/);
});

test('pronunciation tasks show the category and pinyin guidance beside the Chinese script',async t=>{
 const segment={id:'pronunciation-one',title:'银行与行走',category:'pronunciation',spoken_text:'办理银行业务后，我们沿着小路行走到服务中心。',
  direction:'读法提示不读出，录后回听。',original_text:'银行与行走',estimated_seconds:15,review_status:'pending',readings:[{written:'银行',spoken:'háng'}]};
 const plan={id:'pronunciation-plan',name:'读音练习',source:'builtin',request:{dataset_id:'dataset-one',profession:'创作者',purpose:'讲解'},
  segments:[segment],coverage:{pronunciation:1},estimated_seconds:15};
 const f=fixture(t,{datasets:[{id:'dataset-one'}],plans:[plan],plan:plan.id});await f.views.scripts();
 assert.match(f.html(),/读音与语境/);assert.match(f.html(),/háng/);
 assert.match(f.html(),/data-inline-recorder="task:pronunciation-one"/);
});
