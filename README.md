<div align="center">

# 📄 paperfeed

**Your own daily feed of new papers, sorted and ranked by what *you* work on.**

Every morning it collects new papers from bioRxiv, medRxiv, journal RSS feeds and PubMed,
sorts them into your topic tabs, has Claude score each one 0–10 for relevance to your research,
and serves the result as a small, private website on your Mac.

<br>

<img src="docs/screenshot.png" alt="paperfeed: papers ranked and summarised by Claude, sorted into topic tabs" width="860">

</div>

---

## ✨ What you get

- **One page, every morning.** Preprints and journal papers in one place, newest and most relevant first.
- **Ranked for you.** Claude reads each title and abstract against a short description of your
  research and writes a score, a one-line TL;DR and a few words on why it matters.
- **Your topics as tabs.** Plus *Must read*, *For you*, *Watched PIs*, *Everything* and *Saved*.
- **Labs to watch.** Papers from PIs you follow get a badge, a ranking boost and a longer stay.
- **Fast to skim.** Search with <kbd>/</kbd>, filter by journal, save (☆) or hide papers.
- **Private.** It runs on your own machine and the website is reachable only from your Mac.
  Saves and hides stay in your browser.
- **No API key.** Scoring goes through your existing Claude Code login.

## 🚀 Quick start

> **Requirements:** macOS · Python 3.9+ · [Claude Code](https://claude.com/claude-code), for scoring (optional, but it's what makes the ranking good)

**1. Get your own copy.** Click **Use this template → Create a new repository** at the top of this
page, and make it **private**. Your feed backs itself up there every day. Then clone it:

```bash
git clone https://github.com/<you>/<your-repo>.git paperfeed
cd paperfeed
```

<sub>Prefer no GitHub? `git clone https://github.com/sydneysbec/paperfeed-template.git paperfeed` works too. The daily backup step just skips itself.</sub>

**2. Tell it what you care about.** Edit these two files (see [Configure](#️-configure) below):

```text
config/profile.md     a few sentences about your research
config/topics.yaml    your tabs and their keywords
```

**3. Run setup.**

```bash
./bin/setup.sh
```

This creates the Python environment, checks for Claude Code, installs two background jobs (a daily
update and the local website), and offers to fetch the past week of papers.

**4. Open <http://localhost:8787>.** That's it. New papers arrive every morning.

## ⚙️ Configure

Everything you'd want to change lives in `config/`. Edit a file and save it. The next build
re-sorts every paper it already has, so nothing needs re-fetching.

| File | What it controls |
|---|---|
| [`profile.md`](config/profile.md) | **What Claude scores against.** A few honest sentences on your research, your systems, and what makes a paper a must-read. This matters more than anything else here. |
| [`topics.yaml`](config/topics.yaml) | **Your tabs.** Each one has a name and keywords matched in titles and abstracts. Regular expressions and two-condition (`also:`) topics are supported. |
| [`people.yaml`](config/people.yaml) | **PIs to watch.** They get a badge, their own tab, a ranking boost, and 180 days on the site instead of 30. |
| [`sources.yaml`](config/sources.yaml) | **Where papers come from.** Journals, bioRxiv/medRxiv subjects, PubMed searches, the scoring model, and how long papers stay. |

<details>
<summary><b>Example topic</b></summary>

```yaml
topics:
  - name: CRISPR screens in immune cells
    keywords:            # any one of these…
      - CRISPR screens?
      - Perturb-seq
    also:                # …and any one of these
      - T cells?
      - macrophages?
```

</details>

<details>
<summary><b>Example profile</b></summary>

> I study how T cells are reprogrammed in chronic infection, using pooled CRISPR screens in
> primary human T cells and mouse models. Must-reads: new screening methods, or papers that name
> regulators of T cell exhaustion. I'm less interested in cell-line-only work and in clinical
> trial reports.

</details>

<details>
<summary><b>Getting started with a PI list</b></summary>

`bin/suggest_pis.py` drafts a watchlist from [OpenAlex](https://openalex.org) citation data. For
each of your topics it finds the most-cited recent papers and ranks their last authors.

```bash
.venv/bin/python bin/suggest_pis.py > /tmp/pis.yaml
```

Paste the people you want into `config/people.yaml`. It ranks by citations, which isn't a
judgement of who matters, so prune it freely.

</details>

## 🧠 How scoring works

Each new paper is sent to Claude (20 at a time) with your `profile.md`. Claude returns a score, a
TL;DR and a reason, and the site uses the score to rank papers and fill the *Must read* tab.

- Scoring uses **your Claude Code login** (`claude -p`) and counts against your Claude plan.
- Each paper is scored **once**. At most 400 are scored per build (`scoring.max_per_build`), so a big backlog clears over a few days.
- Claude gets **no tools, no MCP servers and no settings**, and runs from an empty temp folder. It sees only the instructions, your profile and the papers.
- The default model is `claude-haiku-5-5`. Change `scoring.model` in `sources.yaml` for sharper (but heavier) judgement.
- Without Claude Code, or with an empty profile, everything still works. Papers are just ordered by keyword match and date.

## 🔁 Daily automation

`setup.sh` installs two macOS launchd agents:

| Agent | What it does |
|---|---|
| `com.paperfeed.update` | Runs `bin/update.sh` every morning (07:15 by default): fetch → score → commit → push. If the Mac is asleep, it runs on the next wake. |
| `com.paperfeed.serve` | Serves the site on `127.0.0.1:8787` from login, restarting if it ever stops. |

Change the time or port by re-running setup: `./bin/setup.sh --time 06:30 --port 8800`.

## 🛠 Handy commands

```bash
./bin/update.sh                                       # update right now
tail -f ~/Library/Logs/paperfeed.log                  # see what the last update did

.venv/bin/python -m pipeline.build --days 14          # backfill two weeks
.venv/bin/python -m pipeline.build --no-score         # skip Claude this time
.venv/bin/python -m pipeline.build --only rss,biorxiv # just some sources

./bin/uninstall.sh                                    # remove the background jobs
```

## 🩺 Troubleshooting

| Symptom | Fix |
|---|---|
| Site says **"No papers yet"** | The first build hasn't run. Run `./bin/update.sh`, then reload. |
| Banner says **"Claude scoring is off"** | Fill in `config/profile.md`. Then check the log: you may need to run `claude` once to log in, or you've hit a usage limit (it resumes the next day). |
| **localhost:8787 doesn't load** | `launchctl kickstart -k gui/$UID/com.paperfeed.serve`, or re-run `./bin/setup.sh`. |
| A tab has **too many** papers | Tighten its keywords, or add an `also:` list so papers need two matches. |
| A tab has **too few** papers | Add keywords, bioRxiv subjects or journals in `sources.yaml`. |
| A watched PI's papers **aren't showing up** | Spell out the first name as it appears on papers (`Jennifer Doudna`, not `J. Doudna`). Matching is strict on purpose, to avoid false hits. To pull a lab's papers directly, add a `pubmed:` line. |

## 📁 What's inside

```text
config/      your settings (the only folder you need to touch)
pipeline/    fetch → tag → score → write site/data/papers.json
site/        the website: plain HTML, CSS and JavaScript, no build step
bin/         setup, update, uninstall, and the PI suggester
launchd/     templates for the background jobs
```

## 📜 License

[MIT](LICENSE). Use it, change it, share it.
