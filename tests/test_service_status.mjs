import test from 'node:test';
import assert from 'node:assert/strict';
import {serviceStatusHtml,serviceConnection,resumeAdoptedChecks} from '../studio/static/service-status.js';
const E=s=>String(s??'').replace(/</g,'&lt;');
const profile={id:'text',has_key:true,test_status:'passed',audio_support:{automatic:true}};
test('prepared credentials are pending and only real verification renders ready',()=>{
 const audio={source_text_profile_id:'text',has_key:true,test_status:'not_tested',name:'Synthetic'};
 assert.match(serviceStatusHtml(E,profile,[audio]),/录音核对待验证/);
 assert.doesNotMatch(serviceStatusHtml(E,profile,[audio]),/录音核对已就绪/);
 audio.test_status='passed';assert.match(serviceStatusHtml(E,profile,[audio]),/录音核对已就绪/);
 audio.has_key=false;assert.equal(serviceConnection(profile,[audio]),null);
});
test('an unrelated pending service is not attributed to the selected model and names are escaped',()=>{
 const audio={source_text_profile_id:'other',has_key:true,test_status:'not_tested',name:'<unsafe>'};
 assert.equal(serviceConnection(profile,[audio]),null);
 audio.test_status='passed';const html=serviceStatusHtml(E,profile,[audio]);assert.ok(!html.includes('<unsafe>'));assert.match(html,/&lt;unsafe>/);
});
test('unknown adapters are described as unadapted rather than unsupported models',()=>{
 const p={...profile,audio_support:{automatic:false,message:'暂未自动适配，可连接独立音频服务。'}};
 assert.match(serviceStatusHtml(E,p,[]),/暂未自动适配/);assert.doesNotMatch(serviceStatusHtml(E,p,[]),/模型不支持/);
});


test('reconnecting from settings retries only adopted failed checks in the current active project',async()=>{
 const calls=[],api=async(...args)=>calls.push(args);
 const checks=['accepted','needs_confirmation','superseded','failed','interrupted','needs_audio_api'].map(status=>({id:status,status}));
 assert.equal(await resumeAdoptedChecks(api,{id:'current',status:'active',checks}),3);
 assert.deepEqual(calls.map(c=>c[0]),['/auto-checks/failed/resume','/auto-checks/interrupted/resume','/auto-checks/needs_audio_api/resume']);
 assert.equal(await resumeAdoptedChecks(api,{status:'cancelled',checks}),0);assert.equal(calls.length,3);
});
