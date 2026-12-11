// paperfeed front end. Reads data/papers.json; saves and hides live in this browser's localStorage.
"use strict";

const store = {
  get(k, d) { try { const v = localStorage.getItem("pf:" + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem("pf:" + k, JSON.stringify(v)); } catch { /* full or blocked */ } },
};

const PAGE = 60;
let META = {}, PAPERS = [], SCORED = false;
let saved = store.get("saved", {});          // id -> snapshot, so saves outlive the feed window
let hidden = new Set(store.get("hidden", []));
let tab = store.get("tab", "foryou");
let sort = store.get("sort", "best");
let journal = store.get("journal", "");      // "", a journal name, or "*pre" / "*pub"
let query = "";
let limit = PAGE;

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const DAY = 864e5;
const startOfToday = new Date(); startOfToday.setHours(0, 0, 0, 0);
const ageDays = (d) => d ? Math.max(0, (startOfToday - new Date(d + "T00:00:00")) / DAY) : 0;

function relDate(d) {
  const n = Math.round(ageDays(d));
  if (n <= 0) return "today";
  if (n === 1) return "yesterday";
  if (n < 7) return n + " days ago";
  if (n < 14) return "last week";
  if (n < 60) return Math.round(n / 7) + " weeks ago";
  return Math.round(n / 30) + " months ago";
}

const isPreprint = (p) => p.source === "biorxiv" || p.source === "medrxiv";
const matchedMine = (p) => (p.topics || []).length > 0 || (p.pis || []).length > 0;

function rank(p) {
  // Claude's score drives the order. Without scores, keyword matches and PIs lead instead.
  const base = typeof p.score === "number" ? p.score
    : (matchedMine(p) ? 6 : 3) + Math.min((p.topics || []).length - 1, 2) * 0.5;
  return base + ((p.pis || []).length ? 3 : 0) - ageDays(p.first_seen || p.date) * 0.07;
}

function tabList() {
  const t = [];
  if (SCORED) t.push({ id: "must", label: "Must read", f: (p) => p.score >= (META.must_read ?? 7) });
  t.push({ id: "foryou", label: "For you", f: matchedMine });
  for (const name of META.topics || []) t.push({ id: "topic:" + name, label: name, f: (p) => (p.topics || []).includes(name) });
  if ((META.pis || []).length) t.push({ id: "pis", label: "Watched PIs", f: (p) => (p.pis || []).length });
  t.push({ id: "all", label: "Everything", f: () => true });
  t.push({ id: "saved", label: "☆ Saved", special: "saved" });
  if (hidden.size) t.push({ id: "hidden", label: "Hidden", special: "hidden" });
  return t;
}

function matches(p, q) {
  const hay = [p.title, p.abstract, p.journal, (p.authors || []).join(" "), p.tldr, p.doi, (p.topics || []).join(" ")]
    .join(" ").toLowerCase();
  return q.toLowerCase().split(/\s+/).filter(Boolean).every((w) => hay.includes(w));
}

function highlight(text, q) {
  const out = esc(text);
  if (!q) return out;
  const words = q.split(/\s+/).filter((w) => w.length > 2).map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  if (!words.length) return out;
  return out.replace(new RegExp("(" + words.join("|") + ")", "gi"), "<mark>$1</mark>");
}

function lastInit(n) {
  const parts = String(n).split(/[\s.,]+/).filter(Boolean);
  return parts.length < 2 ? String(n).toLowerCase() : parts[parts.length - 1].toLowerCase() + " " + parts[0][0].toLowerCase();
}

function authorLine(p) {
  const a = p.authors || [];
  if (!a.length) return "";
  const piKeys = new Set((p.pis || []).map(lastInit));
  const fmt = (n) => piKeys.has(lastInit(n)) ? `<span class="pi">${esc(n)}</span>` : esc(n);
  const shown = a.length <= 3 ? a.map(fmt) : [fmt(a[0]), "…", fmt(a[a.length - 1])];
  return `<span class="authors">${shown.join(", ")}</span>`;
}

function card(p) {
  const isSaved = !!saved[p.id], isHidden = hidden.has(p.id);
  const must = typeof p.score === "number" && p.score >= (META.must_read ?? 7);
  const sc = typeof p.score === "number"
    ? `<span class="score ${must ? "hi" : p.score < 4 ? "lo" : ""}" title="Claude's relevance score, 0–10">${p.score}</span>` : "";
  const fresh = META.built && p.first_seen === META.built.slice(0, 10);
  const tags = [
    ...(p.pis || []).map((x) => `<button class="tag pi" data-goto="pis">${esc(x)}</button>`),
    ...(p.topics || []).map((x) => `<button class="tag" data-goto="topic:${esc(x)}">${esc(x)}</button>`),
  ].join("");
  // With no TL;DR to show, lead with the first line of the abstract so the card still says something.
  const snippet = !p.tldr && p.abstract
    ? `<div class="snippet">${highlight(p.abstract.slice(0, 230) + (p.abstract.length > 230 ? "…" : ""), query)}</div>` : "";

  return `<article class="card ${must ? "must" : ""} ${isHidden ? "dim" : ""}" data-id="${esc(p.id)}">
    <div class="top">
      ${sc}
      <a class="title" href="${esc(p.url)}" target="_blank" rel="noopener">${highlight(p.title, query)}</a>
      <div class="acts">
        <button data-act="save" class="${isSaved ? "on" : ""}" title="${isSaved ? "Remove from saved" : "Save"}" aria-label="Save">${isSaved ? "★" : "☆"}</button>
        <button data-act="hide" title="${isHidden ? "Unhide" : "Not interested"}" aria-label="Hide">${isHidden ? "↺" : "✕"}</button>
      </div>
    </div>
    <div class="meta">
      <button class="src ${isPreprint(p) ? "pre" : ""}" data-journal="${esc(p.journal)}" title="Show only ${esc(p.journal)}">${esc(p.journal)}</button>
      ${fresh ? '<span class="fresh">new</span><span class="dot">·</span>' : ""}
      <span title="${esc(p.date)}">${relDate(p.date)}</span>
      ${p.authors?.length ? '<span class="dot">·</span>' + authorLine(p) : ""}
    </div>
    ${p.tldr ? `<div class="tldr">${highlight(p.tldr, query)}</div>` : ""}
    ${p.why ? `<div class="why">${esc(p.why)}</div>` : ""}
    ${snippet}
    ${tags ? `<div class="tags">${tags}</div>` : ""}
    ${p.abstract ? `<details><summary>Abstract</summary><p>${highlight(p.abstract, query)}</p></details>` : ""}
  </article>`;
}

// Everything the current tab (or search) allows, before the journal filter is applied.
function tabPool() {
  const T = tabList();
  if (!T.find((t) => t.id === tab)) tab = T.find((t) => t.id === "foryou") ? "foryou" : T[0].id;
  if (query) {
    const seen = new Set();
    return [...PAPERS, ...Object.values(saved)]
      .filter((p) => !seen.has(p.id) && seen.add(p.id) && matches(p, query));
  }
  const cur = T.find((t) => t.id === tab);
  if (cur.special === "saved") return Object.values(saved);
  if (cur.special === "hidden") return PAPERS.filter((p) => hidden.has(p.id));
  return PAPERS.filter((p) => !hidden.has(p.id) && cur.f(p));
}

const inJournal = (p) => !journal
  || (journal === "*pre" ? isPreprint(p) : journal === "*pub" ? !isPreprint(p) : p.journal === journal);

// A <select> of the journals present in the current tab, counts included, preprints grouped apart.
function journalPicker(pool) {
  const counts = new Map();
  for (const p of pool) counts.set(p.journal, (counts.get(p.journal) || 0) + 1);
  const pre = [...counts].filter(([j]) => pool.some((p) => p.journal === j && isPreprint(p)));
  const pub = [...counts].filter(([j]) => !pre.some(([x]) => x === j));
  const byCount = (a, b) => b[1] - a[1] || a[0].localeCompare(b[0]);
  const nPre = pre.reduce((s, [, n]) => s + n, 0), nPub = pub.reduce((s, [, n]) => s + n, 0);
  const opt = ([j, n]) => `<option value="${esc(j)}" ${journal === j ? "selected" : ""}>${esc(j)} (${n})</option>`;
  const group = (label, rows) => rows.length
    ? `<optgroup label="${label}">${rows.sort(byCount).map(opt).join("")}</optgroup>` : "";
  // A filter that matches nothing in this tab still has to show, or it can't be cleared.
  const orphan = journal && !journal.startsWith("*") && !counts.has(journal)
    ? `<optgroup label="Not in this tab"><option value="${esc(journal)}" selected>${esc(journal)} (0)</option></optgroup>` : "";
  return `<select id="journal" title="Filter by journal">
    <option value="" ${journal === "" ? "selected" : ""}>All sources (${pool.length})</option>
    ${nPre && nPub ? `<option value="*pre" ${journal === "*pre" ? "selected" : ""}>Preprints only (${nPre})</option>
      <option value="*pub" ${journal === "*pub" ? "selected" : ""}>Published only (${nPub})</option>` : ""}
    ${group("Preprints", pre)}${group("Journals", pub)}${orphan}
  </select>`;
}

function render() {
  const T = tabList();
  const tPool = tabPool();
  const pool = tPool.filter(inJournal);
  pool.sort(sort === "new"
    ? (a, b) => (b.date || "").localeCompare(a.date || "") || rank(b) - rank(a)
    : (a, b) => rank(b) - rank(a) || (b.date || "").localeCompare(a.date || ""));

  $("#tabs").innerHTML = T.map((t) => {
    const n = t.special === "saved" ? Object.keys(saved).length
      : t.special === "hidden" ? hidden.size
      : PAPERS.filter((p) => !hidden.has(p.id) && t.f(p)).length;
    return `<button data-tab="${esc(t.id)}" class="${t.id === tab && !query ? "on" : ""}">${esc(t.label)}<span class="n">${n}</span></button>`;
  }).join("");

  const shown = pool.slice(0, limit);
  const label = query ? `${pool.length} result${pool.length === 1 ? "" : "s"} for “${esc(query)}”` : `${pool.length} papers`;
  const cur = T.find((t) => t.id === tab);
  $("#status").innerHTML = `<div class="filters"><span>${label}</span>${journalPicker(tPool)}</div>`
    + (cur?.special === "saved" && pool.length ? `<button class="linkbtn" id="bib">Export BibTeX</button>` : "");

  $("#list").innerHTML = (shown.length ? shown.map(card).join("") : emptyMsg(cur))
    + (pool.length > shown.length ? `<button class="more" id="more">Show ${Math.min(PAGE, pool.length - shown.length)} more (${pool.length - shown.length} left)</button>` : "");

  const bib = $("#bib"); if (bib) bib.onclick = exportBib;
  const more = $("#more"); if (more) more.onclick = () => { limit += PAGE; render(); };
  const jsel = $("#journal");
  if (jsel) jsel.onchange = (e) => { journal = e.target.value; store.set("journal", journal); limit = PAGE; render(); };
}

function emptyMsg(cur) {
  const jname = journal === "*pre" ? "preprints" : journal === "*pub" ? "published papers" : journal;
  if (journal) return `<div class="empty">No ${esc(jname)} here.<br><button class="linkbtn" data-journal="">Clear the journal filter</button></div>`;
  if (query) return `<div class="empty">Nothing matches that search.</div>`;
  if (cur?.special === "saved") return `<div class="empty">Nothing saved yet.<br>Press ☆ on a paper to keep a copy here — it stays even after the paper ages out of the feed.</div>`;
  return `<div class="empty">Nothing here yet.</div>`;
}

function exportBib() {
  const txt = Object.values(saved).map((p) => {
    const sur = (p.authors?.[0] || "anon").split(/\s+/).pop().replace(/[^A-Za-z]/g, "") || "anon";
    const word = (p.title || "paper").split(/\s+/).find((w) => w.length > 3) || "paper";
    const key = sur + (p.date || "").slice(0, 4) + word.replace(/[^A-Za-z]/g, "");
    const f = { title: `{${p.title}}`, author: (p.authors || []).join(" and "), journal: p.journal,
                year: (p.date || "").slice(0, 4), doi: p.doi, url: p.url };
    return `@article{${key},\n` + Object.entries(f).filter(([, v]) => v).map(([k, v]) => `  ${k} = {${v}}`).join(",\n") + "\n}";
  }).join("\n\n");
  const url = URL.createObjectURL(new Blob([txt], { type: "application/x-bibtex" }));
  const a = Object.assign(document.createElement("a"), { href: url, download: "saved-papers.bib" });
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function goTab(id) {
  tab = id; store.set("tab", tab);
  query = ""; $("#q").value = ""; limit = PAGE;
  render(); window.scrollTo({ top: 0 });
}

document.addEventListener("click", (e) => {
  const t = e.target.closest("[data-tab]");
  if (t) return goTab(t.dataset.tab);
  const g = e.target.closest("[data-goto]");
  if (g) return goTab(g.dataset.goto);

  const j = e.target.closest("[data-journal]");
  if (j) {
    journal = journal === j.dataset.journal ? "" : j.dataset.journal;  // click the same chip to clear
    store.set("journal", journal); limit = PAGE; render(); window.scrollTo({ top: 0 }); return;
  }

  const b = e.target.closest("[data-act]");
  if (!b) return;
  const id = b.closest(".card").dataset.id;
  const p = PAPERS.find((x) => x.id === id) || saved[id];
  if (!p) return;
  if (b.dataset.act === "save") {
    if (saved[id]) delete saved[id];
    else saved[id] = { ...p, saved_on: new Date().toISOString().slice(0, 10) };
    store.set("saved", saved);
  } else {
    if (hidden.has(id)) hidden.delete(id); else hidden.add(id);
    store.set("hidden", [...hidden]);
  }
  render();
});

let timer;
$("#q").addEventListener("input", (e) => {
  clearTimeout(timer);
  timer = setTimeout(() => { query = e.target.value.trim(); limit = PAGE; render(); }, 140);
});
document.addEventListener("keydown", (e) => {
  if (e.key === "/" && document.activeElement !== $("#q")) { e.preventDefault(); $("#q").focus(); }
  if (e.key === "Escape" && document.activeElement === $("#q")) { $("#q").value = ""; query = ""; render(); $("#q").blur(); }
});
$("#sort").value = sort;
$("#sort").addEventListener("change", (e) => { sort = e.target.value; store.set("sort", sort); limit = PAGE; render(); });

fetch("data/papers.json", { cache: "no-cache" })
  .then((r) => { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
  .then((d) => {
    META = d.meta || {}; PAPERS = d.papers || [];
    SCORED = PAPERS.some((p) => typeof p.score === "number");
    const ids = new Set(PAPERS.map((p) => p.id));
    hidden = new Set([...hidden].filter((id) => ids.has(id)));   // forget hides that aged out
    store.set("hidden", [...hidden]);

    if (!SCORED) {
      $("#banner").innerHTML = `<div class="banner"><strong>Claude scoring is off.</strong>
        Papers are ordered by keyword match and date instead of relevance. Scores are added by the daily
        update through your Claude Code login; if this stays up, check <code>~/Library/Logs/paperfeed.log</code>.</div>`;
    }
    const built = META.built ? new Date(META.built) : null;
    $("#foot").textContent =
      `${PAPERS.length} papers${built ? ` · updated ${built.toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}` : ""}`
      + ` · saves and hides are kept in this browser only · press / to search`;
    render();
  })
  .catch((err) => {
    $("#list").innerHTML = `<div class="empty"><strong>No papers yet.</strong><br>
      The first build hasn't finished (or hasn't run). Start one with <code>./bin/update.sh</code>,
      then reload this page.<br><small>(${esc(err.message)})</small></div>`;
  });
