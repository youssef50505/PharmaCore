"""POS-lane fixture audit: fixture fields the real server never sends, that a screen actually reads."""
import json, re, collections, os, glob

import argparse, os

ap = argparse.ArgumentParser(description="POS-lane fixture audit: fields a test invents that the server never sends.")
ap.add_argument("--capture", action="append", required=True, help="JSONL written by qc-capture.ts (repeatable)")
ap.add_argument("--shapes", required=True, help="JSON from pos_shape_probe.py: the keys each endpoint really returns")
ap.add_argument("--out", default="", help="write the verdicts as JSON here")
ap.add_argument("--frontend-src", default=os.environ.get("QC_FRONTEND_SRC", "frontend/src/"),
                help="the frontend source tree to check 'does the screen read it' against")
args = ap.parse_args()
CAPTURES = args.capture
SRC = args.frontend_src.rstrip('/') + '/'
SHAPES_FILE = args.shapes
SKIP_FIELDS = {'detail'}          # the error envelope, not a payload field

def keys_of(obj, prefix="", depth=0, out=None):
    if out is None:
        out = set()
    if depth > 2:
        return out
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.add(prefix + k)
            keys_of(v, prefix + k + ".", depth + 1, out)
    elif isinstance(obj, list):
        for el in obj[:5]:
            keys_of(el, prefix + "[].", depth + 1, out)
    return out

def norm(path):
    path = path.split('?')[0]
    path = re.sub(r'/\d+(?=/|$)', '/{id}', path)
    return path.rstrip('/') or '/'

fx = collections.defaultdict(lambda: {'keys': set(), 'bodies': 0})
for cap in CAPTURES:
    for line in open(cap):
        r = json.loads(line)
        if 'url' not in r:
            continue
        try:
            body = json.loads(r['body'])
        except Exception:
            continue
        ent = fx[(r['method'], norm(r['url']))]
        ent['keys'] |= keys_of(body)
        ent['bodies'] += 1

srv = json.load(open(SHAPES_FILE))
shapes = {}
for k, v in srv['shapes'].items():
    m, p = k.split(' ', 1)
    shapes[(m, norm(p))] = set(v)

# every non-test source line + every /api/... literal per file, to scope "the screen that calls it"
files = [f for f in glob.glob(SRC + '**/*.ts*', recursive=True) if '.test.' not in f]
apilit = {}
lines = []
for f in files:
    txt = open(f, encoding='utf-8', errors='ignore').read()
    apilit[f] = set(re.findall(r'/api/[A-Za-z0-9_\-/${}.]*', txt))
    for i, row in enumerate(txt.split('\n'), 1):
        lines.append((f.replace(SRC, ''), i, row))

def consumers(path):
    seg = [s for s in path.split('/') if s and not s.startswith('{')]
    tail = '/' + '/'.join(seg[-2:]) if len(seg) >= 2 else '/' + seg[-1]
    out = set()
    for f, lits in apilit.items():
        for lit in lits:
            if lit.startswith(path) or path.startswith(lit.split('$')[0].rstrip('/')) and lit.split('$')[0].count('/') > 2:
                out.add(f.replace(SRC, ''))
    if not out:                     # fall back to the distinctive last segment
        key = seg[-1]
        out = {f.replace(SRC, '') for f, lits in apilit.items() if any(key in l for l in lits)}
    return out

def readers(field, scope):
    pat = re.compile(r'(\.' + re.escape(field) + r'\b)|(\[\s*[\'"]' + re.escape(field) + r'[\'"]\s*\])')
    return [(f, i, row.strip()[:100]) for f, i, row in lines if f in scope and pat.search(row)]

confirmed, extras, unmeasured = [], [], []
for (method, path), ent in sorted(fx.items()):
    sk = shapes.get((method, path))
    if not sk:
        continue
    scope = consumers(path)
    missing = sorted(k for k in ent['keys'] - sk if re.split(r'[.\[]', k)[-1] not in SKIP_FIELDS)
    if not missing:
        continue
    for key in missing:
        field = re.split(r'[.\[]', key)[-1]
        container = key.split('.[]')[0] if '.[]' in key else None
        if container and container in sk and not any(k.startswith(container + '.[]') for k in sk):
            unmeasured.append((method, path, key, 'server list was empty'))
            continue
        hits = readers(field, scope)
        if hits:
            confirmed.append((method, path, key, hits[:2]))
        else:
            extras.append((method, path, key))

print(f"fixture endpoints {len(fx)} | measured {sum(1 for k in fx if shapes.get(k))} | "
      f"missing keys {len(confirmed)+len(extras)+len(unmeasured)}")
print(f"\nCONFIRMED: fixture has it, the server does not, and the screen reads it ({len(confirmed)})\n")
for method, path, key, hits in confirmed:
    print(f"  {method} {path}  ->  {key}")
    for f, i, row in hits:
        print(f"      {f}:{i}  {row}")
print(f"\nextra in the fixture, no screen in scope reads it ({len(extras)})")
for method, path, key in extras:
    print(f"  {method} {path}  {key}")
print(f"\nnot measured: the server sent an empty list ({len(unmeasured)})")
for method, path, key, why in unmeasured[:20]:
    print(f"  {method} {path}  {key}  ({why})")
if args.out:
    json.dump({'confirmed': confirmed, 'extras': extras, 'unmeasured': unmeasured}, open(args.out, 'w'), indent=1)
