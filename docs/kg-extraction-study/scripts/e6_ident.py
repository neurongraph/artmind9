import sys, json, yaml
from pathlib import Path
from artmind.schema_validate import class_identity
out = {}
for v in sys.argv[1:]:
    for f in sorted(Path(v).expanduser().glob(".artmind/domains/schemas/*_schema.yaml")):
        s = yaml.safe_load(f.read_text())
        for c in (s.get("entity_types") or {}):
            out.setdefault(Path(v).name, {})[c] = class_identity(s, c)
json.dump(out, open("ident.json", "w"), indent=1)
for k, d in out.items():
    import collections; print(k, collections.Counter(d.values()))
