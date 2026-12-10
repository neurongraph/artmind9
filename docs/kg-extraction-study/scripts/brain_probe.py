"""Graph-feature probe for one journal pilot vault (run inside it). PRIVATE CORPUS: prints counts only,
never names or text. Views (wide range; per year), mart dry run, happenings for generic terms, per-class
entity counts, occasions named by their type, connections per PERSON."""
import collections, json, os, statistics, subprocess
from artmind.graph_query import neo4j_session, READ_ACCESS

env = os.environ | {'ARTMIND_NO_PROXY': '1'}
D = 'personal_journal'


def cli(*args):
    out = subprocess.run(['artmind', *args, '--compact'], capture_output=True, text=True, env=env)
    try:
        return json.loads(out.stdout)
    except Exception:
        return {'error': (out.stderr or out.stdout)[-200:].replace('\n', ' ')}


def nrows(d):
    if 'error' in d:
        return 'ERR'
    return d.get('rows_total', len(d.get('rows') or []))


res = {}
with neo4j_session(READ_ACCESS, quiet=True) as s:
    years = [r['y'] for r in s.run("MATCH (d:Document) WHERE d._valid_precision <> 'none' AND d._valid_from IS NOT NULL "
                                   "RETURN DISTINCT substring(toString(d._valid_from),0,4) AS y ORDER BY y").data()]
    cls = {r['c']: r['n'] for r in s.run("MATCH (e:Entity) RETURN e.entity_class AS c, count(*) AS n").data()}
    occ = s.run("MATCH (e:Entity) WHERE e.entity_class IN ['EVENT','ACTIVITY','PLAN','STATE_CHANGE'] "
                "RETURN count(e) AS n, sum(CASE WHEN toLower(e.name) = toLower(coalesce(e.type,'')) THEN 1 ELSE 0 END) AS by_type, "
                "count(e._valid_from) AS dated").single()
    conns = [r['c'] for r in s.run("MATCH (e:Entity {entity_class:'PERSON'}) OPTIONAL MATCH (e)-[r:RELATES_TO]-() "
                                   "RETURN e._id AS id, count(r) AS c").data()]
    rels = s.run("MATCH ()-[r:RELATES_TO]->() RETURN count(r) AS n").single()['n']
res['years'] = len(years)
res['classes'] = cls
res['occasions'] = dict(occ)
res['person_connections'] = {'persons': len(conns), 'median': statistics.median(conns) if conns else 0,
                             'zero': sum(1 for c in conns if c == 0)}
res['relates_to'] = rels
res['view_meetings_all'] = nrows(cli('query', 'views', 'run', 'meetings_in_range', '--domain', D,
                                     '--param', 'start_date=1990-01-01', '--param', 'end_date=2035-12-31'))
res['view_meetings_by_year'] = {y: nrows(cli('query', 'views', 'run', 'meetings_in_range', '--domain', D,
                                             '--param', f'start_date={y}-01-01', '--param', f'end_date={y}-12-31'))
                                for y in years}
res['view_trips_by_year'] = {y: nrows(cli('query', 'views', 'run', 'trips_by_year', '--domain', D, '--param', f'year={y}'))
                             for y in years}
m = cli('mart', 'build', '--domain', D, '--dryRun')
res['mart_rows'] = m.get('rows') if 'rows' in m else m
res['happenings'] = {t: nrows(cli('query', 'happenings', '--domain', D, '--match', t, '--limit', '1000'))
                     for t in ['trip', 'dinner', 'meeting', 'walk', 'visit', 'doctor', 'birthday', 'holiday', 'work', 'family']}
print(json.dumps(res))
