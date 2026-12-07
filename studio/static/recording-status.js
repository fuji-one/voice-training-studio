// Presentation of existing evidence states; no uploads, checks or audio processing here.
const status=(tone,label)=>({tone,label,attention:tone==='yellow'||tone==='red'});
const states={
 accepted:status('green','已通过 · 已入集'),
 needs_confirmation:status('yellow','需确认 · 请回听'),
 needs_recording:status('red','需重录或修复'),
 needs_audio_api:status('yellow','待连接音频API'),
 failed:status('yellow','校验失败 · 可重试'),interrupted:status('yellow','校验中断 · 可继续'),
 needs_conversion:status('yellow','原件已保存 · 待转换'),
 checked:status('yellow','核对一致 · 待采用'),
 unrecorded:status('gray','未录音'),uploaded:status('gray','已保存 · 待校验'),
 queued:status('gray','等待校验'),running:status('gray','正在校验'),
 skipped:status('gray','已跳过'),cancelled:status('gray','项目已取消'),superseded:status('gray','已由新录音替换'),
 stale:status('yellow','校对已失效 · 需重新核对'),
};

export function reviewStatus(state){return states[state]||status('gray','状态待更新')}

export function currentVerification(task){
 if(!task.check)return null;
 const value={...task.check,status:task.recording_state};
 if(task.check.status!==task.recording_state)value.message=task.recording_state==='needs_recording'?
  '录音或正文已变化，原校对结果已失效，请重新核对关联或录制。':reviewStatus(task.recording_state).label;
 return value;
}

export function inlineStatus(take){
 if(take.status==='saved')return reviewStatus(take.verification?.status||'uploaded');
 if(take.status==='conversion_failed')return reviewStatus('needs_conversion');
 if(take.status==='error'||take.error)return status('yellow','草稿保留 · 待处理');
 return status('gray',({idle:'未录制',preparing:'准备录音',recording:'录音中',preview:'已暂存 · 待试听采用',uploading:'正在保存'})[take.status]||'状态待更新');
}

export function statusBadgeHtml(E,state,{taskId,inline=false}={}){
 const item=typeof state==='string'?reviewStatus(state):state;
 return `<span class="badge recording-status status-${item.tone}" data-review-tone="${item.tone}"${taskId?` data-workflow-badge="${E(taskId)}"`:''}${inline?' data-rec-state':''}>${E(item.label)}</span>`;
}

export function paintStatus(node,item){
 if(!node)return;
 const name='badge recording-status status-'+item.tone;
 if(node.className!==name)node.className=name;
 if(node.textContent!==item.label)node.textContent=item.label;
 node.setAttribute?.('data-review-tone',item.tone);
}

export function currentReview(clip,reviews){
 const rows=reviews.filter(r=>r.clip_id===clip.id);
 return rows.find(r=>r.id===clip.accepted_review_id&&r.current_recording_state==='accepted')||
  rows.findLast(r=>r.current_recording_state&&r.current_recording_state!=='stale')||rows.at(-1);
}

export function candidateStatus(clip,review){
 return reviewStatus(clip.status==='excluded'?'skipped':review?.current_recording_state||'uploaded');
}

export function recordingSummary(segments){
 const result={required:0,submitted:0,green:0,yellow:0,red:0,gray:0,skipped:0,percent:0};
 for(const task of segments){
  if(task.recording_state==='skipped'||task.review_status==='skipped'){result.skipped++;continue}
  result.required++;result[reviewStatus(task.recording_state).tone]++;
  if(task.clip_id||task.check?.source_id)result.submitted++;
 }
 if(result.required)result.percent=Math.floor(result.green*100/result.required);
 return result;
}
