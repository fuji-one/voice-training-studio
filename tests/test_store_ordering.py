import json
from studio.app import Store


def test_updates_preserve_insertion_identity_and_creation_order(tmp_path):
    store=Store(tmp_path);old=store.new('auto_checks',status='accepted');new=store.new('auto_checks',status='queued')
    with store.db() as db:before=db.execute('SELECT rowid FROM objects WHERE id=?',(old['id'],)).fetchone()[0]
    old['status']='superseded';store.put('auto_checks',old)
    assert [r['id'] for r in store.all('auto_checks')]==[old['id'],new['id']]
    with store.db() as db:after=db.execute('SELECT rowid FROM objects WHERE id=?',(old['id'],)).fetchone()[0]
    assert before==after


def test_legacy_replaced_rows_are_sorted_by_creation_not_last_update(tmp_path):
    store=Store(tmp_path)
    first=store.new('sources',name='old');second=store.new('sources',name='new')
    first['created_at']='2020-01-01T00:00:00+00:00';second['created_at']='2020-01-02T00:00:00+00:00'
    store.put('sources',first);store.put('sources',second)
    with store.db() as db:db.execute('INSERT OR REPLACE INTO objects VALUES (?,?,?)',('sources',first['id'],json.dumps(first)))
    assert [r['name'] for r in store.all('sources')]==['old','new']
