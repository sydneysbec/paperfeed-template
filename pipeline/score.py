"""Claude reads each paper's title + abstract against config/profile.md and returns
a 0-10 relevance score, a one-line TL;DR, and a few words on why it matters (or doesn't).

Papers are sent 20 to a request so the profile text is shared across them.

Scoring runs through the Claude Code CLI (`claude -p`) on the user's own Claude Code login,
so no API key is needed and usage counts against their Claude plan. The CLI gets no tools,
no MCP servers and no settings, and runs from an empty temp dir so it can't pick up a
CLAUDE.md or project memory: it only ever sees the prompt and the papers.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

CHUNK = 20
TIMEOUT = 300  # seconds per request

SCHEMA = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "score": {"type": "integer"},
                    "tldr": {"type": "string"},
                    "why": {"type": "string"},
                },
                "required": ["id", "score", "tldr", "why"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["results"],
    "additionalProperties": False,
}

INSTRUCTIONS = """You are screening new scientific papers for one researcher. Their description of \
what they work on and what they want to read is below.

<reader_profile>
{profile}
</reader_profile>

For each paper you are given, return:
- score: an integer 0-10 for how much this specific reader would want to read it.
  9-10: directly on their questions or methods; they would be annoyed to miss it.
  7-8: clearly relevant, worth reading this week.
  4-6: adjacent; worth a skim of the abstract.
  1-3: tangential.
  0: unrelated.
  Use the whole range. Most papers in a general feed should score low.
- tldr: one plain sentence (max ~30 words) saying what the paper found, not what it "explores".
- why: up to ~15 words on why it does or doesn't matter to this reader.

Judge only from the title and abstract you are given. If the abstract is missing or a stub, \
score from the title and say so in `why`. Return one result per paper, using the exact id given."""


def profile_text(path) -> str:
    """The profile with HTML comments stripped. Empty means the user hasn't written one."""
    raw = path.read_text() if path.exists() else ""
    return re.sub(r"<!--.*?-->", "", raw, flags=re.S).strip()


def _paper_block(p: dict) -> str:
    abstract = p.get("abstract") or "(no abstract available)"
    authors = p.get("authors") or []
    if len(authors) > 6:
        authors = authors[:3] + ["..."] + authors[-2:]
    return (f'<paper id="{p["id"]}">\nTitle: {p["title"]}\nJournal: {p.get("journal", "")}\n'
            f'Authors: {", ".join(authors)}\nAbstract: {abstract}\n</paper>')


def find_claude() -> str | None:
    """The CLI path. launchd's PATH is minimal, so also look where the installer puts it."""
    found = shutil.which("claude")
    if found:
        return found
    for c in (Path.home() / ".local/bin/claude", Path("/opt/homebrew/bin/claude"),
              Path("/usr/local/bin/claude")):
        if c.exists():
            return str(c)
    return None


def _ask(claude: str, system: str, prompt: str, model: str, cwd: str) -> dict:
    cmd = [claude, "-p", "--model", model, "--system-prompt", system,
           "--json-schema", json.dumps(SCHEMA), "--output-format", "json",
           "--tools", "", "--strict-mcp-config", "--setting-sources", "",
           "--no-session-persistence"]
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}  # use the login
    r = subprocess.run(cmd, input=prompt, capture_output=True, text=True,
                       timeout=TIMEOUT, cwd=cwd, env=env)
    try:
        return json.loads(r.stdout)
    except json.JSONDecodeError:
        msg = (r.stderr or r.stdout).strip().splitlines()
        return {"is_error": True, "result": msg[-1] if msg else f"exit {r.returncode}"}


# messages that mean "stop for today" rather than "skip this chunk"
_FATAL = re.compile(r"log ?in|logged|auth|credential|limit|quota|usage|401|403|429", re.I)


def score_papers(papers: list[dict], profile: str, model: str) -> dict[str, dict]:
    """Returns {paper_id: {"score", "tldr", "why"}}. Papers that fail are simply left out
    and get retried on the next build."""
    claude = find_claude()
    if not claude:
        print("  scoring: Claude Code CLI not found; install it or put `claude` on PATH",
              file=sys.stderr)
        return {}
    system = INSTRUCTIONS.format(profile=profile)
    out: dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix="paperfeed-score-") as cwd:
        for i in range(0, len(papers), CHUNK):
            n = i // CHUNK + 1
            chunk = papers[i:i + CHUNK]
            ids = {p["id"] for p in chunk}
            body = "\n\n".join(_paper_block(p) for p in chunk)
            try:
                resp = _ask(claude, system, f"Score these {len(chunk)} papers.\n\n{body}", model, cwd)
            except subprocess.TimeoutExpired:
                print(f"  scoring: chunk {n} timed out, skipping", file=sys.stderr)
                continue
            if resp.get("is_error") or resp.get("subtype") != "success":
                why = str(resp.get("result") or resp.get("subtype") or "unknown error")[:200]
                print(f"  scoring: chunk {n} failed: {why}", file=sys.stderr)
                if _FATAL.search(why) or resp.get("api_error_status") in (401, 403, 429):
                    print("  scoring: stopping for this build (run `claude` once to log in, "
                          "or wait for the usage limit to reset)", file=sys.stderr)
                    break
                continue
            results = (resp.get("structured_output") or {}).get("results")
            if not isinstance(results, list):
                print(f"  scoring: chunk {n} returned unreadable output", file=sys.stderr)
                continue
            for r in results:
                try:
                    if r["id"] in ids:
                        out[r["id"]] = {"score": max(0, min(10, int(r["score"]))),
                                        "tldr": str(r["tldr"]).strip(), "why": str(r["why"]).strip()}
                except (KeyError, TypeError, ValueError):
                    continue
            print(f"  scored {len(out)}/{len(papers)}", file=sys.stderr)
    return out
