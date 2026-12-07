import test from 'node:test';
import assert from 'node:assert/strict';
import {createDeviceViews} from '../studio/static/devices-ui.js';

function fixture(t){
 const nodes=new Map(),calls=[],S={view:'devices'};
 const content={};Object.defineProperty(content,'innerHTML',{set:html=>{content.html=html;
  for(const [,id] of html.matchAll(/\bid="([^"]+)"/g))nodes.set('#'+id,{isConnected:true,hidden:false,value:'',elements:{ssh_command:{value:'ssh -p 12345 root@example.invalid'},password:{value:'synthetic-password'}},reportValidity:()=>true});
 }});nodes.set('#content',content);
 t.mock.method(globalThis,'setInterval',()=>1);t.mock.method(globalThis,'clearInterval',()=>{});
 const local={connected:false,target:'local',ssh_command:''},remote={connected:true,target:'autodl',endpoint:'example.invalid:12345',fingerprint:'SHA256:synthetic'};
 const report=target=>({target,model_name:'VoxCPM2',status:'needs_setup',message:'需要准备环境',checks:[],next_steps:[],observed_at:new Date().toISOString()});
 const api=async(path,method,body)=>{calls.push({path,method,body:body?structuredClone(body):null});
  if(path==='/models')return [{id:'voxcpm2',name:'VoxCPM2'}];
  if(path==='/devices')return local;
  if(path==='/devices/assess')return report('local');
  if(path==='/devices/connect')return {connection:remote,assessment:report('autodl')};
  throw Error(path);
 };
 const views=createDeviceViews({$:s=>nodes.get(s),E:s=>String(s??''),S,api,load:async()=>{},toast:()=>{},guard:f=>f});
 return {nodes,calls,S,views,content};
}

test('device entry assesses local by default without asking for SSH credentials',async t=>{
 const f=fixture(t);await f.views.devices();
 assert.ok(f.calls.some(c=>c.path==='/devices/assess'&&c.method==='POST'));
 assert.match(f.nodes.get('#device-report').innerHTML,/当前评估：本机/);
 assert.match(f.content.html,/SSH指令/);assert.match(f.content.html,/密码/);
});

test('SSH password connection shows remote assessment and clears the password field',async t=>{
 const f=fixture(t);await f.views.devices();const form=f.nodes.get('#device-connect');
 await form.onsubmit({preventDefault(){}});
 const request=f.calls.find(c=>c.path==='/devices/connect');
 assert.equal(request.body.password,'synthetic-password');
 assert.equal(form.elements.password.value,'');
 assert.match(f.nodes.get('#device-report').innerHTML,/当前评估：AutoDL/);
 assert.match(f.nodes.get('#device-connection-state').textContent,/已连接/);
});
