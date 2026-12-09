import test from 'node:test';
import assert from 'node:assert/strict';
import {createScriptViews} from '../studio/static/script-ui.js';
import {createPreparationViews} from '../studio/static/preparation-ui.js';
for(const kind of ['text','audio'])test(`${kind} settings expose local import without making any write or test call`,async t=>{
 const nodes=new Map(),calls=[],S={view:kind==='text'?'settings':'audioSettings'};
 const element=()=>({value:'',elements:Object.fromEntries(['name','model','base_url','api_key','protocol'].map(n=>[n,{value:''}])),prepend(){}});
 let markup='';const content=element();Object.defineProperty(content,'innerHTML',{set:html=>{markup=html;
  for(const [,id] of html.matchAll(/\bid="([^"]+)"/g))nodes.set('#'+id,element());
 }});nodes.set('#content',content);
 const oldDoc=Object.getOwnPropertyDescriptor(globalThis,'document'),oldWindow=Object.getOwnPropertyDescriptor(globalThis,'window');
 Object.defineProperty(globalThis,'document',{configurable:true,value:{createElement:element}});
 Object.defineProperty(globalThis,'window',{configurable:true,value:{addEventListener(){}}});
 t.after(()=>{for(const [name,old] of [['document',oldDoc],['window',oldWindow]]){if(old)Object.defineProperty(globalThis,name,old);else delete globalThis[name]}});
 const profile={id:'text-one',name:'Synthetic',has_key:true,test_status:'passed',is_default:true,audio_support:{automatic:true},model:'demo',base_url:'https://example.invalid/v1'};
 const api=async(path,...args)=>{calls.push([path,...args]);return kind==='text'?(path==='/api-profiles'?[profile]:[{id:'audio-one',name:'豆包核对',source_text_profile_id:profile.id,has_key:true,test_status:'not_tested'}]):[]};
 const deps={$:s=>nodes.get(s),E:s=>String(s??''),S,api,load(){},toast(){},guard:f=>f,form(){},buttons(){},options:()=>''};
 const views=kind==='text'?createScriptViews(deps):createPreparationViews(deps);
 await views[kind==='text'?'settings':'audioSettings']();
 if(kind==='text'){assert.match(markup,/文本生成已连接/);assert.match(markup,/录音核对待验证/);assert.match(markup,/高级：独立音频服务/);assert.equal(S.apiProfile,'text-one')}
 nodes.get(`#api-import-${kind}-code`).value='base_url="https://example.invalid/v1"; model="demo"; api_key="synthetic-key"';
 nodes.get(`#api-import-${kind}-apply`).onclick();
 const form=nodes.get(kind==='text'?'#api-profile':'#audio-profile');
 assert.equal(form.elements.model.value,'demo');assert.equal(form.elements.api_key.value,'synthetic-key');
 assert.equal(calls.length,kind==='text'?2:1);assert.equal(calls[0][0],kind==='text'?'/api-profiles':'/audio-profiles');
});
