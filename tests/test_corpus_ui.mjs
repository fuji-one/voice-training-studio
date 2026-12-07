import test from 'node:test';
import assert from 'node:assert/strict';
import {createCorpusViews} from '../studio/static/corpus-ui.js';

function fixture({datasets=[],dataset,scriptDraft}={}){
 const nodes=new Map(),calls=[],messages=[];let html='',loads=0;
 const content={};
 Object.defineProperty(content,'innerHTML',{get:()=>html,set:value=>{html=value;nodes.clear();
  for(const [,id] of value.matchAll(/\bid="([^"]+)"/g))nodes.set('#'+id,{checked:false,disabled:false,textContent:'',isConnected:true});
  nodes.set('#content',content);
 }});
 nodes.set('#content',content);
 const material={categories:{numbers:'数字与单位',english:'英语与中英混读'},segments:[
  {builtin_id:'a'.repeat(64),category:'numbers',title:'年份与金额',spoken_text:'二零二六年，我们准备两千零二十六元预算。',original_text:'2026年；2026元',direction:'自然朗读；提示不读出。',readings:[{written:'2026年',spoken:'二零二六年'}]},
  {builtin_id:'b'.repeat(64),category:'english',title:'产品名称',spoken_text:'这次演示会使用 OpenAI 提供的接口。',original_text:'OpenAI',direction:'确认英文读法。',readings:[]},
 ]};
 const S={view:'corpus',data:{datasets},dataset,scriptDraft};
 const api=async(path,method,body)=>{calls.push({path,method,body});
  if(path==='/corpus')return material;
  if(path==='/script-plans/builtin')return {id:'created-plan',request:{dataset_id:dataset||'created-dataset'},segments:[material.segments[0]]};
  throw Error('Unexpected request '+path);
 };
 const view=createCorpusViews({$:s=>nodes.get(s),E:s=>String(s??''),S,api,guard:f=>f,
  toast:message=>messages.push(message),load:async()=>{loads++}});
 return {view,nodes,calls,messages,S,html:()=>html,loads:()=>loads};
}

test('built-in library is browsable without API, dataset, or profession',async()=>{
 const f=fixture();
 await f.view.corpus();
 assert.match(f.html(),/内置中文录音稿/);
 assert.match(f.html(),/二零二六年，我们准备/);
 assert.match(f.html(),/无需连接API/);
 assert.doesNotMatch(f.html(),/这次演示会使用 OpenAI/);
 assert.ok(f.nodes.get('#use-builtin-corpus'));
 assert.match(f.html(),new RegExp('data-inline-recorder="builtin:new:'+'a'.repeat(64)+'"'));
 assert.deepEqual(f.calls.map(c=>c.path),['/corpus']);
});

test('one click creates automatic offline tasks with sensible defaults',async()=>{
 const f=fixture();
 await f.view.corpus();
 await f.nodes.get('#use-builtin-corpus').onclick();
 const sent=f.calls.find(c=>c.path==='/script-plans/builtin');
 assert.equal(sent.method,'POST');
 assert.ok(sent.body.profession.trim()&&sent.body.purpose.trim());
 assert.equal(sent.body.include_english,false);
 assert.ok(!('count' in sent.body)&&!('categories' in sent.body)&&!('profile_id' in sent.body));
 assert.equal(f.S.view,'scripts');
 assert.equal(f.S.plan,'created-plan');
 assert.equal(f.S.dataset,'created-dataset');
 assert.equal(f.loads(),1);
});

test('English is optional and preserves the active dataset when creating tasks',async()=>{
 const f=fixture({datasets:[{id:'active-dataset'}],dataset:'active-dataset'});
 await f.view.corpus();
 f.nodes.get('#corpus-english').checked=true;
 await f.nodes.get('#corpus-english').onchange({target:f.nodes.get('#corpus-english')});
 assert.match(f.html(),/这次演示会使用 OpenAI/);
 await f.nodes.get('#use-builtin-corpus').onclick();
 const sent=f.calls.find(c=>c.path==='/script-plans/builtin');
 assert.equal(sent.body.include_english,true);
 assert.equal(sent.body.dataset_id,'active-dataset');
});
