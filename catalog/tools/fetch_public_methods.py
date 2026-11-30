"""Fetch Slack's public Web API method list and each method's one-line description.

Usage: python3 -I fetch_public_methods.py OUT.json
Source: docs.slack.dev sitemap (reference/methods/*) and each page's meta description.
"""
import concurrent.futures, html, json, re, sys, urllib.request

UA = {"User-Agent": "Mozilla/5.0"}
sm = urllib.request.urlopen(urllib.request.Request("https://docs.slack.dev/sitemap.xml", headers=UA)).read().decode()
names = sorted(set(re.findall(r"reference/methods/([a-zA-Z0-9._]+)</loc>", sm)))


def desc(name):
    try:
        page = urllib.request.urlopen(urllib.request.Request(
            f"https://docs.slack.dev/reference/methods/{name}/", headers=UA), timeout=30).read().decode("utf-8", "replace")
    except Exception as e:
        return name, None, []
    m = re.search(r'<meta[^>]*name=description content="([^"]*)"', page)
    req = page.split("Required arguments", 1)[1].split("Optional arguments", 1)[0] if "Required arguments" in page else ""
    opt = page.split("Optional arguments", 1)[1].split("<h2", 1)[0] if "Optional arguments" in page else ""
    pat = r"reference-name><strong><code>([A-Za-z0-9_.]+)</code>"
    args = {"required": re.findall(pat, req), "optional": re.findall(pat, opt)}
    return name, html.unescape(m.group(1)) if m else None, args


with concurrent.futures.ThreadPoolExecutor(8) as ex:
    out = {n: {"description": d, "args": a} for n, d, a in ex.map(desc, names)}
json.dump(out, open(sys.argv[1], "w"), indent=1, sort_keys=True)
print(len(out), "methods;", sum(1 for v in out.values() if v["description"]), "with descriptions")
