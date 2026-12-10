"""Occasion type labels per class in the current vault: count per type, and how many carry any of the
meetings view's words. Type labels come from the schema's type lists (no corpus text)."""
import collections, json
from artmind.graph_query import neo4j_session, READ_ACCESS

WORDS = ['meeting', 'call', 'discussion', 'huddle', 'sync', 'standup', '1-1', 'one-on-one']
with neo4j_session(READ_ACCESS, quiet=True) as s:
    rows = s.run("MATCH (e:Entity) WHERE e.entity_class IN ['EVENT','ACTIVITY'] RETURN e.entity_class AS c, "
                 "toLower(coalesce(e.type,'')) AS t, toLower(coalesce(e.name,'')) AS n").data()
types = collections.Counter((r['c'], r['t']) for r in rows)
hit_type = sum(1 for r in rows if r['t'] == 'meeting')
hit_name = sum(1 for r in rows if any(w in r['n'] for w in WORDS))
print(json.dumps({'event_activity': len(rows), 'type_is_meeting': hit_type, 'name_has_view_word': hit_name,
                  'top_types': types.most_common(12)}))
