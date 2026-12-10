import json,glob,sys,statistics
sys.path.insert(0,'.')
from v4_units import split_units
for pat in sys.argv[1:]:
    n=[len(split_units(c.get('text'))) for f in glob.glob(pat) for c in json.load(open(f))]
    print(pat.split('/')[-3], 'chunks',len(n),'units',sum(n),'median',statistics.median(n),'max',max(n),'>400',sum(x>400 for x in n))
