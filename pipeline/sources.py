"""Fetchers. Each returns a list of paper dicts with the same fields:

    title, abstract, authors (list of "First Last" strings), journal, date (YYYY-MM-DD),
    doi (lowercase, may be ""), url, source
"""
from __future__ import annotations

import datetime as dt
import html
import re
import time
import xml.etree.ElementTree as ET

import feedparser
import requests

UA = {"User-Agent": "paperfeed/0.1 (personal paper reader)"}
TIMEOUT = 30

_tag_re = re.compile(r"<[^>]+>")
_doi_re = re.compile(r"10\.\d{4,9}/[^\s\"<>?#]+", re.I)


def clean(text: str | None) -> str:
    if not text:
        return ""
    text = html.unescape(_tag_re.sub(" ", text))
    return re.sub(r"\s+", " ", text).strip()


def find_doi(*fields: str | None) -> str:
    for f in fields:
        if f:
            m = _doi_re.search(f)
            if m:
                return m.group(0).rstrip(".").lower()
    return ""


def _get(url: str, **params) -> requests.Response:
    for attempt in range(3):
        try:
            r = requests.get(url, params=params or None, headers=UA, timeout=TIMEOUT)
            if r.status_code == 429 or r.status_code >= 500:
                raise requests.HTTPError(f"{r.status_code}")
            r.raise_for_status()
            return r
        except (requests.RequestException,) as e:
            if attempt == 2:
                raise
            time.sleep(3 * (attempt + 1))
    raise RuntimeError("unreachable")


# ---------- bioRxiv / medRxiv ----------

def _flip_biorxiv_name(name: str) -> str:
    # "Gilbert, L. A." -> "L. A. Gilbert"
    if "," in name:
        last, first = name.split(",", 1)
        return f"{first.strip()} {last.strip()}".strip()
    return name.strip()


def fetch_rxiv(server: str, categories: list[str], days: int) -> list[dict]:
    end = dt.date.today()
    start = end - dt.timedelta(days=days)
    out = []
    for cat in categories:
        cursor = 0
        while True:
            url = f"https://api.biorxiv.org/details/{server}/{start}/{end}/{cursor}"
            data = _get(url, category=cat).json()
            coll = data.get("collection", [])
            for p in coll:
                doi = p.get("doi", "").lower()
                out.append({
                    "title": clean(p.get("title")),
                    "abstract": clean(p.get("abstract")),
                    "authors": [_flip_biorxiv_name(a) for a in p.get("authors", "").split(";") if a.strip()],
                    "journal": "bioRxiv" if server == "biorxiv" else "medRxiv",
                    "date": p.get("date", ""),
                    "doi": doi,
                    "url": f"https://www.{server}.org/content/{doi}v{p.get('version', '1')}",
                    "source": server,
                    "category": p.get("category", cat),
                })
            msg = (data.get("messages") or [{}])[0]
            total = int(msg.get("total", 0) or 0)
            cursor += len(coll)
            if not coll or cursor >= total:
                break
    # bioRxiv lists each version separately; keep the latest
    latest: dict[str, dict] = {}
    for p in out:
        latest[p["doi"]] = p
    return list(latest.values())


# ---------- Journal RSS ----------

_skip_title = re.compile(
    r"^(author correction|correction|publisher correction|retraction|erratum|editorial expression"
    r"|in this issue|this week|news|research highlight|reply to|matters arising)", re.I)
# Nature/Science RSS summaries often start with a citation line, e.g.
# "Nature, Published online: 02 December 2026; doi:10.1038/..." or "Science, Volume 394, Issue ..."
_citation_prefix = re.compile(
    r"^[A-Z][\w &.-]+, (Published online: [^;]+; doi:\S+|Volume \d+, Issue [^,]+(, Page [\d-]+)?, \w+ \d{4}\.)\s*")


def fetch_rss(name: str, url: str) -> list[dict]:
    r = _get(url)
    feed = feedparser.parse(r.content)
    out = []
    for e in feed.entries:
        title = clean(e.get("title"))
        if not title or _skip_title.match(title):
            continue
        doi = find_doi(e.get("prism_doi"), e.get("dc_identifier"), e.get("id"), e.get("link"))
        if doi.startswith("10.1038/d41586"):  # Nature news & comment
            continue
        authors = [clean(a.get("name")) for a in e.get("authors", []) if a.get("name")]
        if len(authors) == 1 and "," in authors[0]:
            authors = [a.strip() for a in authors[0].split(",") if a.strip()]
        when = e.get("published_parsed") or e.get("updated_parsed")
        date = time.strftime("%Y-%m-%d", when) if when else dt.date.today().isoformat()
        out.append({
            "title": title,
            "abstract": _citation_prefix.sub("", clean(e.get("summary") or e.get("description"))),
            "authors": authors,
            "journal": name,
            "date": date,
            "doi": doi,
            "url": f"https://doi.org/{doi}" if doi else e.get("link", ""),
            "source": "rss",
        })
    return out


# ---------- PubMed ----------

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
_bad_types = {"Comment", "Editorial", "Erratum", "News", "Published Erratum",
              "Retraction of Publication", "Retracted Publication", "Letter"}


def pubmed_search(query: str, days: int, retmax: int = 200) -> list[str]:
    r = _get(f"{EUTILS}/esearch.fcgi", db="pubmed", term=query, reldate=days,
             datetype="edat", retmax=retmax, retmode="json")
    time.sleep(0.4)  # NCBI asks for <= 3 requests/s without a key
    return r.json()["esearchresult"]["idlist"]


def _text(el) -> str:
    return clean("".join(el.itertext())) if el is not None else ""


def pubmed_fetch(pmids: list[str], keep_bad: bool = False) -> list[dict]:
    """keep_bad=True returns news/letters/errata too, flagged with "bad": True."""
    out = []
    for i in range(0, len(pmids), 150):
        chunk = pmids[i:i + 150]
        r = _get(f"{EUTILS}/efetch.fcgi", db="pubmed", id=",".join(chunk), retmode="xml")
        time.sleep(0.4)
        root = ET.fromstring(r.content)
        for art in root.findall(".//PubmedArticle"):
            types = {_text(t) for t in art.findall(".//PublicationType")}
            bad = bool(types & _bad_types)
            if bad and not keep_bad:
                continue
            pmid = _text(art.find(".//MedlineCitation/PMID"))
            title = _text(art.find(".//ArticleTitle"))
            parts = []
            for a in art.findall(".//Abstract/AbstractText"):
                label = a.get("Label")
                parts.append(f"{label}: {_text(a)}" if label else _text(a))
            authors = []
            for a in art.findall(".//AuthorList/Author"):
                last, fore = _text(a.find("LastName")), _text(a.find("ForeName"))
                if last:
                    authors.append(f"{fore} {last}".strip())
                elif a.find("CollectiveName") is not None:
                    authors.append(_text(a.find("CollectiveName")))
            doi = ""
            for idel in art.findall(".//ArticleIdList/ArticleId"):
                if idel.get("IdType") == "doi":
                    doi = _text(idel).lower()
            if not doi:
                for loc in art.findall(".//ELocationID"):
                    if loc.get("EIdType") == "doi":
                        doi = _text(loc).lower()
            out.append({
                "title": title.rstrip("."),
                "abstract": " ".join(parts),
                "authors": authors,
                "journal": _text(art.find(".//Journal/Title")),
                "date": _pubmed_date(art),
                "doi": doi,
                "pmid": pmid,
                "url": f"https://doi.org/{doi}" if doi else f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                "source": "pubmed",
                "bad": bad,
            })
    return out


_months = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def _pubmed_date(art) -> str:
    for path in (".//ArticleDate", ".//JournalIssue/PubDate",
                 ".//PubMedPubDate[@PubStatus='entrez']"):
        d = art.find(path)
        if d is None:
            continue
        y = _text(d.find("Year"))
        if not y:
            continue
        m = _text(d.find("Month")) or "1"
        m = _months.get(m[:3].lower(), m) if not m.isdigit() else int(m)
        day = _text(d.find("Day")) or "1"
        try:
            return dt.date(int(y), int(m), int(day)).isoformat()
        except (ValueError, TypeError):
            continue
    return dt.date.today().isoformat()


def fetch_pubmed(query: str, days: int) -> list[dict]:
    ids = pubmed_search(query, days)
    return pubmed_fetch(ids) if ids else []


def pubmed_by_doi(dois: list[str]) -> dict[str, dict]:
    """Look papers up in PubMed by DOI. Returns {doi: record}; DOIs not indexed yet are absent."""
    out: dict[str, dict] = {}
    for i in range(0, len(dois), 50):
        chunk = dois[i:i + 50]
        term = " OR ".join(f'"{d}"[doi]' for d in chunk)
        r = _get(f"{EUTILS}/esearch.fcgi", db="pubmed", term=term, retmax=len(chunk) * 2,
                 retmode="json")
        time.sleep(0.4)
        ids = r.json()["esearchresult"]["idlist"]
        if ids:
            for rec in pubmed_fetch(ids, keep_bad=True):
                if rec["doi"] in chunk:
                    out[rec["doi"]] = rec
    return out
