"""Extract every Slack API method name the web client knows, with the parameters seen at call sites.

Usage: python3 -I extract_methods.py BUNDLE_DIR OUT.json
BUNDLE_DIR holds the decompressed client chunks (data only: they are parsed, never executed).

Sources of method names:
  fetcher   createApiMethodFetcher("xFetcher", "a.b") (module pkj5), generated or hand-written
  method    {method:"a.b", ...} or {method:mod.CONST} objects passed to the API layer
  literal   any other string literal shaped like a method whose area is known from the above
Parameters come from the object literal passed to each fetcher or in `args:{...}`.
Generated fetchers camelCase-in by default, so their keys are converted to snake_case.
"""
import collections, json, os, re, sys

BUNDLE, OUT = sys.argv[1], sys.argv[2]
IDENT = r"[A-Za-z_$][\w$]*"
META_KEYS = {"abortSignal", "expectedErrors", "reason", "timeout", "token", "_x_reason", "_x_mode",
             "_x_sonic", "_x_app_name", "computeToken"}
METHOD_RE = re.compile(r"^[a-z][a-zA-Z0-9]*(?:\.[a-zA-Z][a-zA-Z0-9_]*)+$")
MOD_HDR = re.compile(r'(?:(?<=[{,])|^)("(?:[^"\\]|\\.){1,8}"|[\w$+/=-]{1,8}):\s*\(?function\s*\((\w*)(?:,(\w*))?(?:,(\w*))?\)\{')


def snake(k):
    return re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", k).lower()


def balanced(s, i):
    """s[i] is '{' -> return end index (exclusive) of the balanced block, skipping strings."""
    depth, j, n = 0, i, len(s)
    while j < n:
        c = s[j]
        if c in "\"'`":
            q, j = c, j + 1
            while j < n and s[j] != q:
                j += 2 if s[j] == "\\" else 1
        elif c in "{[(":
            depth += 1
        elif c in "}])":
            depth -= 1
            if depth == 0:
                return j + 1
        j += 1
        if j - i > 20000:
            return None
    return None


def top_keys(obj):
    """Top-level keys of an object literal source '{...}'. Returns (keys, has_spread, subobjects)."""
    keys, spread, sub = [], False, {}
    body, j, depth, start = obj[1:-1], 0, 0, 0
    parts = []
    while j < len(body):
        c = body[j]
        if c in "\"'`":
            q, j = c, j + 1
            while j < len(body) and body[j] != q:
                j += 2 if body[j] == "\\" else 1
        elif c in "{[(":
            depth += 1
        elif c in "}])":
            depth -= 1
        elif c == "," and depth == 0:
            parts.append(body[start:j]); start = j + 1
        j += 1
    parts.append(body[start:])
    for p in parts:
        p = p.strip()
        if not p:
            continue
        if p.startswith("..."):
            spread = True; continue
        m = re.match(r'^(?:"([^"]+)"|(' + IDENT + r'))\s*(:|$|\()', p)
        if m:
            k = m.group(1) or m.group(2)
            keys.append(k)
            rest = p[m.end():].lstrip()
            if m.group(3) == ":" and rest.startswith("{"):
                sub[k] = rest
    return keys, spread, sub


def modules(src):
    hdrs = list(MOD_HDR.finditer(src))
    for a, b in zip(hdrs, hdrs[1:] + [None]):
        yield a.group(1).strip('"'), a.group(4) or a.group(3) or "n", src[a.start(): b.start() if b else len(src)]


files = sorted(f for f in os.listdir(BUNDLE) if f.endswith(".js"))
mods = {}  # module id -> (require name, source, file)
for f in files:
    src = open(os.path.join(BUNDLE, f), encoding="utf-8", errors="replace").read()
    for mid, req, body in modules(src):
        mods.setdefault(mid, (req, body, f))

methods = collections.defaultdict(lambda: {"sources": set(), "files": set(), "params": collections.Counter(),
                                           "calls": 0, "calls_with_params": 0, "fetchers": set(), "opts": set(),
                                           "spread": False, "hints": collections.Counter()})
exports = {}  # (module id, export key) -> ("fetcher"|"const", method)

FETCH = re.compile(r"(?:(" + IDENT + r")\s*=\s*)?\(0,\s*(?:" + IDENT + r'\("pkj5"\)|' + IDENT + r')\.r\)\("(\w+)",\s*("[^"]+"|' + IDENT + r")(?:,(\{[^}]*\}))?\)")
EXPORT = re.compile(r"\.d\(\w+,\{[^}]*\},\{([^}]*)\}\)|\.d\(\w+,\{([^}]*)\}\)")


def strconsts(body):
    return dict(re.findall(r"(?:let|const|var|,)\s*(" + IDENT + r')="([^"\\]+)"', body))


local_fetchers = {}  # module id -> {var: method}
for mid, (req, body, f) in mods.items():
    if "Fetcher" not in body and "method:" not in body:
        continue
    consts = strconsts(body)
    lf = {}
    for m in FETCH.finditer(body):
        var, fname, marg, opts = m.groups()
        meth = marg.strip('"') if marg.startswith('"') else consts.get(marg)
        if not meth or not METHOD_RE.match(meth):
            continue
        e = methods[meth]
        e["sources"].add("fetcher"); e["files"].add(f); e["fetchers"].add(fname)
        if opts:
            e["opts"].add(opts)
        if var:
            lf[var] = meth
    local_fetchers[mid] = lf
    for m in EXPORT.finditer(body):
        for pair in (m.group(1) or m.group(2) or "").split(","):
            if ":" not in pair:
                continue
            k, v = pair.split(":", 1)
            v = v.strip()
            v = v[4:] if v.startswith("()=>") else v
            if v in lf:
                exports[(mid, k.strip())] = ("fetcher", lf[v])
            elif v in consts and METHOD_RE.match(consts[v]) and consts[v] in methods:
                exports[(mid, k.strip())] = ("const", consts[v])

camel_off = {m for m, e in methods.items() if any("camelCaseInput:!1" in o for o in e["opts"])}


HINT = re.compile(r'\(0,\s*[\w$]+\.[\w$]+\)\("([A-Z][^"]{6,90})",\s*(?:async)?')


def hint(body, pos):
    """Description string of the nearest enclosing thunk/fetcher, e.g. ("Fetch AI message history", async ...)."""
    hs = list(HINT.finditer(body, max(0, pos - 1500), pos))
    return hs[-1].group(1) if hs else None


def record(meth, objsrc, f, camel, body=None, pos=None):
    e = methods[meth]
    if body is not None:
        h = hint(body, pos)
        if h:
            e["hints"][h] += 1
    e["calls"] += 1
    keys, spread, _ = top_keys(objsrc)
    keys = [k for k in keys if k not in META_KEYS]
    if spread:
        e["spread"] = True
    if keys:
        e["calls_with_params"] += 1
    for k in set(snake(k) if camel else k for k in keys):
        e["params"][k] += 1


# Call sites
for mid, (req, body, f) in mods.items():
    imports = dict((v, m) for v, m in re.findall(r"(" + IDENT + r")=" + re.escape(req) + r'\("([^"]+)"\)', body))
    # (0,V.KEY)({...}) and (0,r("MOD").KEY)({...})
    for m in re.finditer(r"\(0,\s*(?:(" + IDENT + r')|' + IDENT + r'\("([^"]+)"\))\.(' + IDENT + r")\)\(\{", body):
        modid = m.group(2) or imports.get(m.group(1))
        ex = exports.get((modid, m.group(3)))
        if not ex or ex[0] != "fetcher":
            continue
        end = balanced(body, m.end() - 1)
        if end:
            record(ex[1], body[m.end() - 1:end], f, ex[1] not in camel_off, body, m.start())
    # local fetcher vars: V({...}) / (0,V)({...})
    for var, meth in local_fetchers.get(mid, {}).items():
        for m in re.finditer(r"(?:\(0,\s*" + re.escape(var) + r"\)|(?<![\w$.])" + re.escape(var) + r")\(\{", body):
            end = balanced(body, m.end() - 1)
            if end:
                record(meth, body[m.end() - 1:end], f, meth not in camel_off, body, m.start())
    # {method:"a.b", args:{...}} / {method:V.KEY, ...}
    for m in re.finditer(r'method:\s*(?:"([^"]+)"|(' + IDENT + r")\.(" + IDENT + r"))", body):
        if m.group(1):
            meth = m.group(1)
        else:
            ex = exports.get((imports.get(m.group(2)), m.group(3)))
            meth = ex[1] if ex else None
        if not meth or not METHOD_RE.match(meth):
            continue
        # find opening brace of the enclosing object
        k = body.rfind("{", 0, m.start())
        if k < 0 or body[k + 1:m.start()].strip(" ,") and not re.fullmatch(r"[\w$:,\s.\"]*", body[k + 1:m.start()]):
            continue
        end = balanced(body, k)
        if not end:
            continue
        obj = body[k:end]
        keys, _, sub = top_keys(obj)
        if not ({"args", "apiUrl", "teamId", "token", "reason"} & set(keys)) and m.group(1) not in methods:
            continue  # e.g. logging {method:"x", error:...} for an unknown name
        e = methods[meth]
        e["sources"].add("method"); e["files"].add(f)
        if "args" in sub:
            ae = balanced(sub["args"], 0)
            if ae:
                record(meth, sub["args"][:ae], f, False, body, m.start())
        elif "origin" not in keys:
            others = [x for x in keys if x not in {"method", "apiUrl", "teamId", "token", "reason", "versionTs",
                                                   "versionUid", "abortSignal", "args", "timeout", "metric_version"}]
            if others:
                record(meth, "{" + ",".join(others) + "}", f, False)

# Plain literals with a known area
areas = {m.split(".")[0] for m in methods}
for mid, (req, body, f) in mods.items():
    for lit in re.findall(r'"([a-z][a-zA-Z0-9]*(?:\.[a-zA-Z][a-zA-Z0-9_]*)+)"', body):
        if lit in methods:
            methods[lit]["files"].add(f)
            continue
        a = lit.split(".")[0]
        if a in areas and METHOD_RE.match(lit) and not re.search(r"\.(js|ts|tsx|css|png|svg|json|com|net|io|html)$", lit):
            # require a method-ish neighbourhood: it appears alongside known methods in an array/list or as api arg
            e = methods[lit]
            e["sources"].add("literal"); e["files"].add(f)

out = []
for name, e in sorted(methods.items()):
    out.append({"name": name, "sources": sorted(e["sources"]), "fetchers": sorted(e["fetchers"]),
                "fetcher_options": sorted(e["opts"]), "files": sorted(e["files"]),
                "calls": e["calls"], "calls_with_params": e["calls_with_params"],
                "params": dict(e["params"].most_common()), "spread": e["spread"],
                "hints": [h for h, _ in e["hints"].most_common(3)]})
json.dump(out, open(OUT, "w"), indent=1)
c = collections.Counter(tuple(x["sources"]) for x in out)
print(len(out), "names;", dict(c))
