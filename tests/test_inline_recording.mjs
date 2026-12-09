import test from 'node:test';
import assert from 'node:assert/strict';
import {InlineRecordingSession,recorderPanelHtml} from '../studio/static/inline-recording.js';

function fixture(){
 const drafts=new Map(),blobs=new Map(),requests=[],controllers=[];
 const store={async list(){return [...drafts.values()]},async blob(id){return blobs.get(id)}};
 let index=0,heldResolve;
 const makeRecorder=()=>{
  const recorder={active:false,currentId:'draft-'+(++index),async start(meta){this.meta={...meta};this.active=true;
   drafts.set(this.currentId,{id:this.currentId,meta:{...meta},created_at:index,finished:false});
   blobs.set(this.currentId,new Blob(['audio-for-'+meta.segment_id],{type:'audio/webm'}));},
   async stop(){this.active=false;drafts.get(this.currentId).finished=true;return blobs.get(this.currentId)}};
  controllers.push(recorder);return recorder;
 };
 const tasks=new Map(['one','two'].map(id=>[id,{dataset_id:'dataset',plan_id:'plan',segment_id:id,
  title:'稿件'+id,spoken_text:'这是'+id+'的完整稿件。',text_sha256:'hash-'+id}]));
 const api=async(path,method,body)=>{requests.push({path,method,body});
  if(path==='/script-plans')return [{id:'plan',request:{dataset_id:'dataset'},segments:[...tasks.values()].map(t=>({
   id:t.segment_id,spoken_text:t.spoken_text,text_sha256:t.text_sha256,review_status:'confirmed'}))}];
  if(path==='/datasets/dataset/sources'&&method==='POST')return {id:'source-'+requests.length,status:'ready',
   plan_id:body.get('plan_id'),segment_id:body.get('segment_id'),seconds:4};
  if(path==='/datasets/dataset/sources')return [];
  throw Error('unexpected request '+path);
 };
 const session=new InlineRecordingSession({store,api,makeRecorder});
 const target=id=>({key:id,resolveTask:async()=>({...tasks.get(id)})});
 return {session,target,tasks,drafts,blobs,controllers,requests,store};
}

test('record and adopt keep the task captured when recording started',async()=>{
 const f=fixture(),one=f.target('one');
 await f.session.start(one);await f.session.stop();
 await f.session.adopt(one);
 const upload=f.requests.find(r=>r.method==='POST');
 assert.equal(upload.body.get('plan_id'),'plan');assert.equal(upload.body.get('segment_id'),'one');
 assert.equal(upload.body.get('expected_text_sha256'),'hash-one');
 assert.equal(await upload.body.get('audio').text(),'audio-for-one');
 assert.equal(f.session.state(one).status,'saved');
});

test('starting next task stops the previous microphone and preserves its draft',async()=>{
 const f=fixture(),one=f.target('one'),two=f.target('two');
 await f.session.start(one);await f.session.start(two);
 assert.equal(f.controllers[0].active,false);assert.equal(f.controllers[1].active,true);
 assert.equal(f.session.state(one).status,'preview');
 await f.session.stop();await f.session.adopt(one);
 const upload=f.requests.find(r=>r.method==='POST');
 assert.equal(upload.body.get('segment_id'),'one');
 assert.equal(await upload.body.get('audio').text(),'audio-for-one');
});

test('edited text blocks adopting an old take',async()=>{
 const f=fixture(),one=f.target('one');
 await f.session.start(one);await f.session.stop();
 f.tasks.get('one').text_sha256='changed';
 await assert.rejects(f.session.adopt(one),/正文.*(改变|修改)|重新录/);
 assert.ok(!f.requests.some(r=>r.method==='POST'));
});

test('navigation stops recording; same task restores draft with original binding',async()=>{
 const f=fixture(),one=f.target('one');
 await f.session.start(one);await f.session.leave();
 assert.equal(f.controllers[0].active,false);
 const restored=new InlineRecordingSession({store:f.store,api:async()=>{},makeRecorder:()=>{throw Error('should not open microphone')}});
 assert.equal((await restored.draftsFor(one)).length,1);
 await restored.restore(one,'draft-1');
 assert.equal(restored.state(one).meta.segment_id,'one');
 assert.equal(await restored.state(one).blob.text(),'audio-for-one');
});

test('recorder controls are embedded in a task-specific panel',()=>{
 const html=recorderPanelHtml(s=>s,{key:'plan:one',title:'任务一'});
 assert.match(html,/data-inline-recorder="plan:one"/);
 assert.match(html,/开始录音/);assert.match(html,/结束并试听/);assert.match(html,/确认采用/);
 assert.doesNotMatch(html,/<select[^>]*name="task"|前往录音箱/);
});

test('a pending microphone grant is immediately released after leaving the view',async()=>{
 const f=fixture();let allow,entered;
 const permission=new Promise(r=>allow=r),waiting=new Promise(r=>entered=r);
 const original=f.session.makeRecorder;
 f.session.makeRecorder=options=>{const rec=original(options),start=rec.start.bind(rec);
  rec.start=async meta=>{entered();await permission;await start(meta)};return rec};
 const starting=f.session.start(f.target('one'));
 await waiting;await f.session.leave();allow();await starting;
 assert.equal(f.controllers[0].active,false);
 assert.equal(f.drafts.get('draft-1').meta.segment_id,'one');
});

test('failed upload keeps the draft and retries the same task',async()=>{
 const f=fixture(),one=f.target('one'),api=f.session.api;let attempts=0;
 f.session.api=async(path,method,body)=>{if(method==='POST'&&++attempts===1)throw Error('模拟超时');return api(path,method,body)};
 await f.session.start(one);await f.session.stop();
 await assert.rejects(f.session.adopt(one),/超时/);
 assert.equal(f.session.state(one).status,'preview');
 assert.equal(await f.session.state(one).blob.text(),'audio-for-one');
 await f.session.adopt(one);
 assert.equal(f.session.state(one).source.segment_id,'one');assert.equal(attempts,2);
});

test('cannot replace or restore a take while its upload is in progress',async()=>{
 const f=fixture(),one=f.target('one'),api=f.session.api;let release,entered;
 const uploading=new Promise(r=>entered=r),gate=new Promise(r=>release=r);
 f.session.api=async(path,method,body)=>{if(method==='POST'){entered();await gate}return api(path,method,body)};
 await f.session.start(one);await f.session.stop();
 const adopting=f.session.adopt(one);await uploading;
 try{
  await assert.rejects(f.session.start(f.target('two')),/保存/);
  await assert.rejects(f.session.restore(one,'draft-1'),/保存/);
 }finally{release();await adopting}
});

test('a response lost after upload recovers only the same audio and task',async()=>{
 const f=fixture(),one=f.target('one'),api=f.session.api;
 f.session.hashBlob=async()=> 'exact-audio-hash';
 f.session.api=async(path,method,body)=>{
  if(method==='POST')throw Error('响应丢失');
  if(path==='/datasets/dataset/sources')return [
   {id:'wrong-task',sha256:'exact-audio-hash',plan_id:'plan',segment_id:'two',recorded_text_sha256:'hash-one',status:'ready'},
   {id:'recovered',sha256:'exact-audio-hash',plan_id:'plan',segment_id:'one',recorded_text_sha256:'hash-one',status:'ready'}];
  return api(path,method,body);
 };
 await f.session.start(one);await f.session.stop();await f.session.adopt(one);
 assert.equal(f.session.state(one).source.id,'recovered');
});

test('text changed during upload does not mark the take adopted',async()=>{
 const f=fixture(),one=f.target('one'),api=f.session.api;
 f.session.api=async(path,method,body)=>{const result=await api(path,method,body);
  if(method==='POST')f.tasks.get('one').text_sha256='changed-during-upload';return result};
 await f.session.start(one);await f.session.stop();
 await assert.rejects(f.session.adopt(one),/正文.*(改变|修改)|重新录/);
 assert.equal(f.session.state(one).status,'preview');
 assert.ok(f.session.state(one).blob);
});


test('playing audio blocks re-record before touching the task or microphone',async()=>{
 const f=fixture(),target=f.target('one');let playing=false;
 f.session.isPlaybackActive=()=>playing;
 await f.session.start(target);await f.session.stop();const previous=f.session.state(target).blob;
 playing=true;await assert.rejects(f.session.start(target),/播放|暂停/);
 assert.equal(f.controllers.length,1);assert.equal(f.session.state(target).blob,previous);
 playing=false;await f.session.start(target);assert.equal(f.controllers.length,2);await f.session.stop();
});

test('playback starting during task preparation blocks the microphone',async()=>{
 const f=fixture(),target=f.target('one');let playing=false;
 f.session.isPlaybackActive=()=>playing;
 target.resolveTask=async()=>{playing=true;return {...f.tasks.get('one')}};
 await assert.rejects(f.session.start(target),/播放|暂停/);assert.equal(f.controllers.length,0);
});
