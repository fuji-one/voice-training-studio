"""Durable single-worker course generation; no automatic retries that spend API credits."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import math
import threading
from types import SimpleNamespace

from fastapi import Header, HTTPException
from fastapi.responses import Response

from .planner import allocate, build_blueprint, public_blueprint, MAX_BATCH, SECONDS_PER_SEGMENT
from .script_api import PlanRequest


def register_courses(app, store):
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='course')
    active = set()
    lock = threading.RLock()
    stopping = threading.Event()
    def provider_snapshot(profile):
        return {k:profile[k] for k in ['base_url','model','json_mode']}

    def course_provider(row):
        profile,key=app.state.script_service.choose_provider(row['profile_id'])
        if row.get('provider_snapshot') and provider_snapshot(profile)!=row['provider_snapshot']:
            raise HTTPException(409,'课程使用的接口配置已改变，请恢复原地址、模型和JSON配置并测试后继续。')
        return profile,key
    for row in store.all('courses'):
        if row['status'] in {'queued', 'running'}:
            row.update(status='interrupted', error='服务曾中断；重新连接并测试API后可继续，已生成稿件保留。')
            store.put('courses', row)

    def reconciled(row):
        plans = sorted([p for p in store.all('script_plans') if p.get('course_id') == row['id']],
                       key=lambda p: p['course_batch'])
        row.update(plan_ids=[p['id'] for p in plans], generated_count=sum(len(p['segments']) for p in plans),
                   usage={'total_tokens': sum((p.get('usage') or {}).get('total_tokens', 0) for p in plans)})
        return row, plans

    def work(ident):
        try:
            with store.lock:
                row, plans = reconciled(store.get('courses', ident))
                if row.get('cancel_requested'):return
                row.update(status='running', error=None);store.put('courses', row)
            request = PlanRequest(**row['request'])
            while row['generated_count'] < row['target_count']:
                if store.get('courses',ident).get('cancel_requested'):return
                if stopping.is_set():
                    with store.lock:
                        row=store.get('courses',ident)
                        if not row.get('cancel_requested'):
                            row.update(status='interrupted', error='服务停止，已完成批次保留。');store.put('courses',row)
                    return
                profile, key = course_provider(row)
                remaining = {k: v - sum(s['category'] == k for p in plans for s in p['segments'])
                             for k, v in row['allocation'].items()}
                allocation = allocate(min(MAX_BATCH, row['target_count']-row['generated_count']),
                                      {k: v for k, v in remaining.items() if v > 0}, remaining)
                bp = {**row['planning'], 'category_allocation': allocation, 'batch_count': sum(allocation.values()),
                      'batch_index': row['first_batch']+len(plans)}
                prepared = SimpleNamespace(**{**request.model_dump(), 'categories': list(allocation),
                    'count': bp['batch_count'], 'category_allocation': allocation, 'batch_index': bp['batch_index'],
                    'course_id': ident, 'course_batch': len(plans), 'course_offset': row['generated_count'],'model_rules':bp.get('model_rules',{})})
                # Association is part of the initial atomic SQLite plan insert, not a second update.
                plan = app.state.script_service.generate_prepared(request, prepared, bp, profile, key)
                with store.lock:
                    row, plans = reconciled(store.get('courses',ident))
                    store.put('courses', row)
                    if row.get('cancel_requested'):return
            with store.lock:
                row=store.get('courses',ident)
                if not row.get('cancel_requested'):row.update(status='completed',error=None);store.put('courses',row)
        except HTTPException as exc:
            with store.lock:
                row=store.get('courses',ident)
                if not row.get('cancel_requested'):row.update(status='failed',error=str(exc.detail));store.put('courses',row)
        except Exception:
            with store.lock:
                row=store.get('courses',ident)
                if not row.get('cancel_requested'):row.update(status='failed',error='生成任务异常停止；已完成的批次保留，可检查设置后继续。');store.put('courses',row)
        finally:
            with lock:
                active.discard(ident)

    def submit(ident):
        if ident not in active:
            active.add(ident)
            executor.submit(work, ident)

    def close():
        stopping.set()
        executor.shutdown(wait=True, cancel_futures=True)
    app.state.close_courses = close

    def cancel(ident):
        with store.lock:
            row=store.get('courses',ident)
            if row['status']=='completed':return row
            row.update(cancel_requested=True,status='cancelled',error='本次生成已取消，已完成稿件保留；在途请求结束后不再生成新批次。')
            store.put('courses',row);return row

    @app.get('/api/courses')
    def courses():
        return store.all('courses')

    @app.get('/api/courses/{ident}')
    def detail(ident: str):
        return store.get('courses', ident)

    @app.get('/api/courses/{ident}/export')
    def export(ident: str, format: str = 'txt'):
        row, plans = reconciled(store.get('courses', ident))
        if format == 'json':
            content = json.dumps(dict(course=row, plans=plans), ensure_ascii=False, indent=2)
            mime = 'application/json'
        elif format == 'txt':
            lines = [row['name'], f"已生成{row['generated_count']}/{row['target_count']}段 · {row['status']}",
                     '录音提示和标题不读出；请先确认正文和读法。', '']
            for index, segment in enumerate((s for p in plans for s in p['segments']), 1):
                lines.extend([f"{index:02d} · {segment['title']}", '【提示，不读出】'+segment['direction'],
                              *(['【读法提示，不读出】'+'；'.join(r['written']+' → '+r['spoken'] for r in segment['readings'])] if segment.get('readings') else []),
                              segment['spoken_text'], ''])
            content = '\n'.join(lines); mime = 'text/plain'
        else:
            raise HTTPException(422, '导出格式需为txt或json。')
        return Response(content.encode(), media_type=mime,
                        headers={'Content-Disposition': f'attachment; filename="course-{ident}.{format}"'})

    @app.post('/api/courses', status_code=202)
    def create(request: PlanRequest, idempotency_key: str = Header(min_length=8, max_length=100)):
        signature = hashlib.sha256(json.dumps(request.model_dump(), sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        with lock:
            previous = next((r for r in store.all('courses') if r['idempotency_key'] == idempotency_key), None)
            if previous:
                if previous['request_signature'] != signature:
                    raise HTTPException(409, '此请求标识已用于另一份课程，请刷新规划后再创建。')
                return previous
            profile, _ = app.state.script_service.choose_provider(request.profile_id)
            prepared, bp = app.state.script_service.prepare(request)
            identity = bp['intent_id']
            previous = next((r for r in reversed(store.all('courses')) if r['planning']['intent_id'] == identity
                             and r['status'] != 'completed'), None)
            if previous:
                return previous
            count = math.ceil(bp['remaining_unplanned_seconds'] / bp['target_seconds_per_segment'])
            weights = bp['category_allocation']
            row = store.new('courses', name=request.profession+' · 完整录音课程',
                request={**request.model_dump(), 'dataset_id': prepared.dataset_id,'model_id':prepared.model_id}, request_signature=signature,
                profile_id=profile['id'], idempotency_key=idempotency_key, planning=public_blueprint(bp),
                provider_snapshot=provider_snapshot(profile),
                allocation=allocate(count, weights), target_count=count, generated_count=0,
                first_batch=bp['batch_index'], plan_ids=[], status='queued', error=None, usage={})
            submit(row['id'])
            return row

    @app.post('/api/courses/{ident}/resume', status_code=202)
    def resume(ident: str):
        with lock:
            row = store.get('courses', ident)
            if row.get('cancel_requested'):raise HTTPException(409,'这份课程已取消，已有稿件保留；请从当前声音用途重新生成。')
            if row['status'] in {'completed', 'queued', 'running'}:
                return row
            course_provider(row)
            row.update(status='queued', error=None)
            store.put('courses', row)
            submit(ident)
            return row

    app.state.course_service=SimpleNamespace(create=create,resume=resume,cancel=cancel)
