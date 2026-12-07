"""Shared guards for cancelled projects; retained artifacts remain readable."""
from fastapi import HTTPException


def require_active(store,ident):
    row=store.get('workflows',ident)
    if row.get('status')=='cancelled':raise HTTPException(409,'这个项目已取消，素材和结果保留。请回到第一步新建项目。')
    return row


def require_active_dataset(store,dataset_id):
    for row in store.all('workflows'):
        if row['dataset_id']==dataset_id and row.get('status')=='cancelled':require_active(store,row['id'])
