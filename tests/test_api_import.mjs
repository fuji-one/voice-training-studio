import test from 'node:test';
import assert from 'node:assert/strict';
import {parseApiExample,bindApiImport,apiImportHtml} from '../studio/static/api-import.js';
const key='synthetic-key';
test('Windows curl.exe with escaped JSON and continued lines fills all fields',()=>{
 const code=String.raw`curl.exe --request POST "https://example.invalid/v1/chat/completions" ^
 --header "Authorization: Bearer synthetic-key" ^
 --data-raw "{\"model\":\"demo-chat\",\"messages\":[]}"`;
 const parsed=parseApiExample(code);
 assert.equal(parsed.base_url,'https://example.invalid/v1');assert.equal(parsed.model,'demo-chat');assert.equal(parsed.api_key,key);
});
test('curl full endpoint and bearer map to a base URL without executing commands',()=>{
 const r=parseApiExample(`curl https://example.invalid/v1/chat/completions -H "Authorization: Bearer ${key}" -d '{"model":"demo-chat"}'`);
 assert.equal(r.base_url,'https://example.invalid/v1');assert.equal(r.model,'demo-chat');assert.equal(r.api_key,key);
});
test('curl long equals options and POSIX continuation parse JSON body and headers',()=>{
 const r=parseApiExample(String.raw`curl --url=https://example.invalid/v1/chat/completions \
 --header="Authorization: Bearer synthetic-key" \
 --json="{\"model\":\"demo-chat\"}"`);
 assert.equal(r.model,'demo-chat');assert.equal(r.api_key,key);assert.equal(r.base_url,'https://example.invalid/v1');
});
test('incomplete curl quotes fail safely without echoing a credential',()=>{
 assert.throws(()=>parseApiExample(`curl https://example.invalid/v1/chat/completions -H "Authorization: Bearer ${key}`),error=>/引号/.test(error.message)&&!error.message.includes(key));
});
test('mentioning curl inside a Python prompt does not invoke a shell parser',()=>{
 const r=parseApiExample(`base_url="https://example.invalid/v1"; model="demo"; message="please describe curl"`);
 assert.equal(r.model,'demo');
});
test('Python JavaScript and JSON literal configurations are supported',()=>{
 for(const code of [`OpenAI(base_url="https://example.invalid/v1", api_key="${key}")\nclient.chat.completions.create(model="demo")`, `new OpenAI({baseURL: 'https://example.invalid/v1', apiKey: '${key}'})\nclient.chat.completions.create({model:'demo'})`, JSON.stringify({base_url:'https://example.invalid/v1',api_key:key,model:'demo'})]){
  const r=parseApiExample(code);assert.equal(r.base_url,'https://example.invalid/v1');assert.equal(r.model,'demo');assert.equal(r.api_key,key);
 }
});
test('placeholder keys and environment expressions are never copied as credentials',()=>{
 for(const value of ['YOUR_API_KEY','$API_KEY','${API_KEY}','<API_KEY>','os.getenv("API_KEY")']){
  const r=parseApiExample(`base_url="https://example.invalid/v1"; model="demo"; api_key=${value.startsWith('os.')?value:JSON.stringify(value)}`);
  assert.equal(r.api_key,'');assert.ok(r.missing.includes('密钥'));
 }
});
test('audio protocol is inferred only from endpoint or input_audio evidence',()=>{
 assert.equal(parseApiExample(`curl https://example.invalid/v1/audio/transcriptions -F model=demo`).protocol,'transcriptions');
 assert.equal(parseApiExample(`{"base_url":"https://example.invalid/v1","model":"demo","type":"input_audio"}`).protocol,'chat_audio');
 assert.equal(parseApiExample(`model="demo"; base_url="https://example.invalid/v1"`).protocol,null);
});
test('unsafe unsupported conflicting and oversized configurations are rejected without echoing input',()=>{
 for(const url of ['http://example.invalid/v1','https://user:synthetic@example.invalid/v1','https://example.invalid/v1?key=synthetic','https://example.invalid/v1/responses'])assert.throws(()=>parseApiExample(`base_url="${url}";model="demo"`));
 assert.throws(()=>parseApiExample('base_url="https://one.invalid/v1";base_url="https://two.invalid/v1"'));
 assert.throws(()=>parseApiExample('x'.repeat(33000)));
 assert.throws(()=>parseApiExample('console.log("synthetic-key")'),e=>!e.message.includes(key));
});
test('applying an import clears pasted code and old fields without saving testing or exposing keys',()=>{
 const nodes=new Map();for(const id of ['code','apply','result'])nodes.set('#api-import-text-'+id,{value:'',textContent:''});
 const fields=Object.fromEntries(['name','base_url','model','api_key','protocol'].map(n=>[n,{value:'old'}]));
 bindApiImport(s=>nodes.get(s),'text',{elements:fields});
 nodes.get('#api-import-text-code').value=`base_url="https://example.invalid/v1"; model="demo"; api_key="${key}"`;
 nodes.get('#api-import-text-apply').onclick();
 assert.equal(nodes.get('#api-import-text-code').value,'');assert.equal(fields.api_key.value,key);assert.equal(fields.model.value,'demo');
 assert.ok(!nodes.get('#api-import-text-result').textContent.includes(key));
 nodes.get('#api-import-text-code').value='base_url="https://another.invalid/v1";model="other";api_key="$API_KEY"';nodes.get('#api-import-text-apply').onclick();
 assert.equal(fields.api_key.value,'');assert.match(nodes.get('#api-import-text-result').textContent,/密钥/);
 assert.match(apiImportHtml('text'),/粘贴/);
});

test('importing audio resets passed status and blocks testing the old saved service',()=>{
 const button={disabled:false},nodes=new Map();
 for(const id of ['code','apply','result'])nodes.set('#api-import-audio-'+id,{value:'',textContent:''});
 nodes.set('#audio-profile-status',{textContent:'passed'});nodes.set('#audio-test',{querySelector:()=>button});
 const fields=Object.fromEntries(['name','base_url','model','api_key','protocol'].map(n=>[n,{value:''}]));
 bindApiImport(s=>nodes.get(s),'audio',{elements:fields});
 nodes.get('#api-import-audio-code').value='curl https://example.invalid/v1/audio/transcriptions -F model=demo';
 nodes.get('#api-import-audio-apply').onclick();
 assert.equal(button.disabled,true);assert.match(nodes.get('#audio-profile-status').textContent,/尚未保存或测试/);
});

test('a failed import retains editable input and existing configuration with a visible error',()=>{
 const nodes=new Map();for(const id of ['code','apply','result','clear'])nodes.set('#api-import-text-'+id,{value:'',textContent:'',focus(){}});
 const fields=Object.fromEntries(['name','base_url','model','api_key'].map(n=>[n,{value:'existing'}]));
 bindApiImport(s=>nodes.get(s),'text',{elements:fields});
 const code=nodes.get('#api-import-text-code'),result=nodes.get('#api-import-text-result');code.value='unsupported synthetic example';
 nodes.get('#api-import-text-apply').onclick();
 assert.equal(code.value,'unsupported synthetic example');assert.equal(fields.base_url.value,'existing');assert.match(result.className,/error/);assert.match(result.textContent,/没有识别/);
 nodes.get('#api-import-text-clear').onclick();assert.equal(code.value,'');
});
