"""Own generated replies are recoverable evidence, not proof of heard speech."""
from .continuity import _query_excerpt
from .persona import expanded_terms


def own_reply_evidence(memory, sid, query, scope):
    qt=expanded_terms(query)
    sources=('cabina-world',) if scope=='world' else ('cabina-world','cabina-private_pc')
    condition=','.join('?' for _ in sources)
    with memory.connect() as db:
        count=db.execute(f"SELECT count(*) FROM events WHERE session=? AND role='assistant' AND source IN ({condition})",(sid,*sources)).fetchone()[0]
        rows=[]
        recent=[dict(r) for r in db.execute(f"SELECT * FROM events WHERE session=? AND role='assistant' AND source IN ({condition}) ORDER BY id DESC LIMIT 4",(sid,*sources))]
        if qt:
            match=' OR '.join('"'+t.replace('"','')+'"' for t in sorted(qt)[:16])
            rows=[dict(r) for r in db.execute(f"""SELECT e.* FROM event_search f JOIN events e ON e.id=f.rowid
                WHERE event_search MATCH ? AND e.session=? AND e.role='assistant' AND e.source IN ({condition})
                ORDER BY bm25(event_search),e.id DESC LIMIT 3""",(match,sid,*sources))]
    matches=len(rows)
    seen={r['id'] for r in rows}
    rows += [r for r in recent if r['id'] not in seen]
    return {'session_id':sid,'searched_own_replies':count,'matched':matches,
            'records':[dict(_query_excerpt(r,550,qt),evidence='generated reply; audio delivery and hearing not established by this record') for r in rows[:4]],
            'coverage':'Same session and permitted channel only: up to 3 lexical matches plus recent own replies, 4 excerpts total. No match is not evidence that I never said it.'}
