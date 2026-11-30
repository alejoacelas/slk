"""Merge bundle extraction and public docs into the probe inputs.

Usage: python3 -I prepare.py EXTRACT.json PUBLIC.json NAMES_OUT.json PARAMS_OUT.json
"""
import json, re, sys

extract = {x["name"]: x for x in json.load(open(sys.argv[1]))}
public = json.load(open(sys.argv[2]))

# Literal-only names that are not API methods (protobuf types, theme colour keys, debug helpers).
NOT_METHODS = [r"^google\.protobuf", r"^platform\.", r"^chat\.\w*(Background|Foreground|Border|Separator)$",
               r"\.length$", r"^team\.php$", r"^api\.(call|callExpedited|q|getFlannelHttpUrl|statusSite)$",
               r"^conversations\.mark\.cursor_out_of_date$", r"^blocks\.(length|other|repeat|statement|tell)$",
               r"^today\.latency$", r"^contacts\.csv$", r"^quip\.codes$"]


def junk(name):
    return any(re.search(p, name) for p in NOT_METHODS)


names = sorted({n for n, x in extract.items() if not (x["sources"] == ["literal"] and junk(n))} | set(public))
params = {}
for n in names:
    p = list((extract.get(n) or {}).get("params", {}))
    a = (public.get(n) or {}).get("args", {})
    params[n] = sorted(set(p) | set(a.get("required", [])) | set(a.get("optional", [])))
json.dump(names, open(sys.argv[3], "w"), indent=0)
json.dump(params, open(sys.argv[4], "w"), indent=0)
print(len(names), "names;", len([n for n in names if n in public]), "public;",
      len([n for n in names if n in extract]), "in bundle")
