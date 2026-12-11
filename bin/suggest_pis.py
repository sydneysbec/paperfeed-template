#!/usr/bin/env python3
"""Suggest a PI watchlist from OpenAlex citation data.

For each topic in config/topics.yaml it pulls the most-cited papers since START, takes the
*last* author of each (the PI, in most of biology), and ranks people by how much cited work
they have in the pool. Prints a people.yaml block to paste into config/people.yaml.

    .venv/bin/python bin/suggest_pis.py > /tmp/pis.yaml
    .venv/bin/python bin/suggest_pis.py --per-field 20 --total 60 > /tmp/pis.yaml

Searches come from each topic's `pi_search:` list. A topic without one falls back to its
plain keywords (ones that aren't regular expressions).

Caveats worth knowing before trusting the output:
  * Citations favour senior and long-established people, and a big field out-cites a small one.
    This is "most cited lately", not a considered judgement of who matters.
  * Last author is a proxy for PI. Consortium papers and some journals break it.
  * OpenAlex merges and splits author identities imperfectly.
Treat it as a draft to prune, not a verdict.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path

import yaml

API = "https://api.openalex.org/works"
START = "2021-01-01"

ROOT = Path(__file__).resolve().parent.parent
_REGEX = re.compile(r"[\\()\[\]?*+|{}^$]")


def load_fields() -> dict[str, list[str]]:
    """{topic name: [search phrases]} from config/topics.yaml. Grouped by topic so each one
    gets representation instead of the largest field swamping the list."""
    cfg = yaml.safe_load((ROOT / "config" / "topics.yaml").read_text()) or {}
    fields = {}
    for t in cfg.get("topics") or []:
        qs = [str(q) for q in t.get("pi_search") or []]
        if not qs:
            qs = [str(k) for k in t.get("keywords") or [] if not _REGEX.search(str(k))][:5]
        if qs:
            fields[t["name"]] = qs
    return fields


def fetch(query: str, pages: int) -> list[dict]:
    out = []
    for page in range(1, pages + 1):
        params = {
            "filter": f"from_publication_date:{START},title_and_abstract.search:{query},type:article",
            "sort": "cited_by_count:desc",
            "per-page": "200",
            "page": str(page),
            "select": "id,title,publication_year,cited_by_count,authorships",
        }
        url = API + "?" + urllib.parse.urlencode(params)
        # No mailto: that would send a contact address to a third party.
        req = urllib.request.Request(url, headers={"User-Agent": "paperfeed-pi-suggester/1.0"})
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    out += json.load(r).get("results", [])
                break
            except Exception as e:
                if attempt == 3:
                    print(f"  ! {query!r} page {page} failed: {e}", file=sys.stderr)
                else:
                    time.sleep(3 * (attempt + 1))
        time.sleep(0.6)
    return out


def last_author(work: dict) -> dict | None:
    for a in work.get("authorships", []):
        if a.get("author_position") == "last":
            return a
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-field", type=int, default=45, help="top PIs to take from each field")
    ap.add_argument("--total", type=int, default=150)
    ap.add_argument("--pages", type=int, default=2, help="200 works per page, per query")
    ap.add_argument("--cache", default="/tmp/paperfeed_pis.json",
                    help="raw per-field tallies, so re-ranking doesn't re-query OpenAlex")
    ap.add_argument("--refresh", action="store_true", help="ignore the cache and re-query")
    args = ap.parse_args()

    cache = Path(args.cache)
    fields = load_fields()
    if not fields:
        sys.exit("No topics with keywords or pi_search found in config/topics.yaml.")
    if cache.exists() and not args.refresh and set(json.loads(cache.read_text())) == set(fields):
        tallies = json.loads(cache.read_text())
        print(f"using cached OpenAlex data from {cache} (--refresh to re-query)", file=sys.stderr)
    else:
        tallies = harvest(fields, args.pages)
        cache.write_text(json.dumps(tallies))
        print(f"cached raw data to {cache}", file=sys.stderr)

    print_yaml(rank(tallies, args.per_field, args.total))


def harvest(fields: dict[str, list[str]], pages: int) -> dict[str, dict]:
    tallies: dict[str, dict] = {}
    for field, queries in fields.items():
        print(f"== {field}", file=sys.stderr)
        people: dict[str, dict] = defaultdict(
            lambda: {"cites": 0, "papers": 0, "name": "", "inst": "", "recent": 0})
        for q in queries:
            works = fetch(q, pages)
            print(f"   {q!r}: {len(works)} works", file=sys.stderr)
            for w in works:
                a = last_author(w)
                if not a or not a.get("author"):
                    continue
                aid = a["author"]["id"]
                rec = people[aid]
                rec["name"] = a["author"]["display_name"]
                rec["cites"] += w.get("cited_by_count", 0)
                rec["papers"] += 1
                rec["recent"] = max(rec["recent"], w.get("publication_year") or 0)
                insts = a.get("institutions") or []
                if insts and not rec["inst"]:
                    rec["inst"] = insts[0].get("display_name", "")

        tallies[field] = {k: v for k, v in people.items()}
    return tallies


def plausible(r: dict, n_fields: int) -> bool:
    """Drop OpenAlex identity merges and one-hit wonders."""
    if r["papers"] < 2 or r["recent"] < 2023:
        return False
    if "," in r["name"]:                       # "Brito, Miguel" — malformed record
        return False
    if n_fields >= 3 and r["papers"] > 10:     # one "person" leading many fields at once
        return False
    return True


def rank(tallies: dict[str, dict], per_field: int, total: int) -> list[dict]:
    n_fields: dict[str, int] = defaultdict(int)
    for people in tallies.values():
        for aid in people:
            n_fields[aid] += 1

    # Rank inside each field, then take from the fields round-robin, so a big field
    # can't crowd out a small one.
    queues = []
    for field, people in tallies.items():
        ranked = sorted((r | {"id": k, "fields": {field}} for k, r in people.items()
                         if plausible(r, n_fields[k])),
                        key=lambda r: (r["cites"], r["papers"]), reverse=True)[:per_field]
        queues.append(ranked)

    picked: dict[str, dict] = {}
    for i in range(max((len(q) for q in queues), default=0)):
        for q in queues:
            if i >= len(q) or len(picked) >= total:
                continue
            r = q[i]
            if r["id"] in picked:
                picked[r["id"]]["fields"] |= r["fields"]
            else:
                picked[r["id"]] = dict(r)
        if len(picked) >= total:
            break
    return sorted(picked.values(), key=lambda r: r["cites"], reverse=True)


def print_yaml(final: list[dict]) -> None:
    print(f"\n{len(final)} people\n", file=sys.stderr)
    print("# Generated by bin/suggest_pis.py from OpenAlex, most-cited last authors since " + START + ".")
    print("# A ranking by citations, not a considered judgement — prune it.")
    print("# No `pubmed:` line means: tag and boost this person's papers when they turn up in the")
    print("# normal feed, but don't pull their back catalogue. Add `pubmed: Lastname AB[au]` to a")
    print("# few you never want to miss and the build will fetch them directly.")
    print("\npeople:")
    for r in final:
        fields = ", ".join(sorted(r["fields"]))
        inst = f" — {r['inst']}" if r["inst"] else ""
        print(f"  # {r['cites']:>6,} cites · {r['papers']:>2} papers · {fields}{inst}")
        print(f"  - name: {r['name']}")


if __name__ == "__main__":
    main()
