"""Provider settings, real connection tests, and recording-plan workflows."""
import hashlib
import json
import re
import threading
import time
from types import SimpleNamespace
from typing import Literal

from fastapi import HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from . import providers
from .corpus import CATEGORIES, PROMPT_VERSION, builtin, builtin_identifier, build_messages, validate_segments
from .planner import build_blueprint,public_blueprint,offline_rows
from .model_profiles import ModelId
from .workflow_lifecycle import require_active_dataset
from .service_support import audio_support


class Input(BaseModel):
    model_config=ConfigDict(extra='forbid')


class Profile(Input):
    name: str=Field(min_length=1,max_length=100)
    base_url: str=Field(min_length=1,max_length=1000)
    model: str=Field(min_length=1,max_length=150)
    api_key: str=Field(default='',max_length=4000,repr=False)
    json_mode: bool=False
    timeout: int=Field(default=120,ge=5,le=120)


class PlanRequest(Input):
    model_id: ModelId='voxcpm2'
    profession: str=Field(min_length=1,max_length=300)
    purpose: str=Field(min_length=1,max_length=2000)
    weak_points: str=Field(default='',max_length=2000)
    terms: str=Field(default='',max_length=2000)
    include_english: bool=False
    dataset_id: str | None=None
    profile_id: str | None=None


class SegmentEdit(Input):
    spoken_text: str=Field(min_length=12,max_length=180)
    direction: str=Field(max_length=500)
    review_status: Literal['pending','confirmed','skipped']='pending'


class BuiltinSelection(Input):
    builtin_id: str=Field(pattern=r'^[a-f0-9]{64}$')
    dataset_id: str | None=None
    include_english: bool=False


def register_scripts(app,store):
    # Deliberately not in SQLite, browser storage, logs, or profile responses.
    keys={}
    tested={}
    tested_at={}
    lock=threading.RLock()

    def clear_sessions():
        with lock:
            if hasattr(app.state,'audio_service'):
                for ident in list(keys):app.state.audio_service.invalidate_link(ident)
            keys.clear();tested.clear();tested_at.clear()
    app.state.clear_provider_sessions=clear_sessions

    def public_profile(row):
        available=[ident for ident in tested_at if tested.get(ident)=='passed' and ident in keys]
        default_id=max(available,key=tested_at.get) if available else None
        return dict(**row,has_key=row['id'] in keys,
                    test_status=tested.get(row['id'],'not_tested'),is_default=row['id']==default_id,audio_support=audio_support(row))

    def persist_profile(value,ident=None):
        try:
            base=providers.normalize_url(value.base_url)
        except ValueError as exc:
            raise HTTPException(422,str(exc))
        row=store.get('api_profiles',ident) if ident else None
        fields=value.model_dump(exclude={'api_key'})
        fields.update(base_url=base,protocol='chat_completions_text')
        with lock:
            if row:
                changed=row['base_url']!=base or row['model']!=fields['model'] or bool(value.api_key.strip() and keys.get(row['id'])!=value.api_key.strip())
                if changed and hasattr(app.state,'audio_service'):
                    app.state.audio_service.invalidate_link(row['id'])
                if row['base_url']!=base:
                    keys.pop(row['id'],None)
                row.update(fields);store.put('api_profiles',row)
            else:
                row=store.new('api_profiles',**fields)
            tested.pop(row['id'],None)
            tested_at.pop(row['id'],None)
            if value.api_key.strip():
                keys[row['id']]=value.api_key.strip()
        return public_profile(row)

    @app.get('/api/api-profiles')
    def profiles():
        return [public_profile(row) for row in store.all('api_profiles')]

    @app.post('/api/api-profiles')
    def add_profile(value: Profile):
        return persist_profile(value)

    @app.put('/api/api-profiles/{ident}')
    def update_profile(ident: str,value: Profile):
        return persist_profile(value,ident)

    @app.post('/api/api-profiles/{ident}/test')
    def test_profile(ident: str):
        row=store.get('api_profiles',ident)
        with lock:
            key=keys.get(ident)
            tested.pop(ident,None)
        if not key:
            raise HTTPException(409,'请先填写并保存本次API密钥。服务重启后需要重新填写。')
        try:
            prompt='这是一次文本接口连接测试。只输出JSON对象：{"status":"连接成功"}。' if row['json_mode'] else '这是一次文本接口连接测试。请只回复：连接成功。'
            result=providers.chat(row,key,[dict(role='user',content=prompt)],test=True,json_output=row['json_mode'])
            if row['json_mode']:
                try:
                    if not isinstance(json.loads(result['content']),dict):
                        raise ValueError()
                except ValueError:
                    raise providers.ProviderError('接口可返回文本，但没有返回有效JSON对象。请关闭JSON模式，或更换模型后重试。')
        except providers.ProviderError as exc:
            with lock:
                if keys.get(ident)==key:
                    tested[ident]='failed'
            raise HTTPException(502,str(exc))
        # Reject a successful response if another request edited the settings meanwhile.
        with lock:
            if keys.get(ident)!=key or store.get('api_profiles',ident)!=row:
                raise HTTPException(409,'测试期间配置发生变化，请重新测试。')
            tested[ident]='passed'
            tested_at[ident]=time.monotonic()
            preparation=app.state.audio_service.prepare_from_text(row,key)
        return dict(status='passed',message='已完成一次真实的文本模型请求。',
                    response_preview=result['content'][:160],latency_ms=result['latency_ms'],usage=result['usage'],audio_preparation=preparation)

    @app.post('/api/api-profiles/{ident}/disconnect')
    def disconnect_profile(ident: str):
        store.get('api_profiles',ident)
        with lock:
            keys.pop(ident,None);tested.pop(ident,None);tested_at.pop(ident,None)
            app.state.audio_service.invalidate_link(ident)
        return dict(has_key=False,test_status='not_tested')

    @app.get('/api/corpus')
    def corpus():
        return dict(version=PROMPT_VERSION,categories=CATEGORIES,
                    segments=[dict(**s,builtin_id=builtin_identifier(s)) for s in builtin(list(CATEGORIES))],
                    note='内置原创练习语料，不代表已识别或修复模型弱点；英语可跳过。')

    @app.post('/api/script-plans/builtin/segment')
    def use_builtin_segment(value: BuiltinSelection):
        material=next((s for s in builtin(list(CATEGORIES)) if builtin_identifier(s)==value.builtin_id),None)
        if not material:
            raise HTTPException(404,'这段内置稿不存在，请刷新语料库。')
        if material['category']=='english' and not value.include_english:
            raise HTTPException(422,'请先确认可以准确朗读少量英语，再录制英语稿。')
        with store.lock:
            datasets=store.all('datasets')
            dataset=store.get('datasets',value.dataset_id) if value.dataset_id else (datasets[-1] if datasets else None)
            if dataset:require_active_dataset(store,dataset['id'])
            if not dataset:
                dataset=store.new('datasets',name='中文内置稿 · 我的声音')
            for plan in store.all('script_plans'):
                if plan['source']!='builtin' or plan['request'].get('dataset_id')!=dataset['id']:
                    continue
                segment=next((s for s in plan['segments'] if s.get('builtin_id')==value.builtin_id or
                              (s['category']==material['category'] and s['spoken_text']==material['spoken_text'])),None)
                if segment:
                    return dict(plan_id=plan['id'],dataset_id=dataset['id'],segment=segment,builtin_id=value.builtin_id)
            request=PlanRequest(profession='中文口播创作者',purpose='录制中文通用口播，练习数字、符号、常用语、专业名词和语气。',
                                dataset_id=dataset['id'],include_english=value.include_english)
            bp=build_blueprint(request,store,offline=True)
            bp.update(batch_count=1,category_allocation={material['category']:1})
            prepared=SimpleNamespace(**request.model_dump(),categories=[material['category']],count=1,
                                     category_allocation=bp['category_allocation'],batch_index=bp['batch_index'])
            plan=save_plan(request,prepared,bp,[material],source='builtin',title=material['title'])
            return dict(plan_id=plan['id'],dataset_id=dataset['id'],segment=plan['segments'][0],builtin_id=value.builtin_id)

    @app.get('/api/script-plans')
    def plans():
        return store.all('script_plans')

    @app.post('/api/script-plans/preview')
    def preview(request: PlanRequest):
        return public_blueprint(build_blueprint(request,store))

    def prepare(request,*,offline=False):
        if request.dataset_id:require_active_dataset(store,request.dataset_id)
        blueprint=build_blueprint(request,store,offline=offline)
        if not blueprint['dataset_id']:
            dataset=store.new('datasets',name=(request.profession.strip()+' · 我的声音')[:100])
            request=request.model_copy(update={'dataset_id':dataset['id']})
            blueprint=build_blueprint(request,store,offline=offline)
        if blueprint['status']!='can_generate':
            raise HTTPException(409,blueprint['message'])
        values=request.model_dump()
        values.update(dataset_id=blueprint['dataset_id'],model_id=blueprint['model_profile']['id'],categories=list(blueprint['category_allocation']),
            count=blueprint['batch_count'],category_allocation=blueprint['category_allocation'],batch_index=blueprint['batch_index'],model_rules=blueprint['model_rules'])
        return SimpleNamespace(**values),blueprint

    def save_plan(request,prepared,blueprint,rows,*,source,title,profile=None,result=None):
        try:
            segments=validate_segments(rows,prepared.categories,request.include_english,prepared.count)
            if {k:sum(s['category']==k for s in segments) for k in prepared.categories}!=prepared.category_allocation:
                raise ValueError('稿件类别数量不符合自动训练规划。')
            prior_texts={re.sub(r'\W','',s['spoken_text']).lower() for p in store.all('script_plans')
                         if p['request'].get('dataset_id')==blueprint['dataset_id'] for s in p['segments']}
            if any(re.sub(r'\W','',s['spoken_text']).lower() in prior_texts for s in segments):
                raise ValueError('稿件与已安排的录音任务重复，请重新生成。')
            lower,upper=blueprint.get('model_profile',{}).get('accepted_characters',[45,125])
            if source=='api' and any(not lower<=len(re.sub(r'\W','',s['spoken_text']))<=upper for s in segments):
                raise ValueError('段落长度不符合录音规划，请保留完整语境并按要求控制篇幅。')
        except ValueError as exc:
            # Do not save malformed/partial output, and never quietly substitute built-ins.
            raise HTTPException(422,'录音稿未通过检查：'+str(exc))
        course_fields={}
        if source=='builtin':
            identifiers={s['spoken_text']:builtin_identifier(s) for s in builtin(list(CATEGORIES))}
            for segment in segments:
                segment['builtin_id']=identifiers.get(segment['spoken_text'])
        if hasattr(prepared,'course_id'):
            course_fields=dict(course_id=prepared.course_id,course_batch=prepared.course_batch)
            for index,segment in enumerate(segments,prepared.course_offset):
                segment['recording_role']='val' if index%10==9 else 'train'
        return store.new('script_plans',name=str(title)[:100],source=source,**course_fields,
            request={**request.model_dump(exclude={'profile_id'}),**dict(model_id=blueprint['model_profile']['id'],dataset_id=prepared.dataset_id,categories=prepared.categories,count=prepared.count)},
            planning=public_blueprint(blueprint),prompt_version=PROMPT_VERSION,
            provider_snapshot={k:profile[k] for k in ['name','base_url','model','json_mode']} if profile else None,
            latency_ms=result['latency_ms'] if result else None,
            usage=result['usage'] if result else None,
            segments=segments,coverage={k:sum(s['category']==k for s in segments) for k in prepared.categories},
            estimated_seconds=round(sum(s['estimated_seconds'] for s in segments),1),
            status='needs_user_review')

    @app.post('/api/script-plans/builtin')
    def builtin_plan(request: PlanRequest):
        prepared,blueprint=prepare(request,offline=True)
        return save_plan(request,prepared,blueprint,offline_rows(blueprint),source='builtin',title='自动安排的中文练习（通用稿）')

    @app.post('/api/script-plans/generate')
    def generate_plan(request: PlanRequest):
        row,key=choose_provider(request.profile_id)
        prepared,blueprint=prepare(request)
        return generate_prepared(request,prepared,blueprint,row,key)

    def choose_provider(ident=None):
        with lock:
            if not ident:
                available=[i for i in tested_at if tested.get(i)=='passed' and i in keys]
                ident=max(available,key=tested_at.get) if available else None
            key=keys.get(ident)
            ready=tested.get(ident)=='passed'
        if not key or not ready:
            raise HTTPException(409,'请先到API设置保存并测试连接，之后会自动使用最近测试通过的配置。')
        return store.get('api_profiles',ident),key

    def generate_prepared(request,prepared,blueprint,row,key):
        try:
            result=providers.chat(row,key,build_messages(prepared),json_output=row['json_mode'])
            data=providers.parse_plan(result['content'])
        except providers.ProviderError as exc:
            raise HTTPException(502,str(exc))
        return save_plan(request,prepared,blueprint,data['segments'],source='api',title=data.get('title','职业化录音任务包'),profile=row,result=result)

    app.state.script_service=SimpleNamespace(choose_provider=choose_provider,prepare=prepare,
        generate_prepared=generate_prepared)

    @app.patch('/api/script-plans/{ident}/segments/{segment_id}')
    def edit_segment(ident: str,segment_id: str,value: SegmentEdit):
        row=store.get('script_plans',ident)
        segment=next((s for s in row['segments'] if s['id']==segment_id),None)
        if segment is None:
            raise HTTPException(404,'录音任务不存在。')
        if not row['request']['include_english'] and re.search(r'[A-Za-z]',value.spoken_text):
            raise HTTPException(422,'本任务包选择了跳过英语，请使用中文读法。')
        if re.search(r'[0-9%℃=<>±+*/\\]',value.spoken_text):
            raise HTTPException(422,'朗读正文请填写明确读法，数字和符号原写法保留在原始写法栏。')
        if any(s['id']!=segment_id and re.sub(r'\W','',s['spoken_text'])==re.sub(r'\W','',value.spoken_text) for s in row['segments']):
            raise HTTPException(422,'修改后的正文与另一段重复。')
        segment.update(value.model_dump())
        segment['text_sha256']=hashlib.sha256(value.spoken_text.encode()).hexdigest()
        segment['estimated_seconds']=round(len(re.sub(r'\W','',value.spoken_text))/4.5,1)
        row['estimated_seconds']=round(sum(s['estimated_seconds'] for s in row['segments']),1)
        return store.put('script_plans',row)

    @app.get('/api/script-plans/{ident}/export')
    def export_plan(ident: str,format: Literal['json','txt']='json'):
        row=store.get('script_plans',ident)
        if format=='json':
            body=json.dumps(row,ensure_ascii=False,indent=2)
            media='application/json'
        else:
            lines=[row['name'],'录音任务包：先确认读法，再录音；录后按实际读法校对。',
                   '时长按字数粗略估算，不是录音实测。','']
            for index,s in enumerate(row['segments'],1):
                lines.extend([f"{index:02d} {s['title']} / {CATEGORIES[s['category']]} / {s['review_status']}",
                    '【不读出】'+s['direction'],'【朗读正文】',s['spoken_text'],
                    '【读法待本人确认】'+('；'.join(r['written']+' → '+r['spoken'] for r in s['readings']) or '无单列读法'), ''])
            body='\n'.join(lines);media='text/plain'
        return Response(body.encode('utf-8'),media_type=media,
                        headers={'Content-Disposition':f'attachment; filename="recording-plan-{ident}.{format}"'})
