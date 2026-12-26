const state = { category: "All News", hours: 24, q: "" };
const $ = (id) => document.getElementById(id);
const escapeHtml = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const timeAgo = (value) => {
  const date = new Date(value), mins = Math.max(0, Math.floor((Date.now() - date.getTime()) / 60000));
  if (mins < 60) return mins + "m ago";
  if (mins < 1440) return Math.floor(mins / 60) + "h ago";
  return Math.floor(mins / 1440) + "d ago";
};
const labelFor = (hours) => hours < 24 ? "past " + hours + " hours" : hours === 24 ? "past 24 hours" : hours === 48 ? "past 48 hours" : hours === 168 ? "past 7 days" : "past 30 days";

async function loadMeta() {
  const data = await fetch("/api/meta").then(r => r.json());
  $("metric-total").textContent = data.total_articles.toLocaleString();
  $("metric-ai").textContent = data.ai_enabled ? "ON" : "OFF";
  $("ai-status").textContent = data.ai_enabled ? "AI summaries enabled" : "RSS summaries only · API key not set";
  $("all-count").textContent = data.total_articles;
  $("updated-label").textContent = data.last_collected_at ? "Last collection " + timeAgo(data.last_collected_at) : "Waiting for first collection";
  $("category-nav").innerHTML = data.categories.map(c => '<button class="nav-item" data-category="' + escapeHtml(c) + '"><span>›</span>' + escapeHtml(c) + '</button>').join("");
  document.querySelectorAll("[data-category]").forEach(btn => btn.addEventListener("click", () => {
    state.category = btn.dataset.category;
    document.querySelectorAll(".nav-item").forEach(n => n.classList.toggle("active", n.dataset.category === state.category));
    $("feed-title").textContent = state.category;
    loadArticles();
  }));
}

async function loadArticles() {
  const params = new URLSearchParams({hours: state.hours, limit: 150});
  if (state.category !== "All News") params.set("category", state.category);
  if (state.q) params.set("q", state.q);
  const box = $("news-feed");
  box.innerHTML = '<div class="empty-state">Loading articles…</div>';
  try {
    const data = await fetch("/api/articles?" + params).then(r => r.json());
    $("metric-count").textContent = data.count.toLocaleString();
    $("result-count").textContent = data.count + " articles · " + labelFor(state.hours);
    if (!data.articles.length) {
      box.innerHTML = '<div class="empty-state">No articles found in the ' + labelFor(state.hours) + '. Try a wider time range or refresh the feed.</div>';
      return;
    }
    box.innerHTML = data.articles.map(a => {
      const cats = a.categories.slice(0,2).map(c => '<span class="category-tag">' + escapeHtml(c) + '</span>').join("");
      const stars = "★".repeat(Math.min(5, Math.max(1, a.importance))) + "☆".repeat(5 - Math.min(5, Math.max(1, a.importance)));
      return '<article class="news-card"><div class="card-meta">' + cats + '<span>' + escapeHtml(a.source) + '</span><span>·</span><span>' + timeAgo(a.published_at) + '</span><span class="importance" title="Editorial importance score">' + stars + '</span></div><h3><a href="' + escapeHtml(a.url) + '" target="_blank" rel="noopener noreferrer">' + escapeHtml(a.title) + '</a></h3><p class="summary">' + escapeHtml(a.summary) + '</p><div class="implication"><b>INDUSTRY CONTEXT</b> · ' + escapeHtml(a.implications) + '</div><div class="card-bottom"><span>' + escapeHtml(a.domain) + '</span><a class="read-link" href="' + escapeHtml(a.url) + '" target="_blank" rel="noopener noreferrer">READ ORIGINAL ↗</a></div></article>';
    }).join("");
  } catch (e) { box.innerHTML = '<div class="empty-state error">Could not load the news feed. Please try again.</div>'; }
}

async function loadTrending() {
  const data = await fetch("/api/trending?hours=" + state.hours).then(r => r.json());
  const max = Math.max(1, ...data.topics.map(t => t.count));
  $("trending-list").innerHTML = data.topics.length ? data.topics.map(t => '<div><div class="trend-row"><span>' + escapeHtml(t.name) + '</span><b>' + t.count + '</b></div><div class="trend-bar"><i style="width:' + (t.count/max*100) + '%"></i></div></div>').join("") : '<span class="result-count">Topic signals will appear as articles arrive.</span>';
}

async function refreshNews() {
  const btn = $("refresh-btn"); btn.disabled = true; btn.innerHTML = "↻ <span>Refreshing…</span>";
  try {
    const result = await fetch("/api/refresh", {method:"POST"}).then(r => r.json());
    if (result.status !== "completed") throw new Error("refresh");
    await Promise.all([loadMeta(), loadArticles(), loadTrending()]);
    $("updated-label").textContent = "Updated just now · " + result.added + " new";
  } catch (e) { $("updated-label").textContent = "Refresh failed · check service logs"; }
  finally { btn.disabled = false; btn.innerHTML = "↻ <span>Refresh news</span>"; }
}

$("refresh-btn").addEventListener("click", refreshNews);
document.querySelectorAll("#periods button").forEach(btn => btn.addEventListener("click", () => {
  state.hours = Number(btn.dataset.hours);
  document.querySelectorAll("#periods button").forEach(b => b.classList.toggle("selected", b === btn));
  loadArticles(); loadTrending();
}));
let searchTimer;
$("search-input").addEventListener("input", e => {
  clearTimeout(searchTimer); searchTimer = setTimeout(() => { state.q = e.target.value.trim(); loadArticles(); }, 300);
});
(async function init() {
  try { await loadMeta(); await Promise.all([loadArticles(), loadTrending()]); }
  catch (e) { $("news-feed").innerHTML = '<div class="empty-state error">Dashboard initialisation failed. Check service health and logs.</div>'; }
})();
