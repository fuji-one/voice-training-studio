import test from 'node:test';
import assert from 'node:assert/strict';
import {RecorderController, chooseMime, uploadFiles} from '../studio/static/recorder.js';

test('recorder persists chunks and stops every microphone track before finishing', async()=>{
 const sessions=new Map(), chunks=new Map();let stopped=0;
 const store={async create(s){sessions.set(s.id,s)},async append(id,blob){chunks.set(id,[...(chunks.get(id)||[]),blob])},
  async finish(id){sessions.get(id).finished=true},async blob(id){return new Blob(chunks.get(id))}};
 class Recorder {static isTypeSupported(t){return t==='audio/webm;codecs=opus'}
  constructor(stream,opts){this.mimeType=opts.mimeType;this.state='inactive'}
  start(){this.state='recording';this.ondataavailable({data:new Blob(['first'])})}
  stop(){this.state='inactive';this.ondataavailable({data:new Blob(['last'])});queueMicrotask(()=>this.onstop())}}
 const recorder=new RecorderController({store,MediaRecorder:Recorder,getUserMedia:async()=>({getTracks:()=>[{stop(){stopped++}}]}),id:()=> 'recording-one'});
 await recorder.start({dataset_id:'dataset-one',segment_id:'task-one'});
 assert.equal(recorder.active,true);
 const blob=await recorder.stop();
 assert.equal(stopped,1);assert.equal(recorder.active,false);
 assert.equal(await blob.text(),'firstlast');assert.equal(sessions.get('recording-one').finished,true);
 assert.equal(sessions.get('recording-one').meta.segment_id,'task-one');
});

test('microphone permission failure never leaves a recording active',async()=>{
 const recorder=new RecorderController({store:{},getUserMedia:async()=>{throw Error('permission denied')},MediaRecorder:class{},id:()=> 'failure'});
 await assert.rejects(recorder.start({}),/permission denied/);assert.equal(recorder.active,false);
});

test('unsupported MIME can use browser default and folder imports continue after one failure',async()=>{
 assert.equal(chooseMime({isTypeSupported:()=>false}),'');
 const results=[];
 await uploadFiles([{name:'a.wav'},{name:'bad.wav'},{name:'notes.txt'},{name:'b.m4a'}],async file=>{
  if(file.name==='bad.wav')throw Error('invalid audio');return {status:'ready'};
 },r=>results.push(r));
 assert.deepEqual(results.map(r=>r.status),['received','failed','skipped','received']);
});

test('storage exhaustion stops microphone and exposes a recoverable recording error',async()=>{
 let stopped=0;
 class Recorder{static isTypeSupported(){return true}constructor(){this.mimeType='audio/webm';this.state='inactive'}
  start(){this.state='recording';this.ondataavailable({data:new Blob(['data'])})}stop(){this.state='inactive';queueMicrotask(()=>this.onstop())}}
 const controller=new RecorderController({MediaRecorder:Recorder,id:()=> 'quota-error',
  getUserMedia:async()=>({getTracks:()=>[{stop(){stopped++}}]}),
  store:{async create(){},async append(){throw Error('storage quota exceeded')},async finish(){},async blob(){return new Blob()}}});
 await controller.start({});
 await assert.rejects(controller.completed,/quota/);assert.equal(controller.active,false);assert.equal(stopped,1);
});
