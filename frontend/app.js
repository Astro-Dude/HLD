// Frontend logic: debounced typeahead, keyboard navigation, search submission,
// trending panel, and live stats. Talks to the FastAPI backend.

const input = document.getElementById("search-input");
const list = document.getElementById("suggestions");
const spinner = document.getElementById("spinner");
const meta = document.getElementById("meta");
const resultEl = document.getElementById("result");
const errorEl = document.getElementById("error");
const searchBtn = document.getElementById("search-btn");
const trendingList = document.getElementById("trending-list");
const refreshTrending = document.getElementById("refresh-trending");
const statLine = document.getElementById("stat-line");
const modeBasic = document.getElementById("mode-basic");
const modeEnhanced = document.getElementById("mode-enhanced");

let mode = "basic";
let activeIndex = -1;
let suggestions = [];
let debounceTimer = null;
let inflight = null;

const DEBOUNCE_MS = 120;

// --- helpers ---------------------------------------------------------------
function show(el) { el.classList.remove("hidden"); }
function hide(el) { el.classList.add("hidden"); }

function escapeHtml(s) {
  return s.replace(/[&<>"']/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[c]));
}

function highlight(text, prefix) {
  const p = prefix.trim().toLowerCase();
  const t = text.toLowerCase();
  if (p && t.startsWith(p)) {
    return `<b>${escapeHtml(text.slice(0, p.length))}</b>${escapeHtml(text.slice(p.length))}`;
  }
  return escapeHtml(text);
}

// --- suggestions -----------------------------------------------------------
async function fetchSuggestions(q) {
  if (!q.trim()) { renderSuggestions([], q, null); return; }
  show(spinner);
  hideError();
  if (inflight) inflight.abort();
  inflight = new AbortController();
  try {
    const r = await fetch(`/suggest?q=${encodeURIComponent(q)}&mode=${mode}`,
                          { signal: inflight.signal });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const data = await r.json();
    renderSuggestions(data.suggestions || [], q, data);
  } catch (e) {
    if (e.name !== "AbortError") showError("Could not fetch suggestions: " + e.message);
  } finally {
    hide(spinner);
  }
}

function renderSuggestions(items, q, data) {
  suggestions = items;
  activeIndex = -1;
  if (!items.length) {
    list.innerHTML = q.trim()
      ? `<li class="empty" style="cursor:default;color:var(--muted)">No suggestions for “${escapeHtml(q)}”.</li>`
      : "";
    if (q.trim()) show(list); else hide(list);
  } else {
    list.innerHTML = items.map((s, i) => {
      const badge = (mode === "enhanced" && s.recent_score > 0)
        ? `<span class="badge recent">&#9650; ${s.recent_score}</span>`
        : `<span class="badge">${(s.count ?? 0).toLocaleString()}</span>`;
      return `<li role="option" data-i="${i}">
                <span class="q"><span class="txt">${highlight(s.query, q)}</span></span>
                ${badge}
              </li>`;
    }).join("");
    show(list);
  }
  input.setAttribute("aria-expanded", items.length ? "true" : "false");

  // attach click handlers
  [...list.querySelectorAll("li[data-i]")].forEach(li => {
    li.addEventListener("mousedown", (e) => {
      e.preventDefault();
      submitSearch(items[+li.dataset.i].query);
    });
  });

  if (data) {
    const cls = data.cache === "hit" ? "hit" : data.cache === "miss" ? "miss" : "";
    const cacheTag = data.cache && data.cache !== "skip"
      ? `<span class="pill ${cls}">cache ${data.cache}</span>` : "";
    const lat = data.latency_us != null ? `${data.latency_us} µs` : "";
    meta.innerHTML = `${items.length} suggestion(s) · ${lat} ${cacheTag}`;
  } else {
    meta.textContent = "";
  }
}

function moveActive(delta) {
  if (!suggestions.length) return;
  activeIndex = (activeIndex + delta + suggestions.length) % suggestions.length;
  [...list.querySelectorAll("li[data-i]")].forEach((li, i) =>
    li.classList.toggle("active", i === activeIndex));
}

// --- search submission -----------------------------------------------------
async function submitSearch(q) {
  q = (q ?? input.value).trim();
  if (!q) return;
  input.value = q;
  hide(list);
  hideError();
  try {
    const r = await fetch("/search", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query: q }),
    });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const data = await r.json();
    resultEl.innerHTML = `Backend says: <b>${escapeHtml(data.message)}</b> — recorded “${escapeHtml(data.query)}”.`;
    show(resultEl);
    setTimeout(loadTrending, 250);  // give the write a moment to register
    refreshStats();
  } catch (e) {
    showError("Search failed: " + e.message);
  }
}

// --- trending --------------------------------------------------------------
async function loadTrending() {
  try {
    const r = await fetch("/trending");
    const data = await r.json();
    const items = data.trending || [];
    if (!items.length) {
      trendingList.innerHTML = `<li style="cursor:default;color:var(--muted)">No recent activity yet — submit a search.</li>`;
      return;
    }
    trendingList.innerHTML = items.map(t =>
      `<li data-q="${escapeHtml(t.query)}">${escapeHtml(t.query)}
        <span class="score">score ${t.recent_score}</span></li>`).join("");
    [...trendingList.querySelectorAll("li[data-q]")].forEach(li =>
      li.addEventListener("click", () => { input.value = li.dataset.q; submitSearch(li.dataset.q); }));
  } catch (_) { /* trending is best-effort */ }
}

// --- stats -----------------------------------------------------------------
async function refreshStats() {
  try {
    const r = await fetch("/stats");
    const s = await r.json();
    const hr = (s.cache.hit_rate * 100).toFixed(0);
    const wr = s.batch.write_reduction_factor;
    statLine.textContent =
      `cache hit ${hr}% · db writes ${s.store.db_writes} · write-reduction ${wr ? wr + "×" : "—"}`;
  } catch (_) {}
}

// --- error -----------------------------------------------------------------
function showError(msg) { errorEl.textContent = msg; show(errorEl); }
function hideError() { hide(errorEl); }

// --- events ----------------------------------------------------------------
input.addEventListener("input", () => {
  clearTimeout(debounceTimer);
  const q = input.value;
  debounceTimer = setTimeout(() => fetchSuggestions(q), DEBOUNCE_MS);
});

input.addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown") { e.preventDefault(); moveActive(1); }
  else if (e.key === "ArrowUp") { e.preventDefault(); moveActive(-1); }
  else if (e.key === "Enter") {
    e.preventDefault();
    if (activeIndex >= 0 && suggestions[activeIndex]) submitSearch(suggestions[activeIndex].query);
    else submitSearch();
  } else if (e.key === "Escape") { hide(list); }
});

searchBtn.addEventListener("click", () => submitSearch());
refreshTrending.addEventListener("click", loadTrending);

function setMode(m) {
  mode = m;
  modeBasic.classList.toggle("active", m === "basic");
  modeEnhanced.classList.toggle("active", m === "enhanced");
  modeBasic.setAttribute("aria-selected", m === "basic");
  modeEnhanced.setAttribute("aria-selected", m === "enhanced");
  if (input.value.trim()) fetchSuggestions(input.value);
}
modeBasic.addEventListener("click", () => setMode("basic"));
modeEnhanced.addEventListener("click", () => setMode("enhanced"));

document.addEventListener("click", (e) => {
  if (!e.target.closest(".search-box") && !e.target.closest(".suggestions")) hide(list);
});

// --- init ------------------------------------------------------------------
loadTrending();
refreshStats();
setInterval(refreshStats, 5000);
input.focus();
