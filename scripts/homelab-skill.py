#!/usr/bin/env python3
"""Regenerate the page list in deploy/shared/homelab-docs/SKILL.md.

Reads the docs of the three hgd1 repos from GitHub (public, no token) and
replaces everything after "## Pages" with one link per page, raw markdown.

  python3 scripts/homelab-skill.py
"""
import json
import pathlib
import re
import urllib.request
from datetime import date

SKILL = pathlib.Path(__file__).resolve().parent.parent / "deploy/shared/homelab-docs/SKILL.md"
REPOS = [
    ("nix-hgd1-cluster", "Cluster", "The three NixOS hosts hgd1-hv01..03, Ceph, S3 (s3.lan.buunk.org), the microVMs, the k3s nodes, monitoring (mon.lan.buunk.org), remote access over Cloudflare WARP, the Platform API (clusterd, api.lan.buunk.org) and the labctl CLI."),
    ("hgd1-k8s", "Kubernetes", "What runs on k3s: Flux GitOps, public access (tunnel hgd1-apps), internal apps over WARP (tunnel hgd1-internal), Postgres (CloudNativePG), Keycloak (auth.buunk.org), monitoring of pods, and how an app gets onto the cluster; plus the list of hosted applications."),
    ("hgd1-network", "Network", "The OPNsense router hgd1-fw01, the Aruba switch hgd1-sw01, the VLANs (10 mgmt, 20 infra, 30 storage, 40 k8s, 100 users), the firewall between them, DNS (Unbound) and NTP."),
]
ORDER = ["index", "get-started", "concepts", "how-to", "operate", "reference"]


def get(url):
    request = urllib.request.Request(url, headers={"User-Agent": "hgd1-hermes"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode()


def sort_key(path):
    section = path.split("/")[0].removesuffix(".md")
    return (ORDER.index(section) if section in ORDER else len(ORDER), not path.endswith("index.md"), path)


def section(repo, name, what):
    raw = f"https://raw.githubusercontent.com/jurrebuunk/{repo}/main/docs"
    tree = json.loads(get(f"https://api.github.com/repos/jurrebuunk/{repo}/git/trees/main?recursive=1"))["tree"]
    paths = sorted((t["path"].removeprefix("docs/") for t in tree
                    if t["path"].startswith("docs/") and t["path"].endswith(".md")), key=sort_key)
    lines = [f"### {name}: `{repo}`", "", what, "",
             f"Site: https://jurrebuunk.github.io/{repo}/ · pages list: https://jurrebuunk.github.io/{repo}/sitemap.xml", ""]
    for path in paths:
        title = re.search(r"^# (.+)$", get(f"{raw}/{path}"), re.M)
        lines.append(f"- [{title.group(1).strip() if title else path}]({raw}/{path}) `{path}`")
    return "\n".join(lines) + "\n"


def main():
    text = SKILL.read_text()
    head = text.split("## Pages\n", 1)[0]
    head = re.sub(r"The list below is from \d{4}-\d{2}-\d{2}", f"The list below is from {date.today()}", head)
    SKILL.write_text(head + "## Pages\n\n" + "\n".join(section(*repo) for repo in REPOS))
    print(f"wrote {SKILL}")


if __name__ == "__main__":
    main()
