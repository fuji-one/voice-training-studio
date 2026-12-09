export function audioStatusHtml(E,connection){
 const label=connection?.state==='ready'?'录音核对已就绪':connection?.state==='pending_recording'?'录音核对待验证':'录音核对未连接';
 return `<span class="badge ${connection?.state==='ready'?'good':'warning'}">${label}${connection?.name?' · '+E(connection.name):''}</span>`;
}
export function serviceConnection(profile,audios=[]){
 const ready=audios.filter(p=>p.has_key&&p.test_status==='passed').at(-1);
 const pending=audios.find(p=>p.has_key&&p.source_text_profile_id===profile?.id);
 return ready?{state:'ready',name:ready.name}:pending?{state:'pending_recording',name:pending.name}:null;
}
export function serviceStatusHtml(E,profile,audios=[]){
 const textReady=profile?.has_key&&profile?.test_status==='passed',connection=serviceConnection(profile,audios);
 const message=connection?.state==='ready'?'采用录音后将发送到上方服务进行核对。':connection?.state==='pending_recording'?'采用第一段录音后，系统会发送至上方服务验证；重新连接后会继续已采用但未完成的核对，有歧义请确认实际读法。':profile?.audio_support?.automatic?'连接并测试服务后，软件自动准备录音核对，无需重复填写。':profile?.audio_support?.message||'先连接模型服务，已适配服务会自动准备录音核对。';
 return `<div class="row"><span id="connected-text-status" class="badge ${textReady?'good':'warning'}">${textReady?'文本生成已连接':'文本生成未连接'}</span><span id="connected-audio-status">${audioStatusHtml(E,connection)}</span></div><p id="connected-service-message" class="small">${E(message)}</p>`;
}
export async function resumeAdoptedChecks(api,project){
 if(!project||project.status==='cancelled')return 0;
 let resumed=0;
 for(const job of project.checks||[]){
  if(['needs_audio_api','failed','interrupted'].includes(job.status)){
   await api('/auto-checks/'+job.id+'/resume','POST');resumed++;
  }
 }
 return resumed;
}
