"""OpenAI-compatible Chat Completions transport. No provider keys are persisted."""
import json
import re
import time
from urllib.parse import urlsplit, urlunsplit

import httpx


class ProviderError(Exception):
    def __init__(self,message):
        super().__init__(message)


def normalize_url(value):
    parsed=urlsplit(value.strip())
    parsed.port  # Reject invalid ports before persisting a profile.
    if parsed.scheme not in {'https','http'} or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('填写不含密钥、查询参数或登录信息的HTTP(S)接口基础地址。')
    if parsed.scheme=='http' and parsed.hostname not in {'localhost','127.0.0.1','::1'}:
        raise ValueError('非本机接口请使用HTTPS；本机接口支持HTTP。')
    path=parsed.path.rstrip('/')
    if path.endswith('/chat/completions'):
        path=path[:-len('/chat/completions')]
    return urlunsplit((parsed.scheme,parsed.netloc,path,'',''))


def chat(profile,key,messages,*,json_output=False,test=False):
    payload=dict(model=profile['model'],messages=messages,stream=False,max_tokens=256 if test else 8000)
    if json_output:
        payload['response_format']={'type':'json_object'}
    started=time.monotonic()
    try:
        # Never follow redirects carrying credentials; no environment HTTP proxies.
        with httpx.Client(timeout=profile['timeout'],follow_redirects=False,trust_env=False) as client:
            with client.stream('POST',profile['base_url']+'/chat/completions',
                    headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'},json=payload) as response:
                status=response.status_code
                if status!=200:
                    message={401:'认证失败，请检查API密钥。',403:'接口拒绝访问，请检查权限。',404:'接口或模型不存在，请检查地址和模型名称。',
                        429:'请求过于频繁或额度不足，请稍后检查。',400:'接口不接受当前请求，请检查模型名、JSON模式及参数兼容性。'}.get(status,
                        '接口返回错误，请检查服务状态。' if status>=500 else '接口地址发生跳转或响应不兼容，请填写最终的兼容接口地址。')
                    raise ProviderError(message)
                body=bytearray()
                for block in response.iter_bytes():
                    body.extend(block)
                    if len(body)>2*1024*1024:
                        raise ProviderError('接口响应超过大小限制。')
        data=json.loads(body)
        content=data['choices'][0]['message']['content']
        if not isinstance(content,str) or not content.strip():
            raise ProviderError('模型未返回有效文本；请确认模型支持文本输出，或调整模型后重试。')
        if key and key in content:
            raise ProviderError('上游响应异常，未保存响应内容。')
        usage_data=data.get('usage') or {}
        if not isinstance(usage_data,dict):usage_data={}
        usage={k:v for k,v in usage_data.items() if k in {'prompt_tokens','completion_tokens','total_tokens'} and isinstance(v,int)}
        return dict(content=content,latency_ms=round((time.monotonic()-started)*1000),usage=usage)
    except ProviderError:
        raise
    except httpx.TimeoutException:
        raise ProviderError('请求超时，请检查网络，或提高请求超时时间。')
    except httpx.HTTPError:
        raise ProviderError('无法连接接口，请检查地址、证书和网络。')
    except (ValueError,KeyError,IndexError,TypeError):
        raise ProviderError('返回格式不符合Chat Completions文本接口要求。')


def parse_plan(content):
    text=content.strip()
    fence=re.fullmatch(r'```(?:json)?\s*(.*?)\s*```',text,re.S|re.I)
    if fence:text=fence[1]
    try:
        result=json.loads(text)
        if not isinstance(result,dict) or not isinstance(result.get('segments'),list):
            raise ValueError()
        return result
    except (ValueError,TypeError):
        raise ProviderError('模型没有返回约定的JSON录音稿。可启用JSON模式后重试，或更换支持结构化输出的模型。')
