"""Daily build: fetch -> dedupe -> tag -> merge with the previous build -> score -> write JSON.

    python -m pipeline.build                 # last 3 days, merged with site/data/papers.json
    python -m pipeline.build --days 30       # backfill
    python -m pipeline.build --only rss      # just some sources: rss, biorxiv, medrxiv, pubmed, pis
    python -m pipeline.build --no-score      # skip Claude
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

from . import score, sources

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"
DATA = ROOT / "site" / "data"
OUT = DATA / "papers.json"


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def load_yaml(name: str) -> dict:
    return yaml.safe_load((CONFIG / name).read_text()) or {}


# ---------- identity ----------

def norm_title(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", t.lower())[:120]


def paper_id(p: dict) -> str:
    if p.get("doi"):
        return "doi:" + p["doi"]
    if p.get("pmid"):
        return "pmid:" + p["pmid"]
    return "t:" + hashlib.sha1(norm_title(p["title"]).encode()).hexdigest()[:16]


# ---------- tagging ----------

def _any_of(words) -> re.Pattern | None:
    words = [w for w in (words or []) if str(w).strip()]
    if not words:
        return None
    return re.compile(r"\b(?:" + "|".join(f"(?:{w})" for w in words) + r")\b", re.I)


def compile_topics(cfg: dict) -> list[tuple[str, list[re.Pattern]]]:
    """Each topic is a list of patterns that must all match: `keywords`, plus `also` if given."""
    out = []
    for t in cfg.get("topics") or []:
        pats = [_any_of(t.get("keywords"))]
        if t.get("also") is not None:
            pats.append(_any_of(t.get("also")))
        if all(pats):
            out.append((t["name"], pats))
    return out


def tag(p: dict, topics) -> list[str]:
    text = f'{p["title"]} {p.get("abstract", "")}'
    return [name for name, pats in topics if all(pat.search(text) for pat in pats)]


def _norm(s: str) -> str:
    """Fold accents and the various unicode dashes/apostrophes, so 'Mérad' == 'Merad'."""
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z]", "", s.lower())


def _name_parts(name: str) -> tuple[str, str, str] | None:
    """'Luke A. Gilbert' -> ('gilbert', 'l', 'luke');  'X. Shawn Liu' -> ('liu', 'x', 'shawn').

    Returns (surname, first initial, first spelled-out given name or "")."""
    toks = [t for t in re.split(r"[\s.,]+", name.strip()) if t]
    if len(toks) < 2:
        return None
    surname = _norm(toks[-1])
    given = [_norm(t) for t in toks[:-1]]
    given = [g for g in given if g]
    if not surname or not given:
        return None
    full = next((g for g in given if len(g) > 1), "")
    return surname, given[0][0], full


def common_surnames(papers: list[dict]) -> set[str]:
    """Surnames frequent enough in this corpus that an initial alone means little.

    Measured from the papers themselves rather than a fixed list, so it tracks whatever
    literature the feed actually covers, and scales as the corpus grows.
    """
    counts: Counter[str] = Counter()
    for p in papers:
        for sur in {a[0] for a in (_name_parts(x) for x in p.get("authors", [])) if a}:
            counts[sur] += 1
    cutoff = max(3, round(len(papers) * 0.005))
    return {s for s, n in counts.items() if n >= cutoff}


def match_pis(p: dict, pis: list[dict], on_topic: bool, common: set[str]) -> list[str]:
    """Which watched PIs are on this paper's author list.

    Last name plus a first initial is far too loose — common surnames matched unrelated
    papers (a Treg immunologist "matched" a quantum photonics paper). So an initial-only
    author entry (bioRxiv gives "Wang, L.") is accepted only when the surname is uncommon
    *and* the paper already hits one of the user's topics; otherwise the given name has to
    be spelled out and match exactly. That trades recall for precision on purpose: a wrong
    hit is costly here, since it buys a big ranking boost and a 180-day stay in the feed.
    """
    authors = [a for a in (_name_parts(a) for a in p.get("authors", [])) if a]
    if not authors:
        return []
    out = []
    for pi in pis:
        want = _name_parts(pi["name"])
        if not want:
            continue
        w_sur, w_init, w_full = want
        for a_sur, a_init, a_full in authors:
            if a_sur != w_sur:
                continue
            if w_full and a_full:
                if w_full == a_full:
                    out.append(pi["name"])
                    break
            elif a_init == w_init and on_topic and w_sur not in common:
                out.append(pi["name"])
                break
    return out


# ---------- fetch ----------

def fetch_all(cfg: dict, people: list[dict], days: int, only: set[str] | None) -> list[dict]:
    want = lambda s: only is None or s in only  # noqa: E731
    jobs = []
    if want("biorxiv") and cfg.get("biorxiv_categories"):
        jobs.append(("bioRxiv", lambda: sources.fetch_rxiv("biorxiv", cfg["biorxiv_categories"], days)))
    if want("medrxiv") and cfg.get("medrxiv_categories"):
        jobs.append(("medRxiv", lambda: sources.fetch_rxiv("medrxiv", cfg["medrxiv_categories"], days)))
    if want("rss"):
        for j in cfg.get("journals") or []:
            def f(j=j):
                ps = sources.fetch_rss(j["name"], j["url"])
                for p in ps:
                    p["keep"] = j.get("keep_all", True)
                return ps
            jobs.append((j["name"], f))

    results: list[dict] = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(fn): name for name, fn in jobs}
        for fut, name in futs.items():
            try:
                ps = fut.result()
                log(f"  {name}: {len(ps)}")
                results += ps
            except Exception as e:  # one dead feed shouldn't sink the build
                log(f"  {name}: FAILED ({e})")

    # PubMed is rate limited, so run it serially
    if want("pubmed"):
        for q in cfg.get("pubmed_queries") or []:
            try:
                ps = sources.fetch_pubmed(q, days)
                for p in ps:
                    p["keep"] = True
                log(f"  PubMed {q!r}: {len(ps)}")
                results += ps
            except Exception as e:
                log(f"  PubMed {q!r}: FAILED ({e})")
    if want("pis"):
        # look further back for PIs, since they publish rarely
        pi_days = max(days, 30)
        for pi in people:
            if not pi.get("pubmed"):
                continue
            try:
                ps = sources.fetch_pubmed(pi["pubmed"], pi_days)
                for p in ps:
                    p["keep"] = True
                    p.setdefault("pis_direct", []).append(pi["name"])
                log(f"  PI {pi['name']}: {len(ps)}")
                results += ps
            except Exception as e:
                log(f"  PI {pi['name']}: FAILED ({e})")
    return results


# ---------- merge ----------

def merge(old: list[dict], new: list[dict], today: str) -> list[dict]:
    by_id: dict[str, dict] = {p["id"]: p for p in old}
    by_title = {norm_title(p["title"]): p["id"] for p in old}
    for p in new:
        pid = p["id"]
        if pid not in by_id:
            pid = by_title.get(norm_title(p["title"]), pid)
        if pid in by_id:
            cur = by_id[pid]
            # keep the first-seen date and any score; take a longer abstract if one turns up
            if len(p.get("abstract", "")) > len(cur.get("abstract", "")) + 50:
                cur["abstract"] = p["abstract"]
                cur.pop("score", None)  # re-score with the better abstract
                cur.pop("tldr", None)
                cur.pop("why", None)
            for k in ("authors", "pmid", "url"):
                if not cur.get(k) and p.get(k):
                    cur[k] = p[k]
            cur["pis_direct"] = sorted(set(cur.get("pis_direct", [])) | set(p.get("pis_direct", [])))
            cur["keep"] = cur.get("keep", False) or p.get("keep", False)
        else:
            p["first_seen"] = today
            by_id[pid] = p
            by_title[norm_title(p["title"])] = pid
    return list(by_id.values())


STUB = 200  # an abstract shorter than this is treated as a teaser
RETRY_DAYS = 14


def backfill_abstracts(papers: list[dict], today: str) -> None:
    """Journal RSS often has only a teaser. Fill those from PubMed, and drop items PubMed
    files as news/letters/errata. Retried each build for RETRY_DAYS."""
    cutoff = (dt.date.fromisoformat(today) - dt.timedelta(days=RETRY_DAYS)).isoformat()
    todo = [p for p in papers if p.get("source") == "rss" and p.get("doi")
            and len(p.get("abstract", "")) < STUB and not p.get("pubmed_checked_final")
            and p.get("first_seen", today) >= cutoff]
    if not todo:
        return
    log(f"looking up {len(todo)} teaser abstracts in PubMed...")
    try:
        found = sources.pubmed_by_doi([p["doi"] for p in todo])
    except Exception as e:
        log(f"  PubMed lookup failed ({e}); will retry next build")
        return
    filled = dropped = 0
    for p in todo:
        rec = found.get(p["doi"])
        if not rec:
            continue
        p["pmid"] = rec["pmid"]
        p["pubmed_checked_final"] = True
        if rec["bad"]:
            p["drop"] = True
            dropped += 1
        elif len(rec["abstract"]) > len(p.get("abstract", "")):
            p["abstract"] = rec["abstract"]
            for k in ("score", "tldr", "why"):
                p.pop(k, None)
            filled += 1
    log(f"  filled {filled}, dropped {dropped} non-research items, {len(todo) - len(found)} not in PubMed yet")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--only", help="comma list: rss,biorxiv,medrxiv,pubmed,pis")
    ap.add_argument("--no-score", action="store_true")
    args = ap.parse_args()

    cfg = load_yaml("sources.yaml")
    topics = compile_topics(load_yaml("topics.yaml"))
    people = load_yaml("people.yaml").get("people") or []
    today = dt.date.today().isoformat()

    old = json.loads(OUT.read_text())["papers"] if OUT.exists() else []
    log(f"previous build: {len(old)} papers")

    log("fetching...")
    only = set(args.only.split(",")) if args.only else None
    fetched = fetch_all(cfg, people, args.days, only)
    for p in fetched:
        p["id"] = paper_id(p)
    log(f"fetched {len(fetched)}")

    papers = merge(old, fetched, today)
    backfill_abstracts(papers, today)

    # re-tag everything (config may have changed), then decide what stays
    win = (dt.date.today() - dt.timedelta(days=cfg.get("window_days", 30))).isoformat()
    pi_win = (dt.date.today() - dt.timedelta(days=cfg.get("pi_window_days", 180))).isoformat()
    common = common_surnames(papers)
    log(f"{len(common)} surnames too common in this corpus to match on an initial alone")
    kept = []
    for p in papers:
        p["topics"] = tag(p, topics)
        p["pis"] = sorted(set(match_pis(p, people, bool(p["topics"]), common)) | set(p.get("pis_direct", [])))
        if p.get("drop") or not (p["topics"] or p["pis"] or p.get("keep")):
            continue
        # a journal teaser that never got a real abstract is usually a non-research item
        if (p.get("source") == "rss" and len(p.get("abstract", "")) < STUB
                and p.get("first_seen", today) < (dt.date.today() - dt.timedelta(days=RETRY_DAYS)).isoformat()
                and not (p["topics"] or p["pis"])):
            continue
        seen = p.get("first_seen", today)
        if seen < (pi_win if p["pis"] else win):
            continue
        kept.append(p)
    log(f"kept {len(kept)} (of {len(papers)} after merge)")

    # score whatever hasn't been scored yet, newest first
    profile = score.profile_text(CONFIG / "profile.md")
    sc = cfg.get("scoring") or {}
    todo = sorted((p for p in kept if "score" not in p), key=lambda p: p["date"], reverse=True)
    if args.no_score:
        log("scoring skipped (--no-score)")
    elif not profile:
        log("scoring skipped: write config/profile.md first")
    elif not score.find_claude():
        log("scoring skipped: Claude Code CLI (`claude`) not found")
    elif not todo:
        log("nothing new to score")
    else:
        todo = todo[: sc.get("max_per_build", 400)]
        log(f"scoring {len(todo)} papers with {sc.get('model', 'claude-opus-5-5')}...")
        results = score.score_papers(todo, profile, sc.get("model", "claude-opus-5-5"))
        for p in kept:
            if p["id"] in results:
                p.update(results[p["id"]])

    kept.sort(key=lambda p: (p["date"], p.get("score", -1)), reverse=True)
    DATA.mkdir(parents=True, exist_ok=True)
    meta = {
        "built": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"),
        "topics": [name for name, _ in topics],
        "pis": [pi["name"] for pi in people],
        "must_read": sc.get("must_read", 7),
    }
    OUT.write_text(json.dumps({"meta": meta, "papers": kept}, ensure_ascii=False, separators=(",", ":")))
    log(f"wrote {OUT.relative_to(ROOT)}: {len(kept)} papers")


if __name__ == "__main__":
    main()
