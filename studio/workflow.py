"""Beginner workflow: durable projects, automatic checking and source-group partitioning."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import threading
import time
from paramiko import SSHException
from typing import Literal

from fastapi import Header,HTTPException
from pydantic import Field

from .audio_review import Resolution
from .intake import Candidate,Input
from .script_api import PlanRequest
from .model_profiles import ModelId,model_profile
from .model_plans import build_model_plan
from .workflow_lifecycle import require_active


class ProjectInput(Input):
    model_id: ModelId='voxcpm2'
    industry: str=Field(min_length=1,max_length=300)
    purpose: str=Field(min_length=1,max_length=2000)
    include_english: bool=False


class RecordingInput(Input):
    source_id: str


class SetupInput(ProjectInput):
    setup_revision: int=Field(default=0,ge=0)


class Decision(Input):
    decision: Literal['keep_expected','use_transcript','manual','rerecord','skip']
    text: str=Field(default='',max_length=4000)


def register_workflow(app,store):
    executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='audio-check')
    active=set();lock=threading.RLock();stopping=threading.Event()
    for job in store.all('auto_checks'):
        if job['status'] in ['queued','running']:
            job.update(status='interrupted',message='上次校对被中断，录音已保存，可继续校对。');store.put('auto_checks',job)

    def plans_for(project):
        return [p for p in store.all('script_plans') if p['request'].get('dataset_id')==project['dataset_id']]

    def setup_editable(row):
        if row.get('status')=='cancelled' or row.get('snapshot_id'):return False
        if row.get('course_id') and store.get('courses',row['course_id'])['status']=='completed':return False
        if any(r.get('dataset_id')==row['dataset_id'] for kind in ['sources','clips','snapshots'] for r in store.all(kind)):return False
        return not any(r.get('workflow_id')==row['id'] for kind in ['auto_checks','campaigns'] for r in store.all(kind))

    def partition(dataset):
        with store.lock:
            approved=[c for c in store.all('clips') if c['dataset_id']==dataset and c['status']=='approved']
            groups={c['source_group'] for c in approved}
            if len(groups)<2:return False
            roles={(p['id'],s['id']):s.get('recording_role','train') for p in store.all('script_plans') for s in p['segments']}
            val={c['source_group'] for c in approved if roles.get((c.get('plan_id'),c.get('segment_id')))=='val'}
            if not val:val={sorted(groups)[0]}
            # Prefer a genuinely separate validation source while leaving training data.
            if val==groups:val={sorted(groups)[0]}
            for clip in approved:
                clip['split']='val' if clip['source_group'] in val else 'train';store.put('clips',clip)
            return True

    def detail(ident):
        row=store.get('workflows',ident);row.setdefault('model_id','voxcpm2');row.setdefault('model_profile',model_profile(row['model_id']));row.setdefault('setup_revision',0);plans=plans_for(row)
        clips=[c for c in store.all('clips') if c['dataset_id']==row['dataset_id']]
        accepted={(c.get('plan_id'),c.get('segment_id')):c for c in clips if c['status']=='approved'}
        jobs=[j for j in store.all('auto_checks') if j['workflow_id']==ident]
        for job in jobs:
            if job.get('review_id'):job['review']=store.get('audio_reviews',job['review_id'])
        latest={}
        for job in jobs:latest[(job['plan_id'],job['segment_id'])]=job
        segments=[]
        for plan in plans:
            for segment in plan['segments']:
                key=(plan['id'],segment['id']);job=latest.get(key);clip=accepted.get(key)
                state='accepted' if clip else 'unrecorded'
                if job:state=job['status']
                if state=='accepted':
                    try:
                        if not clip or app.state.recording_evidence(clip)[1]!=clip.get('accepted_fingerprint'):state='needs_recording'
                    except HTTPException:state='needs_recording'
                if segment['review_status']=='skipped':state='skipped'
                segments.append(dict(**segment,plan_id=plan['id'],recording_state=state,check=job,
                    clip_id=clip['id'] if clip else None))
        accepted_count=sum(s['recording_state']=='accepted' for s in segments)
        pending=sum(s['recording_state']=='needs_confirmation' for s in segments)
        remaining=sum(s['recording_state'] not in ['accepted','skipped'] for s in segments)
        course=store.get('courses',row['course_id']) if row.get('course_id') else None
        if not course:stage='needs_text_api'
        elif course['status'] in ['queued','running']:stage='writing'
        elif course['status']!='completed':stage='writing_failed'
        elif remaining:stage='recording'
        elif len({c['source_group'] for c in accepted.values()})<2:stage='need_more_recordings'
        else:stage='ready_to_train'
        if row.get('status')=='cancelled':stage='cancelled'
        return dict(**row,audio_connection=app.state.audio_service.connection_status(),setup_editable=setup_editable(row),model_plan=build_model_plan(row['model_profile']),stage=stage,course=course,segments=segments,accepted_count=accepted_count,
                    pending_confirmation_count=pending,remaining_count=remaining,total_count=len(segments),
                    accepted_seconds=round(sum(c['seconds'] for c in accepted.values()),2),checks=jobs)

    def generate(ident):
        with lock:return generate_locked(ident)

    def generate_locked(ident):
        row=require_active(store,ident)
        if row.get('course_id'):
            course=store.get('courses',row['course_id'])
            if course['status'] in ['failed','interrupted']:app.state.course_service.resume(course['id'])
            return detail(ident)
        request=PlanRequest(profession=row['industry'],purpose=row['purpose'],include_english=row['include_english'],dataset_id=row['dataset_id'],model_id=row.get('model_id','voxcpm2'))
        try:
            course=app.state.course_service.create(request,'workflow-'+ident+'-revision-'+str(row.get('setup_revision',0)))
        except HTTPException as exc:
            if exc.status_code==409:return detail(ident)
            raise
        row['course_id']=course['id'];store.put('workflows',row);return detail(ident)

    def finish(job,status,message,**fields):
        current=store.get('auto_checks',job['id'])
        if current['status'] in ['superseded','cancelled']:return current
        job.update(status=status,message=message,**fields);return store.put('auto_checks',job)

    def work(ident):
        job=store.get('auto_checks',ident)
        try:
            if store.get('workflows',job['workflow_id']).get('status')=='cancelled':return finish(job,'cancelled','项目已取消，录音保留。')
            if stopping.is_set():return finish(job,'interrupted','校对暂停，录音已保存。')
            source=store.get('sources',job['source_id'])
            if source['status']!='ready':return finish(job,'needs_recording','原件已保存，但格式处理尚未成功。请重试转换或重新录制。')
            if not 3<=source['seconds']<=30:
                return finish(job,'needs_recording','这段录音过短或较长，请按稿件重新录制一遍；完整原件继续保留。')
            try:app.state.audio_service.choose(allow_unverified=True)
            except HTTPException:return finish(job,'needs_audio_api','录音已保存。音频核对尚未连接，请连接并测试模型服务，连接后会继续。')
            with lock:
                if store.get('auto_checks',ident)['status']=='superseded':return
                finish(job,'running','正在核对录音内容…')
                if not job.get('clip_id'):
                    clip=next((c for c in store.all('clips') if c.get('source_id')==source['id'] and
                        c.get('source_start')==0 and c.get('source_end')==source['seconds']),None)
                    if not clip:clip=app.state.intake.candidate(source['id'],Candidate(start=0,end=source['seconds']))
                    job['clip_id']=clip['id'];store.put('auto_checks',job)
            review=app.state.audio_service.check(job['clip_id'])
            with lock:
                if store.get('workflows',job['workflow_id']).get('status')=='cancelled':return finish(job,'cancelled','项目已取消，校对结果保留。')
                if store.get('auto_checks',ident)['status']=='superseded':return
                job['review_id']=review['id'];store.put('auto_checks',job)
            if stopping.is_set():return finish(job,'interrupted','核对结果已保存，可继续完成。')
            with lock:
                if store.get('auto_checks',ident)['status']=='superseded':return
                if review['status']=='checked':
                    app.state.audio_service.resolve(job['clip_id'],Resolution(review_id=review['id'],decision='keep_expected',actor='automatic'))
                    partition(job['dataset_id']);finish(job,'accepted','内容核对通过，已自动加入数据集。')
                else:finish(job,'needs_confirmation','有一处或多处读法需要确认，请回听后选择实际读法。')
        except HTTPException as exc:
            finish(job,'failed',str(exc.detail))
        except Exception:
            finish(job,'failed','校对暂时未完成，录音已保存，请检查连接后重试。')
        finally:
            with lock:active.discard(ident)

    def submit(ident):
        if ident not in active:active.add(ident);executor.submit(work,ident)

    def close():
        stopping.set();executor.shutdown(wait=True,cancel_futures=True)
    app.state.close_auto_checks=close
    app.state.workflow_detail=detail

    @app.get('/api/workflows')
    def projects(include_cancelled: bool=False):
        return [dict(id=w['id'],industry=w['industry'],purpose=w['purpose'],dataset_id=w['dataset_id'],model_id=w.get('model_id','voxcpm2'),status=w.get('status','active')) for w in store.all('workflows') if include_cancelled or w.get('status')!='cancelled']

    @app.get('/api/models')
    def models():
        profiles=[model_profile(ident) for ident in ['voxcpm2','gpt-sovits-v2pro','cosyvoice3']]
        return [dict(**profile,configuration_plan=build_model_plan(profile)) for profile in profiles]

    @app.get('/api/models/{model_id}/plan')
    def model_plan(model_id: ModelId):return build_model_plan(model_profile(model_id))

    @app.get('/api/workflows/{ident}/plan')
    def project_plan(ident: str):
        row=store.get('workflows',ident)
        return build_model_plan(row.get('model_profile') or model_profile(row.get('model_id','voxcpm2')))

    @app.post('/api/workflows')
    def create(value: ProjectInput,idempotency_key: str=Header(min_length=8,max_length=100)):
        signature=hashlib.sha256(json.dumps(value.model_dump(),sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        with lock:
            previous=next((w for w in store.all('workflows') if w['request_key']==idempotency_key),None)
            if previous:
                if previous['signature']!=signature:raise HTTPException(409,'这个创建请求已用于另一份声音用途，请重新提交。')
                return detail(previous['id'])
            dataset=store.new('datasets',name=(value.industry+' · 我的声音')[:100])
            row=store.new('workflows',**value.model_dump(),dataset_id=dataset['id'],course_id=None,
                          snapshot_id=None,signature=signature,request_key=idempotency_key,model_profile=model_profile(value.model_id))
        return generate(row['id'])

    app.add_api_route('/api/workflows/{ident}',detail,methods=['GET'])
    app.add_api_route('/api/workflows/{ident}/generate',generate,methods=['POST'])

    @app.put('/api/workflows/{ident}/setup')
    def edit_setup(ident: str,value: SetupInput):
        with lock,store.lock:
            row=require_active(store,ident)
            if not setup_editable(row):raise HTTPException(409,'已经进入第三步，模型和录音方案已固定。可取消项目后回到第一步新建。')
            if value.setup_revision!=row.get('setup_revision',0):raise HTTPException(409,'项目设置已在其他页面修改，请刷新后再试。')
            fields=value.model_dump(exclude={'setup_revision'})
            if all(row.get(k,False if k=='include_english' else None)==v for k,v in fields.items()):return detail(ident)
            if row.get('course_id'):app.state.course_service.cancel(row['course_id'])
            history=list(row.get('setup_history',[]));history.append({k:row.get(k) for k in ['model_id','model_profile','industry','purpose','include_english','dataset_id','course_id','snapshot_id']})
            dataset=store.new('datasets',name=(value.industry+' · 我的声音')[:100])
            row.update(**fields,dataset_id=dataset['id'],course_id=None,snapshot_id=None,model_profile=model_profile(value.model_id),
                setup_history=history,setup_revision=value.setup_revision+1)
            store.put('workflows',row);return detail(ident)

    @app.post('/api/workflows/{ident}/cancel')
    def cancel_project(ident: str):
        service=app.state.training_service
        with service['lock']:
            with lock:
                row=store.get('workflows',ident);row.update(status='cancelled',cancelled_at=row.get('cancelled_at',time.time()));store.put('workflows',row)
                if row.get('course_id'):app.state.course_service.cancel(row['course_id'])
                for job in store.all('auto_checks'):
                    if job['workflow_id']==ident and job['status'] in ['queued','running','interrupted','failed','needs_audio_api']:
                        job.update(status='cancelled',message='项目已取消，录音与校对结果保留。');store.put('auto_checks',job)
            stopping=[];campaigns=[c for c in store.all('campaigns') if c.get('workflow_id')==ident]
            identifiers={c['id'] for c in campaigns}
            for kind,directory,rows in [('campaigns','jobs',campaigns),('auditions','auditions',[a for a in store.all('auditions') if a.get('campaign_id') in identifiers])]:
                for job in rows:
                    if job.get('status') not in ['running','starting']:continue
                    try:
                        host=service['host_for'](job['environment']);host.write_json(host.join(directory,job['id'],'control.json'),dict(token=job['token'],stop=True))
                        stopping.append(dict(kind=kind,id=job['id'],status='stop_requested'))
                    except (HTTPException,OSError,ValueError,EOFError,SSHException):stopping.append(dict(kind=kind,id=job['id'],status='needs_connection'))
            row['cancellation_jobs']=stopping;store.put('workflows',row)
            pending=any(j['status']=='needs_connection' for j in stopping)
            return dict(id=ident,status='cancelled',jobs=stopping,instance_powered_off=False,
                message='项目已取消，素材和结果已保留。'+('部分远端停止请求未送达，请重新连接后重试取消，或在实例中检查任务。' if pending else '已向运行任务发送停止请求，停止仍需进程确认。' if stopping else '')+'AutoDL实例未关闭。')

    @app.post('/api/workflows/{ident}/recordings',status_code=202)
    def recording(ident: str,value: RecordingInput):
        row=require_active(store,ident);source=store.get('sources',value.source_id)
        if source['dataset_id']!=row['dataset_id'] or not source.get('plan_id') or not source.get('segment_id'):
            raise HTTPException(422,'录音必须关联本声音项目的一段稿件。')
        with lock:
            require_active(store,ident)
            previous=next((j for j in store.all('auto_checks') if j['workflow_id']==ident and j['source_id']==source['id']),None)
            if previous:return previous
            for older in store.all('auto_checks'):
                if older['workflow_id']==ident and older['plan_id']==source['plan_id'] and older['segment_id']==source['segment_id']:
                    older.update(status='superseded',message='已采用更新的录音，本次结果仅作历史保留。');store.put('auto_checks',older)
            # A newly adopted take replaces the old current take, but never deletes the original file or frozen exports.
            for clip in store.all('clips'):
                if clip['dataset_id']==row['dataset_id'] and clip.get('plan_id')==source['plan_id'] and clip.get('segment_id')==source['segment_id']:
                    clip.update(status='excluded',superseded_by_source=source['id']);store.put('clips',clip)
            job=store.new('auto_checks',workflow_id=ident,dataset_id=row['dataset_id'],source_id=source['id'],
                plan_id=source['plan_id'],segment_id=source['segment_id'],status='queued',message='录音已保存，等待自动校对。',clip_id=None,review_id=None)
            row['snapshot_id']=None;store.put('workflows',row)
            submit(job['id']);return job

    @app.get('/api/auto-checks/{ident}')
    def job_detail(ident: str):
        row=store.get('auto_checks',ident)
        if row.get('review_id'):row['review']=store.get('audio_reviews',row['review_id'])
        return row

    @app.post('/api/auto-checks/{ident}/resume',status_code=202)
    def resume(ident: str):
        with lock:
            row=store.get('auto_checks',ident)
            require_active(store,row['workflow_id'])
            if row['status'] in ['queued','running','accepted','needs_confirmation','skipped','superseded']:return row
            row.update(status='queued',message='正在继续校对…');store.put('auto_checks',row);submit(ident);return row

    @app.post('/api/auto-checks/{ident}/resolve')
    def resolve(ident: str,value: Decision):
        with lock:
            job=store.get('auto_checks',ident)
            require_active(store,job['workflow_id'])
            if job['status']=='superseded':raise HTTPException(409,'已经采用更新的录音，请核对当前录音。')
            if value.decision in ['rerecord','skip']:
                if job.get('clip_id'):
                    clip=store.get('clips',job['clip_id']);clip['status']='excluded';store.put('clips',clip)
                if value.decision=='skip':
                    plan=store.get('script_plans',job['plan_id'])
                    for segment in plan['segments']:
                        if segment['id']==job['segment_id']:segment['review_status']='skipped'
                    store.put('script_plans',plan)
                return finish(job,'skipped' if value.decision=='skip' else 'needs_recording','已排除当前录音。')
            if not job.get('review_id'):raise HTTPException(409,'这段录音还没有可确认的校对结果。')
            app.state.audio_service.resolve(job['clip_id'],Resolution(review_id=job['review_id'],decision=value.decision,text=value.text))
            partition(job['dataset_id']);return finish(job,'accepted','实际读法已确认，已自动加入数据集。')

    @app.post('/api/workflows/{ident}/freeze')
    def freeze(ident: str):
        with lock:
            require_active(store,ident)
            project=detail(ident)
            if project['stage']!='ready_to_train':raise HTTPException(409,'请先完成录音校对和待确认项，再准备训练。')
            partition(project['dataset_id'])
            snapshot=app.state.snapshot_dataset(project['dataset_id'])
            row=store.get('workflows',ident);row['snapshot_id']=snapshot['id'];store.put('workflows',row)
            return dict(snapshot_id=snapshot['id'],message='数据已自动整理并检查完成，可以检查训练环境。')
