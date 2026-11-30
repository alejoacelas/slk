"""Write a one-line description for each internal (non-public) method with Claude Haiku.

Usage: python3 -I describe.py EXTRACT.json PUBLIC.json NAMES.json OUT.json
Runs `claude -p --model haiku` (subscription) on batches of methods; inputs are the method name,
parameters seen, descriptions of the thunks that call it and the feature chunks it appears in.
Existing entries in OUT.json are kept (resumable).
"""
import concurrent.futures, json, os, re, subprocess, sys

extract = {x["name"]: x for x in json.load(open(sys.argv[1]))}
public = json.load(open(sys.argv[2]))
names = json.load(open(sys.argv[3]))
out_path = sys.argv[4]
done = json.load(open(out_path)) if os.path.exists(out_path) else {}


def feature(f):
    f = re.sub(r"\.[0-9a-f]{16}\.min\.js$", "", f)
    f = re.sub(r"^gantry-v2-(async-)?(shared-|vendors-)?", "", f)
    f = re.sub(r"-[0-9a-f]{6}$", "", f)
    return f.replace("js_modern_", "").replace("js_projects_", "")[:90]


def item(n):
    x = extract.get(n, {})
    feats = [feature(f) for f in x.get("files", []) if "generated_types" not in f][:4]
    return {"method": n, "params": list(x.get("params", {}))[:10], "caller_descriptions": x.get("hints", []),
            "fetcher": (x.get("fetchers") or [None])[0], "feature_chunks": feats}


todo = [n for n in names if n not in public and n not in done]
batches = [todo[i:i + 120] for i in range(0, len(todo), 120)]
PROMPT = """You are cataloguing Slack's internal web-client API methods. For each method below, write a
one-line description (at most 15 words) of what it does, inferred from its name, parameters, the
descriptions of the client code that calls it and the feature chunks where it appears. Start with a
verb ("Lists...", "Marks..."). Say "Probably" at the start when the evidence is only the name.
Reply with ONLY a JSON object mapping method name to description, no prose, no code fences.

"""


def run(batch):
    data = json.dumps([item(n) for n in batch], indent=0)
    for attempt in range(2):
        r = subprocess.run(["claude", "-p", "--model", "haiku", "--output-format", "text"],
                           input=PROMPT + data, capture_output=True, text=True, timeout=600)
        txt = r.stdout.strip()
        txt = re.sub(r"^```(?:json)?|```$", "", txt).strip()
        try:
            return json.loads(txt[txt.index("{"):txt.rindex("}") + 1])
        except Exception:
            continue
    return {}


with concurrent.futures.ThreadPoolExecutor(6) as ex:
    for res in ex.map(run, batches):
        done.update({k: v for k, v in res.items() if isinstance(v, str)})
json.dump(done, open(out_path, "w"), indent=1, sort_keys=True)
print(len(done), "descriptions;", len([n for n in todo if n not in done]), "missing")
