#!/usr/bin/env python3
"""Collects what is popular on GitHub: python3 popular.py mcp|skills  (needs curl and a signed in gh)

out/mcp.json     the official MCP registry: the servers whose repository has stars, most stars first
out/skills.json  repositories that really contain skills (SKILL.md), most stars first
out/trees.json   what is known about each of those repositories, so that only changed ones are read again
What out/ holds from the last run is used and compared with. A stopped run goes on where it was: pages are kept in .cache for a day.
"""
import hashlib, json, os, re, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, urlparse

ROOT = os.path.dirname(os.path.abspath(__file__))
KEEP, OUT = ROOT + "/.cache", ROOT + "/out"
os.makedirs(KEEP, exist_ok=True); os.makedirs(OUT, exist_ok=True)


def kept(name, make):
    path = f"{KEEP}/{name}.json"
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < 86400: return json.load(open(path))
    value = make()
    with open(path + ".new", "w") as f: json.dump(value, f)
    os.replace(path + ".new", path)
    return value


def run(*command, text=None):
    for wait in (2, 5, 15, 0):
        done = subprocess.run(command, input=text, capture_output=True, text=True)
        try:
            value = json.loads(done.stdout)
            if "data" in value or done.returncode == 0: return value
        except ValueError: pass
        time.sleep(wait)
    raise SystemExit(f"failed: {command[:4]} {done.stderr[:300]} {done.stdout[:300]}")


# MARK: the registry, in parts that can be read side by side

MARKS = [""] + sorted(["ai.", "ai.h", "ai.s", "app.", "b", "co.", "com.", "com.d", "com.h", "com.n", "com.t", "d", "io.", "io.github.", "io.h", "j", "o", "s", "v"]
                      + ["io.github." + c for c in "ACEGJMPSVacdefghijklmnoprstuvwy"])


def part(index):
    first, last = MARKS[index], MARKS[index + 1] if index + 1 < len(MARKS) else None

    def read():
        found, cursor = [], first and first + ":"
        while True:
            url = "https://registry.modelcontextprotocol.io/v0.1/servers?version=latest&limit=100" + (f"&cursor={quote(cursor, safe='')}" if cursor else "")
            page = run("curl", "-sSf", "--max-time", "30", url)
            servers = [one["server"] for one in page["servers"]]
            names = [one["name"] for one in servers]
            assert names == sorted(names), "the registry no longer sorts by code point"
            found += [one for one in servers if last is None or one["name"] < last]
            cursor = page["metadata"].get("nextCursor")
            if not cursor or last is not None and names and names[-1] >= last: return found
    return kept(f"part{index}", read)


# MARK: GitHub

def github(query): return run("gh", "api", "graphql", "--input", "-", text=json.dumps({"query": query}))["data"]


def stars(names):
    """Looks a hundred repositories up at a time. The answer also follows repositories that moved."""
    chunks = [names[i:i + 100] for i in range(0, len(names), 100)]

    def look(chunk):
        return kept("stars_" + hashlib.sha1(" ".join(chunk).encode()).hexdigest()[:12], lambda: ask(chunk))

    def ask(chunk):
        parts = [f'r{i}: repository(owner: {json.dumps(n.split("/")[0])}, name: {json.dumps(n.split("/")[1])}) {{ ...R }}' for i, n in enumerate(chunk)]
        data = github("query { " + " ".join(parts) + " } fragment R on Repository { nameWithOwner stargazerCount isArchived homepageUrl "
                      "owner { ... on Organization { websiteUrl } ... on User { websiteUrl } } }")
        return {n: data[f"r{i}"] for i, n in enumerate(chunk) if data.get(f"r{i}")}
    found = {}
    with ThreadPoolExecutor(8) as pool:
        for i, one in enumerate(pool.map(look, chunks)):
            found |= one
            if i % 20 == 19: print(i + 1, "of", len(chunks), flush=True)
    return found


def repository(link):
    match = re.match(r"^(?:git\+)?https?://(?:www\.)?github\.com/([\w.-]+)/([\w.-]+)", link or "")
    return f"{match[1]}/{match[2].removesuffix('.git')}".lower() if match else None


def vouched(server, repo):
    """Anyone can write a famous repository into their entry. It counts only when both have the same owner."""
    space = server["name"].split("/")[0]
    if space.startswith("io.github."): return space[10:].lower() == repo["nameWithOwner"].split("/")[0].lower()
    domain = ".".join(reversed(space.split("."))).lower()
    main = ".".join(domain.split(".")[-2:])
    if main in ("co.uk", "com.au", "co.jp", "com.br", "co.in", "github.io", "vercel.app", "netlify.app", "pages.dev", "workers.dev"): main = domain
    hosts = [urlparse(link if "//" in link else "//" + link).hostname or "" for link in (repo["homepageUrl"], (repo["owner"] or {}).get("websiteUrl")) if link]
    return any(host == main or host.endswith("." + main) for host in hosts)


def works(one):
    """What an app can connect without more help"""
    return any(r.get("type") == "streamable-http" for r in one.get("remotes") or []) or any(p.get("registryType") in ("npm", "pypi") for p in one.get("packages") or [])


def mcp():
    with ThreadPoolExecutor(6) as pool: servers = {one["name"]: one for found in pool.map(part, range(len(MARKS))) for one in found}
    links = {name: repository((one.get("repository") or {}).get("url")) for name, one in servers.items()}
    def worth(name):   # a GitHub name that is not the owner of the repository is never vouched for
        space = name.split("/")[0]
        return links[name] and works(servers[name]) and (not space.startswith("io.github.") or space[10:].lower() == links[name].split("/")[0])
    names = sorted({links[name] for name in servers if worth(name)})
    print(len(servers), "servers,", len(names), "repositories", flush=True)
    about = stars(names)
    ranked = [(about[links[n]]["stargazerCount"], n) for n in servers if worth(n) and links[n] in about and not about[links[n]]["isArchived"] and vouched(servers[n], about[links[n]])]
    ranked.sort(key=lambda one: (-one[0], one[1]))
    return servers, ranked


# MARK: skills

TOPICS = ["agent-skills", "claude-skills", "claude-code-skills", "agent-skill", "claude-code-plugin", "codex-skills", "skills", "claude-skill"]
SEARCHES = [f"topic:{t} stars:>300" for t in TOPICS] + ["skills in:name stars:>300", "skill in:name stars:>300"]
SEEDS = ["anthropics/skills", "openai/skills", "obra/superpowers", "vercel-labs/agent-skills", "DietrichGebert/ponytail"]


def candidates():
    """Repository: when it last changed, most stars first"""
    def search(job):
        words, page = job
        return run("gh", "api", "-X", "GET", "search/repositories", "-f", f"q={words}", "-f", "sort=stars", "-f", "per_page=100", "-f", f"page={page}")["items"]
    with ThreadPoolExecutor(2) as pool: found = [one for part in pool.map(search, [(s, p) for s in SEARCHES for p in (1, 2, 3)]) for one in part]
    return {one["full_name"]: one["pushed_at"] for one in sorted(found, key=lambda one: -one["stargazers_count"])}


def skill_names(repo):
    """The skills meant for others: not the project's own in hidden folders, not tests, and each name once. None when GitHub did not answer."""
    done = subprocess.run(["gh", "api", f"repos/{repo}/git/trees/HEAD?recursive=1"], capture_output=True, text=True)
    if done.returncode: return [] if "HTTP 404" in done.stderr or "HTTP 409" in done.stderr else None
    tree = json.loads(done.stdout)
    paths = [one["path"] for one in tree["tree"] if one["type"] == "blob" and one["path"].split("/")[-1] == "SKILL.md"]
    skip = {"test", "tests", "fixtures", "node_modules", "examples", "templates", "template", "evals"}
    paths = [p for p in paths if not p.startswith(".") and not skip & set(p.lower().split("/")[:-1])]
    if tree.get("truncated"): return []   # the app cannot read a tree this large either
    return sorted({p.split("/")[-2] if "/" in p else repo.split("/")[1] for p in paths})


def skills():
    names = kept("candidates", candidates)
    trees = last("trees") or {}
    # GitHub lets a job ask 1000 times an hour. What does not fit is read the next day.
    due = [n for n in [*names, *(s for s in SEEDS if s not in names)] if n not in trees or names.get(n, trees[n]["at"]) != trees[n]["at"]][:800]
    print(len(names), "repositories,", len(due), "new or changed", flush=True)
    with ThreadPoolExecutor(8) as pool:
        for name, found in zip(due, pool.map(skill_names, due)):
            if found is not None: trees[name] = {"at": names.get(name, ""), "skills": found}
    write("trees", trees)
    found = {n: one["skills"] for n, one in trees.items() if one["skills"]}

    def describe():
        out, keys = {}, list(found)
        for i in range(0, len(keys), 100):
            parts = [f'r{j}: repository(owner: {json.dumps(n.split("/")[0])}, name: {json.dumps(n.split("/")[1])}) {{ nameWithOwner stargazerCount isArchived description licenseInfo {{ spdxId }} }}' for j, n in enumerate(keys[i:i + 100])]
            data = github("query { " + " ".join(parts) + " }")
            out |= {n: data[f"r{j}"] for j, n in enumerate(keys[i:i + 100]) if data.get(f"r{j}")}
        return out
    about = describe()
    best = {a["nameWithOwner"]: (n, a) for n, a in about.items() if not a["isArchived"]}   # once, also when it was renamed
    return sorted(({"repo": a["nameWithOwner"], "stars": a["stargazerCount"], "detail": (a["description"] or "")[:200], "skills": found[n]}
                   for n, a in best.values()), key=lambda one: (-one["stars"], one["repo"]))


# The services in MCPRecipe.popular that have a public repository of their own
KNOWN = {"https://mcp.notion.com/mcp": "makenotion/notion-mcp-server", "https://api.githubcopilot.com/mcp/": "github/github-mcp-server",
         "https://mcp.atlassian.com/v2/mcp": "atlassian/atlassian-mcp-server", "https://ai.todoist.net/mcp": "todoist/todoist-mcp",
         "https://mcp.monday.com/mcp": "mondaycom/mcp", "https://mcp.miro.com/": "miroapp/miro-ai", "https://mcp.supabase.com/mcp": "supabase/mcp",
         "https://mcp.sentry.dev/mcp": "getsentry/sentry-mcp", "https://mcp.stripe.com": "stripe/ai", "https://mcp.context7.com/mcp": "upstash/context7",
         "https://learn.microsoft.com/api/mcp": "MicrosoftDocs/mcp", "playwright": "microsoft/playwright-mcp"}


def last(name):
    path = f"{OUT}/{name}.json"
    return json.load(open(path)) if os.path.exists(path) else None


def write(name, value):
    old = last(name)
    size = lambda one: one["total"] + 10 * len(one["stars"]) if name == "mcp" else len(one)
    if old and size(value) < 0.8 * size(old): raise SystemExit(f"{name} shrank from {size(old)} to {size(value)}, the last list is kept")
    with open(f"{OUT}/{name}.json", "w") as f: json.dump(value, f, ensure_ascii=False, separators=(",", ":"))
    print(name, os.path.getsize(f"{OUT}/{name}.json") // 1024, "KB")


if __name__ == "__main__":
    if sys.argv[1] == "skills":
        found = skills()
        assert len(found) > 500
        write("skills", found)
        print(len(found), "with skills")
    if sys.argv[1] == "mcp":
        servers, ranked = mcp()
        assert len(servers) > 50000 and len(ranked) > 5000
        usable = {"name", "title", "description", "repository", "websiteUrl", "remotes", "packages", "version"}
        top = [{k: v for k, v in servers[n].items() if k in usable} for _, n in ranked][:2000]
        known = stars(list(KNOWN.values()))
        write("mcp", {"total": len(servers), "known": {k: known[v]["stargazerCount"] for k, v in KNOWN.items() if v in known},
                      "stars": {n: c for c, n in ranked if c >= 3}, "top": top})
        print(len(ranked), "with a repository of their own")
        for count, name in ranked[:60]: print(count, name, servers[name].get("title"))
