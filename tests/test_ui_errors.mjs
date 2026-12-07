import test from 'node:test';
import assert from 'node:assert/strict';
import {userErrorMessage} from '../studio/static/ui-errors.js';

test('JavaScript failures are not presented as API connection failures or raw exceptions',()=>{
 for(const error of [new TypeError("Cannot read properties of undefined (reading 'request')"),
  "Cannot read properties of null (reading 'value')",'recordingTask is not defined',
  'nodes.map is not a function','Internal Server Error']){
  const message=userErrorMessage(error);
  assert.match(message,/遇到问题|服务异常/);
  assert.doesNotMatch(message,/Cannot read|undefined|null|not defined|not a function|API未连接/);
 }
});

test('actionable service messages are retained and network failures have a connection hint',()=>{
 assert.equal(userErrorMessage('请先填写并保存本次API密钥。'),'请先填写并保存本次API密钥。');
 assert.equal(userErrorMessage('音频接口认证失败。'),'音频接口认证失败。');
 assert.match(userErrorMessage(new TypeError('Failed to fetch')),/本地服务|网络/);
});
