"""Assemble catalog/methods.json and catalog/summary.md.

Usage: python3 -I build_catalog.py EXTRACT.json PUBLIC.json PROBE.jsonl DESCRIPTIONS.json CATALOG_DIR
"""
import collections, json, re, sys

extract = {x["name"]: x for x in json.load(open(sys.argv[1]))}
public = json.load(open(sys.argv[2]))
probe = {}
for line in open(sys.argv[3]):
    r = json.loads(line)
    probe[r["name"]] = r
desc = json.load(open(sys.argv[4]))
outdir = sys.argv[5]


def chunk(f):
    f = re.sub(r"\.[0-9a-f]{16}\.min\.js$", "", f)
    return re.sub(r"^gantry-v2-(async-)?", "", f)


# Errors meaning the token itself was not let through. Anything else (validation errors, and
# access_denied / feature_disabled / not_allowed gates on plan or role) means the token type passed.
REFUSED = {"not_allowed_token_type", "invalid_auth", "not_authed", "missing_scope", "unknown_method",
           "token_revoked", "account_inactive", "method_deprecated", "deprecated_endpoint"}


def passed(err):
    return err is None or not (err in REFUSED or err.startswith(("http_", "transport_")))


def acceptance(p):
    if not p or p.get("probe") != "called":
        return "not probed"
    b, o = p["browser"]["error"], p["official"]["error"]
    if b == "unknown_method" and o in ("unknown_method", "not_allowed_token_type"):
        return "unknown method"
    ba, oa = passed(b), passed(o)
    return {(True, True): "both", (True, False): "browser only", (False, True): "official only",
            (False, False): "neither"}[(ba, oa)]


methods = []
for name in sorted(probe):
    x, pub, p = extract.get(name), public.get(name), probe[name]
    acc = acceptance(p)
    if x and x["sources"] == ["literal"] and not pub and acc == "unknown method":
        continue  # a string that looks like a method but Slack does not know it
    missing = set()
    for side in ("browser", "official"):
        for m in (p.get(side) or {}).get("messages", []):
            mm = re.search(r"missing required field: (\w+)", m)
            if mm:
                missing.add(mm.group(1))
    req_docs = set((pub or {}).get("args", {}).get("required", [])) - {"token"}
    seen = dict((x or {}).get("params", {}))
    names = list(seen) + [a for a in (pub or {}).get("args", {}).get("required", []) + (pub or {}).get("args", {}).get("optional", [])
                          if a not in seen and a != "token"] + sorted(missing - set(seen))
    cwp = (x or {}).get("calls_with_params", 0)
    params = []
    for a in names:
        if a in req_docs or a in missing:
            req = True
        elif pub and a in pub["args"].get("optional", []):
            req = False
        elif cwp >= 2 and seen.get(a, 0) == cwp:
            req = "likely"  # passed at every call site seen
        else:
            req = None
        params.append({"name": a, "required": req, "calls": seen.get(a, 0)})
    files = sorted({chunk(f) for f in (x or {}).get("files", [])})
    entry = {
        "name": name,
        "area": name.split(".")[0],
        "public": bool(pub),
        "description": (pub or {}).get("description") or desc.get(name),
        "description_source": "slack docs" if pub else ("inferred" if name in desc else None),
        "params": params,
        "required_evidence": sorted(({"docs"} if req_docs else set()) | ({"probe error"} if missing else set())
                                    | ({"all call sites"} if any(q["required"] == "likely" for q in params) else set())),
        "bundle": {"seen": bool(x), "how": (x or {}).get("sources", []), "fetchers": (x or {}).get("fetchers", []),
                   "call_sites": (x or {}).get("calls", 0), "callers": (x or {}).get("hints", []),
                   "chunks": files[:12], "chunk_count": len(files)},
        "tokens": {
            "acceptance": acc,
            "probe": p.get("probe"),
            "probe_args": p.get("args"),
            "browser": (p.get("browser") or {}).get("error", "ok") if p.get("browser") else None,
            "official": (p.get("official") or {}).get("error", "ok") if p.get("official") else None,
        },
        "tested": None,
    }
    for side in ("browser", "official"):
        if p.get(side):
            entry["tokens"][side] = p[side]["error"] or "ok"
            if p[side].get("needed"):
                entry["tokens"][side + "_needed_scope"] = p[side]["needed"]
    methods.append(entry)

json.dump(methods, open(f"{outdir}/methods.json", "w"), indent=1)

# Summary
by_area = collections.Counter(m["area"] for m in methods)
by_acc = collections.Counter(m["tokens"]["acceptance"] for m in methods)
pub_n = sum(m["public"] for m in methods)
in_bundle = sum(m["bundle"]["seen"] for m in methods)
skipped = collections.Counter(re.sub(r"[:(].*", "", (m["tokens"]["probe"] or "").replace("skipped (", "")).strip(" )")
                              for m in methods if m["tokens"]["probe"] != "called")
off_only = [m for m in methods if m["tokens"]["acceptance"] == "official only"]
neither = collections.Counter((m["tokens"]["browser"], m["tokens"]["official"]) for m in methods
                              if m["tokens"]["acceptance"] == "neither")
L = ["# slk method catalog summary", "",
     f"{len(methods)} methods: {in_bundle} referenced in the web-client bundle, {pub_n} in Slack's public Web API "
     f"list ({sum(1 for m in methods if m['public'] and not m['bundle']['seen'])} public methods the client never references; "
     f"{sum(1 for m in methods if not m['public'])} internal-only).", "",
     "Token acceptance comes from one probe per token on AI Uplift (see tools/probe.py for the safety rules): "
     "browser = xoxc session token + d cookie, official = the xoxp user token slack-pp-cli uses. "
     "A validation error (invalid_arguments, channel_not_found, ...) or a plan/role gate (access_denied, "
     "feature_disabled, not_allowed, ...) counts as accepted: the token type got through. Refused means "
     "not_allowed_token_type, invalid_auth, missing_scope or unknown_method. \"unknown method\" = the browser "
     "token got unknown_method (the official token answers not_allowed_token_type before checking the name).", "",
     "## By acceptance", "", "| acceptance | methods |", "|---|---|"]
for k, v in by_acc.most_common():
    L.append(f"| {k} | {v} |")
L += ["", "Not probed (skipped, by reason): " + ", ".join(f"{k} {v}" for k, v in skipped.most_common()) + ".", ""]
if neither:
    L += ["Errors behind \"neither\" (browser, official):", ""]
    for (b, o), v in neither.most_common():
        L.append(f"- {b} / {o}: {v}")
    L.append("")
L += ["## By area", "", "| area | methods | public | both | browser only | official only | neither or unknown method | not probed |",
      "|---|---|---|---|---|---|---|---|"]
for a, v in sorted(by_area.items(), key=lambda kv: (-kv[1], kv[0])):
    ms = [m for m in methods if m["area"] == a]
    c = collections.Counter(m["tokens"]["acceptance"] for m in ms)
    L.append(f"| {a} | {v} | {sum(m['public'] for m in ms)} | {c['both']} | {c['browser only']} | "
             f"{c['official only']} | {c['neither'] + c['unknown method']} | {c['not probed']} |")
L += ["", "## Accepted only by the official token", ""]
for m in off_only:
    L.append(f"- `{m['name']}`: browser {m['tokens']['browser']}" + (" (public)" if m["public"] else " (internal)"))
open(f"{outdir}/summary.md", "w").write("\n".join(L) + "\n")
print(len(methods), dict(by_acc))
