"""Download every rspack chunk of the Slack web client.

Usage: python3 -I fetch_chunks.py CLIENT_HTML OUTDIR
Reads the chunk map (S.u) from the inline runtime in the client HTML page and fetches each
chunk from a.slack-edge.com. The files are data only: never execute them.
"""
import concurrent.futures, json, os, sys, urllib.request

html, out = sys.argv[1], sys.argv[2]
s = open(html, encoding="utf-8", errors="replace").read()
i = s.index("S.u=e=>{var __cf=") + len("S.u=e=>{var __cf=")
chunks = json.loads(s[i:s.index("};", i) + 1])
base = "https://a.slack-edge.com/bv1-13/"
os.makedirs(out, exist_ok=True)


def get(item):
    name, h = item
    fn = f"gantry-v2-async-{name}.{h}.min.js"
    path = os.path.join(out, fn)
    if os.path.exists(path) and os.path.getsize(path) > 0:
        return fn, "cached"
    req = urllib.request.Request(base + fn, headers={"User-Agent": "Mozilla/5.0"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read()
            open(path, "wb").write(data)
            return fn, len(data)
        except Exception as e:
            err = str(e)
    return fn, "ERR " + err


with concurrent.futures.ThreadPoolExecutor(16) as ex:
    res = list(ex.map(get, chunks.items()))
bad = [r for r in res if isinstance(r[1], str) and r[1].startswith("ERR")]
print(len(res), "chunks;", len(bad), "failed")
for b in bad[:20]:
    print(b)
