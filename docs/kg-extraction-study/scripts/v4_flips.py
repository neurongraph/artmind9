import json,collections,sys
d=json.load(open(sys.argv[1]))
c=lambda x:'none' if not x or str(x.get('class') or 'none').lower()=='none' else x['class']
rows=[]
for j in d['jobs']:
    a,b=({int(k):v for k,v in r['answers'].items()} for r in j['runs'][:2])
    fl=[i for i in range(1,len(j['units'])+1) if c(a.get(i))!=c(b.get(i))]
    if not fl: continue
    groups=collections.Counter(j['units'][i-1]['member_of'] for i in fl)
    dirn=collections.Counter('r1' if c(a.get(i))!='none' else 'r2' for i in fl)
    rows.append((len(fl),j['domain'],len(j['units']),dict(dirn),len(groups),groups.most_common(3)))
for r in sorted(rows,reverse=True)[:8]: print(r)
if len(sys.argv)>2:
    j=max(d['jobs'],key=lambda j:sum(c(j['runs'][0]['answers'].get(str(i)))!=c(j['runs'][1]['answers'].get(str(i))) for i in range(1,len(j['units'])+1)))
    a,b=j['runs'][0]['answers'],j['runs'][1]['answers']
    for i,u in enumerate(j['units'],1):
        if c(a.get(str(i)))!=c(b.get(str(i))): print(i,u['shape'],u['member_of'],c(a.get(str(i))),c(b.get(str(i))),'|',u['text'][:90])
