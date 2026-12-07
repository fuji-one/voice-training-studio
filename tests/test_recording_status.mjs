import test from 'node:test';
import assert from 'node:assert/strict';
import {reviewStatus,inlineStatus,statusBadgeHtml,recordingSummary,currentReview,candidateStatus} from '../studio/static/recording-status.js';

test('status lights separate acceptance, ambiguity, unusable recordings and service failures',()=>{
 assert.equal(reviewStatus('accepted').tone,'green');
 assert.equal(reviewStatus('needs_confirmation').tone,'yellow');
 assert.equal(reviewStatus('needs_recording').tone,'red');
 for(const state of ['failed','needs_audio_api','interrupted'])assert.equal(reviewStatus(state).tone,'yellow');
 for(const state of ['unrecorded','queued','running','skipped','unknown'])assert.equal(reviewStatus(state).tone,'gray');
 assert.match(reviewStatus('needs_recording').label,/重录|修复/);
});

test('uploaded and local drafts are not green and a fresh take ignores previous acceptance',()=>{
 assert.equal(inlineStatus({status:'saved'}).tone,'gray');
 assert.equal(inlineStatus({status:'saved',verification:{status:'accepted'}}).tone,'green');
 assert.equal(inlineStatus({status:'preview',verification:{status:'accepted'}}).tone,'gray');
 assert.equal(inlineStatus({status:'error'}).tone,'yellow');
 assert.equal(inlineStatus({status:'conversion_failed'}).tone,'yellow');
});

test('adoption progress counts green tasks and excludes yellow red and pending tasks',()=>{
 const rows=[{recording_state:'accepted',clip_id:'one'},
  {recording_state:'needs_confirmation',check:{source_id:'two'}},
  {recording_state:'needs_recording',check:{source_id:'three'}},
  {recording_state:'unrecorded'}, {recording_state:'skipped',check:{source_id:'old'}}];
 const result=recordingSummary(rows);
 assert.equal(result.required,4);assert.equal(result.submitted,3);assert.equal(result.percent,25);
 assert.equal(result.green,1);assert.equal(result.yellow,1);assert.equal(result.red,1);assert.equal(result.gray,1);assert.equal(result.skipped,1);
 assert.equal(recordingSummary([]).percent,0);
});

test('progress never reaches 100 with any unresolved task and drops when an accepted take becomes invalid',()=>{
 const rows=Array.from({length:199},()=>({recording_state:'accepted',clip_id:'saved'}));
 rows.push({recording_state:'needs_recording',check:{source_id:'bad'}});
 assert.equal(recordingSummary(rows).percent,99);
 rows.at(-1).recording_state='accepted';assert.equal(recordingSummary(rows).percent,100);
 rows[0].recording_state='needs_confirmation';assert.equal(recordingSummary(rows).percent,99);
 assert.equal(recordingSummary([{recording_state:'running',check:{source_id:'uploaded'}}]).percent,0);
});

test('status badges keep text labels and escape task identifiers',()=>{
 const E=s=>String(s??'').replaceAll('"','&quot;').replaceAll('<','&lt;');
 const html=statusBadgeHtml(E,'needs_confirmation',{taskId:'x"<tag>'});
 assert.match(html,/status-yellow/);assert.match(html,/需确认/);
 assert.match(html,/x&quot;&lt;tag>/);assert.doesNotMatch(html,/<tag>/);
});

test('review selection keeps valid cached evidence and never paints an unverified approved flag green',()=>{
 const clip={id:'clip',status:'review'},valid={id:'valid',clip_id:'clip',current_recording_state:'checked'},stale={id:'stale',clip_id:'clip',current_recording_state:'stale'};
 assert.equal(currentReview(clip,[valid,stale]),valid);
 assert.equal(candidateStatus({...clip,status:'approved'},undefined).tone,'gray');
 assert.equal(candidateStatus(clip,stale).tone,'yellow');
 const accepted={...valid,id:'accepted',current_recording_state:'accepted'};
 assert.equal(currentReview({...clip,status:'approved',accepted_review_id:'accepted'},[accepted,stale]),accepted);
 assert.equal(candidateStatus({...clip,status:'approved'},accepted).tone,'green');
});
