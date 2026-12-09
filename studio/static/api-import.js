// Literal extraction only: never execute pasted scripts or resolve environment variables.
const placeholder=value=>!value||/\$|[<>]|YOUR[_ -]|REPLACE[_ -]|API[_ -]?KEY|TOKEN[_ -]?HERE|^sk-?\.{2,}|^\*+$/i.test(value);
function literals(text,names){
 const re=new RegExp(String.raw`["']?\b(?:${names.join('|')})["']?\s*[:=]\s*(["'])((?:\\.|(?!\1)[\s\S])*?)\1`,'g');
 return [...text.matchAll(re)].map(m=>m[2].replace(/\\(["'\\])/g,'$1')).filter(v=>!placeholder(v));
}
function unique(values,label){const found=[...new Set(values)];if(found.length>1)throw Error(`示例包含多个${label}，请只粘贴一个请求示例。`);return found[0]||''}
function curlFields(source){
 const start=source.match(/(?:^|\n)\s*(?:[$>]\s*)?(?:&\s*)?curl(?:\.exe)?\b/);if(!start)return null;
 const text=source.slice(start.index).replace(/(?:\\|\^|`)\r?\n/g,'');
 const tokens=[];let token='',quote=null;
 for(let i=0;i<text.length;i++){
  const ch=text[i],next=text[i+1];
  if(quote){
   if(ch===quote){quote=null;continue}
   if(quote==='"'&&((ch==='\\'&&['"','\\'].includes(next))||ch==='`'&&next==='"')){token+=next;i++;continue}
   token+=ch;
  }else if(ch==='\\'&&next&&(/[\s"'\\]/.test(next))){token+=next;i++}
  else if(ch==='"'||ch==="'")quote=ch;
  else if(/\s/.test(ch)){if(token){tokens.push(token);token=''}}
  else token+=ch;
 }
 if(quote)throw Error('cURL示例的引号不完整，请复制完整请求。');
 if(token)tokens.push(token);
 const urls=tokens.filter(t=>/^https?:\/\//.test(t)),models=[],keys=[];
 for(let i=0;i<tokens.length;i++){
  const option=tokens[i];let argument=tokens[i+1]||'';
  const equal=option.match(/^(--[\w-]+)=(.*)$/s);const name=equal?equal[1]:option;
  if(equal)argument=equal[2];
  if(name==='--url'&&argument)urls.push(argument);
  if(['-H','--header'].includes(name)){
   const header=argument.match(/^Authorization:\s*Bearer\s+(.+)$/i);
   if(header&&!placeholder(header[1]))keys.push(header[1]);
  }
  if(['-d','--data','--data-raw','--data-binary','--json'].includes(name)){
   try{const body=JSON.parse(argument);if(typeof body.model==='string'&&!placeholder(body.model))models.push(body.model)}catch{}
  }
  if(['-F','--form','--form-string'].includes(name)){
   const field=argument.match(/^model=(.+)$/);if(field&&!placeholder(field[1]))models.push(field[1]);
  }
 }
 return {urls,models,keys};
}
function address(value){
 let url;try{url=new URL(value)}catch{throw Error('未识别到有效接口地址。')}
 if(!['https:','http:'].includes(url.protocol)||url.username||url.password||url.search||url.hash)throw Error('接口地址不能包含登录信息、查询参数或密钥。');
 if(url.protocol==='http:'&&!['localhost','127.0.0.1','[::1]'].includes(url.hostname))throw Error('非本机接口请使用HTTPS地址。');
 const path=url.pathname.replace(/\/+$/,'');
 if(/\/(responses|messages|embeddings|audio\/speech)$/.test(path))throw Error('该示例不是当前支持的Chat Completions或音频转写接口，请从服务商获取兼容示例。');
 url.pathname=path.replace(/\/(chat\/completions|audio\/transcriptions)$/,'');
 return url.href.replace(/\/$/,'');
}
export function parseApiExample(value){
 if(typeof value!=='string'||!value.trim()||value.length>32768)throw Error('请粘贴一份不超过32KB的接口请求示例。');
 const curlParsed=curlFields(value);
 const bases=literals(value,['base_url','baseURL','OPENAI_BASE_URL']);
 const endpoints=[...value.matchAll(/https?:\/\/[^\s"'`<>\\]+/g)].map(m=>m[0]).filter(v=>/\/(chat\/completions|audio\/transcriptions|responses|messages|embeddings|audio\/speech)(?:[?#]|$)/.test(v));
 // A bare URL is accepted for curl; arbitrary links in Python/JS comments are not.
 const curl=value.match(/\bcurl\b[\s\S]*?(https?:\/\/[^\s"'`<>\\]+)/);
 const raw=unique(curlParsed?.urls.length?curlParsed.urls:bases.length?bases:endpoints.length?endpoints:curl?[curl[1]]:[],'接口地址');
 const base=raw?address(raw):'';
 const modelValues=[...literals(value,['model']),...(curlParsed?.models||[])];
 const formModel=value.match(/\bmodel=([A-Za-z0-9][A-Za-z0-9_./:-]*)/);
 if(formModel&&!placeholder(formModel[1]))modelValues.push(formModel[1]);
 const model=unique(modelValues,'模型名称');
 const keys=[...literals(value,['api_key','apiKey','OPENAI_API_KEY']),...(curlParsed?.keys||[])];
 for(const match of value.matchAll(/\bAuthorization["']?\s*:\s*["']?Bearer\s+([^\s"'`\\]+)/gi))if(!placeholder(match[1]))keys.push(match[1]);
 const api_key=unique(keys,'密钥');
 if(!base&&!model)throw Error('没有识别到地址或模型名。请粘贴服务商的cURL、Python、JavaScript或JSON示例。');
 const protocol=/\/audio\/transcriptions(?:[\s"'`?#]|$)/.test(value)?'transcriptions':/\binput_audio\b/.test(value)?'chat_audio':null;
 return {base_url:base,model,api_key,protocol,missing:[!base&&'地址',!model&&'模型名称',!api_key&&'密钥'].filter(Boolean)};
}
export function apiImportHtml(kind){return `<div class="api-import"><h3>粘贴接口示例，自动填写</h3><p class="small">复制服务商提供的cURL、Python、JavaScript或JSON请求示例。环境变量和占位密钥需要手动补充。</p><label>接口请求示例<textarea id="api-import-${kind}-code" rows="5" maxlength="32768" spellcheck="false" autocomplete="off" aria-describedby="api-import-${kind}-result" placeholder="把服务商的请求代码粘贴到这里"></textarea></label><button id="api-import-${kind}-apply" type="button">解析并填入下方配置</button> <button id="api-import-${kind}-clear" type="button">清空示例</button><p id="api-import-${kind}-result" role="status" class="small"></p><p class="small">仅在浏览器本地解析，不执行代码、不自动发送请求；成功填入后清空示例；失败时保留，方便修改，也可手动清空。确认地址后再保存和测试。</p></div>`}
export function bindApiImport($,kind,form){
 const code=$(`#api-import-${kind}-code`),button=$(`#api-import-${kind}-apply`),result=$(`#api-import-${kind}-result`);
 if(!code||!button||!form)return;
 const clear=$(`#api-import-${kind}-clear`);
 if(clear)clear.onclick=()=>{code.value='';result.textContent='已清空示例。';result.className='small'};
 button.onclick=()=>{
  try{
   const parsed=parseApiExample(code.value),fields=form.elements;
   if(kind==='text'&&parsed.protocol)throw Error('这是音频请求示例，请在音频API设置中导入。');
   for(const name of ['base_url','model','api_key'])fields[name].value=parsed[name];
   if(fields.name&&!fields.name.value)fields.name.value=kind==='audio'?'我的音频核对服务':'我的录音稿服务';
   if(kind==='audio')fields.protocol.value=parsed.protocol||'transcriptions';
   const status=$(kind==='audio'?'#audio-profile-status':'#api-profile-status');
   if(status){status.textContent='新配置尚未保存或测试';status.className='badge warning'}
   if(kind==='text'){
    const textStatus=$('#connected-text-status');if(textStatus){textStatus.textContent='新配置待连接';textStatus.className='badge warning'}
    const message=$('#connected-service-message');if(message)message.textContent='请点击连接并测试服务，软件会为已适配服务自动准备录音核对。';
   }
   const audioTest=kind==='audio'?$('#audio-test')?.querySelector?.('button'):null;
   if(audioTest)audioTest.disabled=true;
   result.textContent=parsed.missing.length?`已填写识别到的内容，请补充：${parsed.missing.join('、')}。`:'地址、模型和密钥已填写，密钥已隐藏。请核对地址后保存并测试。';
   if(kind==='audio'&&!parsed.protocol)result.textContent+=' 未识别到音频协议，请按服务商文档确认；文本请求不能证明支持录音。';
   if(kind==='audio')result.textContent+=' 请先保存音频配置，再进行录音测试。';
   result.className=parsed.missing.length?'hint warning':'hint good';
   code.value='';
  }catch(error){result.textContent=error.message+' 原示例已保留，可修改后重试。';result.className='hint error';result.setAttribute?.('role','alert');result.scrollIntoView?.({block:'nearest'});code.focus?.()}
 };
}
