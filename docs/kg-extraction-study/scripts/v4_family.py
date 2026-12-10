"""Agreement when a named list and its members count as one family (set of classes used in the family)."""
import json,sys
d=json.load(open(sys.argv[1]))
c=lambda x:'none' if not x or str(x.get('class') or 'none').lower()=='none' else x['class']
n=agree=0; nf=af=0
for j in d['jobs']:
    a,b=({int(k):v for k,v in r['answers'].items()} for r in j['runs'][:2])
    fam={}
    for i,u in enumerate(j['units'],1):
        root=(u['member_of']+1) if u['member_of'] is not None else i
        fam.setdefault(root,[]).append(i)
    for root,ids in fam.items():
        sa={c(a.get(i)) for i in ids}-{'none'}; sb={c(b.get(i)) for i in ids}-{'none'}
        n+=1; agree+= sa==sb
        if len(ids)>1: nf+=1; af+= sa==sb
print(f'families {n}, same class set {agree/n:.3f}; multi-unit families {nf}, same {af/max(1,nf):.3f}')
