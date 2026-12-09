import test from 'node:test';
import assert from 'node:assert/strict';
import {createInlineRecordings} from '../studio/static/inline-recording.js';
import {RecorderController} from '../studio/static/recorder.js';

test('preview play locks record buttons, pause unlocks, and polling does not reset its source',async t=>{
 const listeners=new Map(),nodes=new Map(),messages=[];let sourceWrites=0;
 const audio={paused:true,ended:false,pause(){this.paused=true}};
 Object.defineProperty(audio,'src',{set(){sourceWrites++}});
 for(const name of ['check','start','stop','again','adopt','level','state','message','download','drafts','time'])nodes.set(`[data-rec-${name}]`,{dataset:{},replaceChildren(){},setAttribute(){}});
 nodes.set('[data-rec-preview]',audio);
 const host={isConnected:true,querySelector:s=>nodes.get(s)};
 const original=Object.getOwnPropertyDescriptor(globalThis,'document');
 Object.defineProperty(globalThis,'document',{configurable:true,value:{querySelectorAll:()=>[audio],addEventListener:(name,fn)=>listeners.set(name,fn)}});
 t.after(()=>{if(original)Object.defineProperty(globalThis,'document',original);else delete globalThis.document});
 const manager=createInlineRecordings({api:async()=>[],toast:m=>messages.push(m),store:{list:async()=>[]},makeRecorder:()=>{throw Error('microphone must stay closed')}});
 const target={key:'one',resolveTask:async()=>({}),initialTake:{source_id:'source-one',status:'accepted',meta:{title:'demo'}}};
 manager.mount(host,target);assert.equal(sourceWrites,1);
 audio.paused=false;listeners.get('play')({type:'play',target:audio});
 assert.equal(nodes.get('[data-rec-start]').disabled,true);assert.equal(nodes.get('[data-rec-again]').disabled,true);
 manager.updateVerification('one',{source_id:'source-one',status:'accepted',message:'已通过'});assert.equal(sourceWrites,1);
 await nodes.get('[data-rec-again]').onclick();assert.ok(messages.some(m=>/播放|暂停/.test(m)));
 audio.paused=true;listeners.get('pause')({type:'pause',target:audio});assert.equal(nodes.get('[data-rec-again]').disabled,false);
 await manager.leave();
});

test('controller does not request microphone while a page audio element is playing',async()=>{
 let opened=0;
 const c=new RecorderController({store:{},MediaRecorder:class{},isPlaybackActive:()=>true,getUserMedia:async()=>{opened++}});
 await assert.rejects(c.start({}),/播放|暂停/);assert.equal(opened,0);
});


test('playback appearing during microphone permission releases the acquired tracks',async()=>{
 let playing=false,stopped=0;
 const controller=new RecorderController({MediaRecorder:class{},store:{},isPlaybackActive:()=>playing,getUserMedia:async()=>{
  playing=true;return {getTracks:()=>[{stop(){stopped++}}]};
 }});
 await assert.rejects(controller.start({}),/播放|暂停/);assert.equal(stopped,1);assert.equal(controller.active,false);
});
