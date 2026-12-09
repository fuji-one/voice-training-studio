import {mediaPlaying,playbackMessage} from './playback-guard.js?v=review-feedback-060a3';
// No microphone is acquired on import. Dependencies can be replaced in node tests.
export function chooseMime(Recorder){return ['audio/webm;codecs=opus','audio/ogg;codecs=opus','audio/mp4'].find(t=>Recorder.isTypeSupported?.(t))||''}

export async function uploadFiles(files,send,onResult){
 for(const file of files){
  if(!/\.(wav|m4a|mp3|webm|ogg|mp4|flac)$/i.test(file.name)){onResult({file,status:'skipped',message:'跳过非音频文件'});continue}
  try{const result=await send(file);onResult({file,status:'received',result})}
  catch(error){onResult({file,status:'failed',message:error.message})}
 }
}

function transaction(db,stores,mode,work){return new Promise((resolve,reject)=>{const tx=db.transaction(stores,mode);let result;tx.oncomplete=()=>resolve(result);tx.onerror=()=>reject(tx.error);tx.onabort=()=>reject(tx.error||Error('录音暂存被中断'));try{result=work(tx)}catch(e){tx.abort();reject(e)}})}
function requestResult(request){return new Promise((resolve,reject)=>{request.onsuccess=()=>resolve(request.result);request.onerror=()=>reject(request.error)})}

export class DraftStore{
 async db(){if(!this.connection)this.connection=await new Promise((resolve,reject)=>{const r=indexedDB.open('voice-studio-recordings',1);r.onupgradeneeded=()=>{r.result.createObjectStore('sessions',{keyPath:'id'});r.result.createObjectStore('chunks',{keyPath:['id','index']}).createIndex('draft','id')};r.onsuccess=()=>resolve(r.result);r.onerror=()=>reject(r.error)});return this.connection}
 async create(row){const db=await this.db();await transaction(db,['sessions'],'readwrite',tx=>tx.objectStore('sessions').put(row))}
 async append(id,blob,index){const db=await this.db();await transaction(db,['chunks'],'readwrite',tx=>tx.objectStore('chunks').put({id,index,blob}))}
 async list(){const db=await this.db();return requestResult(db.transaction('sessions').objectStore('sessions').getAll())}
 async finish(id){const db=await this.db(),row=await requestResult(db.transaction('sessions').objectStore('sessions').get(id));if(row){row.finished=true;await this.create(row)}}
 async blob(id){const db=await this.db(),rows=await requestResult(db.transaction('chunks').objectStore('chunks').index('draft').getAll(id));return new Blob(rows.sort((a,b)=>a.index-b.index).map(r=>r.blob),{type:rows[0]?.blob.type||'audio/webm'})}
 async remove(id){const db=await this.db();await transaction(db,['sessions','chunks'],'readwrite',tx=>{tx.objectStore('sessions').delete(id);const cursor=tx.objectStore('chunks').index('draft').openCursor(IDBKeyRange.only(id));cursor.onsuccess=()=>{const c=cursor.result;if(c){c.delete();c.continue()}}})}
}

export class RecorderController{
 constructor({store=new DraftStore(),MediaRecorder=globalThis.MediaRecorder,getUserMedia=c=>navigator.mediaDevices.getUserMedia(c),id=()=>crypto.randomUUID(),onLevel=()=>{},onError=()=>{},AudioContext=globalThis.AudioContext,isPlaybackActive=mediaPlaying}={}){
  Object.assign(this,{store,Recorder:MediaRecorder,getUserMedia,id,onLevel,onError,AudioContext,isPlaybackActive});this.active=false;
 }
 async start(meta){
  if(this.isPlaybackActive())throw Error(playbackMessage);
  if(this.active)throw Error('已有录音正在进行');
  if(!this.Recorder)throw Error('当前浏览器不支持直接录音，请使用文件导入');
  let stream;
  try{
   this.playbackListener=event=>event.target?.pause?.();
   globalThis.document?.addEventListener?.('play',this.playbackListener,true);
   stream=await this.getUserMedia({audio:{echoCancellation:false,noiseSuppression:false,autoGainControl:false}});
   if(this.isPlaybackActive())throw Error(playbackMessage);
   this.stream=stream;this.currentId=this.id();this.index=0;this.pending=Promise.resolve();this.error=null;
   const mime=chooseMime(this.Recorder);this.recorder=new this.Recorder(stream,mime?{mimeType:mime}:undefined);
   await this.store.create({id:this.currentId,meta,mime:this.recorder.mimeType,created_at:Date.now(),finished:false});
   this.completed=new Promise((resolve,reject)=>{this.resolve=resolve;this.reject=reject});this.completed.catch(()=>{});
   this.recorder.ondataavailable=e=>{if(e.data.size){const index=this.index++;this.pending=this.pending.then(()=>this.store.append(this.currentId,e.data,index));this.pending.catch(error=>{this.error=error;if(this.active)this.stop().catch(()=>{})})}};
   this.recorder.onerror=e=>{this.error=e.error||Error('录音设备中断');if(this.active)this.stop().catch(()=>{})};
   this.recorder.onstop=async()=>{this.release();try{await this.pending;await this.store.finish(this.currentId);if(this.error)throw this.error;this.resolve(await this.store.blob(this.currentId))}catch(error){this.onError(error);this.reject(error)}};
   if(this.AudioContext){try{this.context=new this.AudioContext();this.analyser=this.context.createAnalyser();this.context.createMediaStreamSource(stream).connect(this.analyser);const values=new Uint8Array(this.analyser.fftSize);this.meter=setInterval(()=>{this.analyser.getByteTimeDomainData(values);this.onLevel(Math.min(1,Math.max(...values.map(v=>Math.abs(v-128)))/128))},100)}catch{/* recording still works without a meter */}}
   this.active=true;this.recorder.start(1000);
  }catch(error){stream?.getTracks().forEach(t=>t.stop());this.release();throw error}
 }
 release(){this.active=false;this.stream?.getTracks().forEach(t=>t.stop());this.stream=null;globalThis.document?.removeEventListener?.('play',this.playbackListener,true);this.playbackListener=null;clearInterval(this.meter);if(this.context){this.context.close().catch(()=>{});this.context=null}this.onLevel(0)}
 async stop(){if(this.active){this.active=false;this.stream?.getTracks().forEach(t=>t.stop());this.stream=null;if(this.recorder.state!=='inactive')this.recorder.stop();else this.release()}return this.completed?await this.completed:null}
}
