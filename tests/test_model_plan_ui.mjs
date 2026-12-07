import test from 'node:test';
import assert from 'node:assert/strict';
import {modelPlanHtml} from '../studio/static/model-plan-ui.js';

test('model plan separates recording requirements, environment references and actual readiness',()=>{
 const plan={model_name:'GPT-SoVITS v2Pro',recording:{target_seconds:1200,segment_seconds:15,recommended_characters:[45,75],training_sample_rate:32000},
  data:{label:'说话人列表',stages:['CN-HuBERT','语义提取']},environment:{python:'3.10',torch:'2.5.1',cuda:'12.4',dependencies:['G2PW']},
  environments:{local:{recommendation:'检查本机GPU',root_hint:'local/gpt'},autodl:{recommendation:'连接后检查',root_hint:'remote/gpt'}},
  capabilities:{auto_install:false,auto_train:false},checks:['小步试训'],sources:['https://example.invalid/source']};
 const html=modelPlanHtml(plan,s=>String(s??''));
 assert.match(html,/45[—–至-]75/);assert.match(html,/32000/);assert.match(html,/CN-HuBERT/);
 assert.match(html,/2\.5\.1/);assert.match(html,/AutoDL/);assert.match(html,/尚未接入/);
 assert.match(html,/配置方案已生成/);assert.doesNotMatch(html,/环境已就绪|已安装完成/);
 assert.equal(modelPlanHtml(null,s=>String(s??'')),'');
});
