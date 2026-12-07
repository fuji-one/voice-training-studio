export const RETAKE_GUIDANCE='读错时不用停止录音。停约1—2秒，从这一整句的开头重新读，不要只补错字。连续读错几次，就最后再完整、正确地读一遍；不用重录整篇。录完后，在内容核对时选取完整正确的句子，确认错读和重读部分的取舍。';

export function recordingGuideHtml(escape){
 return `<div class="hint" role="note"><strong>读错怎么办？（提示不读出）</strong><br>${escape(RETAKE_GUIDANCE)}</div>`;
}

export function readingHintsHtml(escape,segment){
 const readings=segment.readings||[];if(!readings.length)return '';
 const pronunciation=segment.category==='pronunciation';
 return `<details${pronunciation?' open':''}><summary>读法提示（不读出）</summary>${readings.map(r=>`<p class="small">${escape(r.written)} → ${escape(r.spoken)}</p>`).join('')}${pronunciation?'<p class="small">请先看读法，录完回听。文字匹配不能代替声调核验，同音词按上下文确认字形。</p>':''}</details>`;
}
