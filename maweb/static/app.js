"use strict";

// ---------- small helpers
const $ = (id) => document.getElementById(id);
const PAGE = 60;
const state = {
  player: null,
  section: ["artists", "albums", "genres", "playlists"].includes(localStorage.getItem("section"))
    ? localStorage.getItem("section") : "artists",
  view: null,          // function that re-renders the current view
  history: [],         // stack of previous views for "Back"
};

async function api(path, options = {}) {
  const res = await fetch(path, {
    ...options,
    headers: options.body ? { "Content-Type": "application/json" } : undefined,
  });
  if (!res.ok) {
    let msg = `${res.status}`;
    try { msg = (await res.json()).error || msg; } catch { msg = (await res.text()) || msg; }
    throw new Error(msg);
  }
  return res.json();
}
const post = (path, body = {}) => api(path, { method: "POST", body: JSON.stringify(body) });

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (k === "class") node.className = v;
    else node.setAttribute(k, v);
  }
  for (const c of children.flat()) if (c != null) node.append(c);
  return node;
}

let toastTimer;
function toast(msg) {
  const t = $("toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove("show"), 2200);
}

function art(src, cls = "") {
  if (!src) return el("div", { class: "ph" });
  const img = el("img", { src, loading: "lazy", alt: "", class: cls });
  img.onerror = () => img.replaceWith(el("div", { class: "ph" }));
  return img;
}

// ---------- the speaker (fixed on the server, e.g. "Living Room")
async function refreshPlayer() {
  try {
    state.player = await api("api/player");
    state.playerError = null;
  } catch (e) {
    state.player = null;
    state.playerError = e.message;
  }
  renderPlayer();
}

const STATE_LABEL = { playing: "Playing", paused: "Paused", idle: "Idle" };

function renderPlayButtons() {
  for (const b of document.querySelectorAll("button.play")) b.textContent = busy() ? "+" : "▶";
  for (const b of document.querySelectorAll("button.play-main")) {
    b.textContent = busy() ? "+ Add to queue" : "▶ Play now";
  }
}

function renderPlayer() {
  const p = state.player;
  renderPlayButtons();
  $("player-name").textContent = p ? p.name : "Speaker not available";
  $("player-state").textContent = p ? STATE_LABEL[p.state] || p.state : "";
  const bar = $("now-playing");
  bar.classList.toggle("hidden", !p);
  if (!p) return;
  const np = p.now_playing;
  $("np-title").textContent = np ? np.title : "Nothing playing";
  $("np-artist").textContent = np ? [np.artist, np.album].filter(Boolean).join(" · ") : p.name;
  const img = $("np-art");
  const want = np && np.image && np.image !== state.badArt ? np.image : null;
  if (want && img.getAttribute("src") !== want) {
    img.onerror = () => { state.badArt = want; img.removeAttribute("src"); };
    img.src = want;
  } else if (!want) img.removeAttribute("src");
  $("np-toggle").textContent = p.state === "playing" ? "⏸" : "▶";
  state.progress = np && np.duration && np.elapsed != null
    ? { elapsed: np.elapsed, duration: np.duration, playing: p.state === "playing", at: Date.now() }
    : null;
  renderProgress();
  const vol = $("np-volume");
  $("np-vol-row").classList.toggle("hidden", p.volume == null);
  if (p.volume != null && document.activeElement !== vol) vol.value = p.volume;
}

const fmtTime = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;

function renderProgress() {
  const pr = state.progress;
  $("np-progress").classList.toggle("hidden", !pr);
  if (!pr) return;
  let t = pr.elapsed + (pr.playing ? (Date.now() - pr.at) / 1000 : 0);
  t = Math.min(Math.max(t, 0), pr.duration);
  $("np-time").textContent = fmtTime(t);
  $("np-dur").textContent = fmtTime(pr.duration);
  $("np-bar").style.width = `${(100 * t) / pr.duration}%`;
}

async function playerCmd(cmd, body) {
  try {
    await post(`api/player/${cmd}`, body);
    setTimeout(refreshPlayer, 400);
  } catch (e) { toast(`Couldn't do that: ${e.message}`); }
}

// ---------- playing
// `what` is a media item, or a list of uris (e.g. the songs of a genre)
// The server decides: play now if nothing is playing, otherwise add to the end
// of the queue so earlier picks aren't cut off.
const busy = () => !!state.player && state.player.state === "playing";

async function play(what, { startItem } = {}) {
  const uri = Array.isArray(what) ? what : what.uri;
  try {
    const res = await post("api/play", { uri, option: "auto", start_item: startItem });
    const where = state.player ? state.player.name : "the speaker";
    toast(res.queued ? "Added to the queue" : `Playing in ${where}`);
    setTimeout(refreshPlayer, 800);
  } catch (e) { toast(`Couldn't play: ${e.message}`); }
}

// ---------- views
const content = () => $("content");

function show(view, { push = true } = {}) {
  if (push && state.view) state.history.push(state.view);
  state.view = view;
  view();
  window.scrollTo(0, 0);
}

function back() {
  const prev = state.history.pop();
  if (prev) { state.view = prev; prev(); }
  else showSection(state.section);
}

function backButton() {
  return state.history.length ? el("button", { class: "back", onclick: back }, "‹ Back") : null;
}

function itemRow(item, { number, onPlay, album } = {}) {
  const browsable = ["artist", "album", "playlist", "genre"].includes(item.media_type);
  const open = () => (browsable ? show(() => detailView(item)) : (onPlay || (() => play(item)))());
  return el("li", { class: `row ${item.media_type}` },
    number != null ? el("span", { class: "num" }, String(number)) : art(item.image),
    el("div", { class: "text", onclick: open, role: "button", tabindex: "0" },
      el("div", { class: "title" }, item.name),
      item.subtitle ? el("div", { class: "sub" }, album ? item.subtitle.split(" · ")[0] : item.subtitle) : null),
    el("button", {
      class: "play", "aria-label": `${busy() ? "Add to queue" : "Play"}: ${item.name}`,
      onclick: (e) => { e.stopPropagation(); (onPlay || (() => play(item)))(); },
    }, busy() ? "+" : "▶"));
}

function loading() { content().replaceChildren(el("div", { class: "empty" }, "Loading…")); }
function failed(e) { content().replaceChildren(el("div", { class: "error" }, `Couldn't load: ${e.message}`)); }

function showSection(section) {
  state.section = section;
  state.history = [];
  localStorage.setItem("section", section);
  for (const b of $("tabs").querySelectorAll("button")) b.classList.toggle("active", b.dataset.section === section);
  $("search").value = "";
  show(() => sectionView(section), { push: false });
}

async function sectionView(section) {
  loading();
  const list = el("ul", { class: "list" });
  let offset = 0;
  const more = el("button", { class: "btn secondary more hidden" }, "Show more");
  const load = async () => {
    const items = await api(`api/library/${section}?limit=${PAGE}&offset=${offset}`);
    offset += items.length;
    for (const it of items) list.append(itemRow(it));
    more.classList.toggle("hidden", items.length < PAGE);
    return items.length;
  };
  more.onclick = () => load().catch((e) => toast(e.message));
  try {
    const n = await load();
    if (state.view && state.section !== section) return;
    content().replaceChildren(n ? list : el("div", { class: "empty" }, "Nothing here yet"), more);
  } catch (e) { failed(e); }
}

async function detailView(item) {
  loading();
  try {
    const data = await api(`api/items/${item.media_type}/${encodeURIComponent(item.provider)}/${encodeURIComponent(item.item_id)}`);
    // A genre is played as the (shuffled) songs the server picked for it.
    const target = item.media_type === "genre" ? (data.tracks || []).map((t) => t.uri) : item;
    const head = el("div", { class: "detail-head" },
      art(item.image),
      el("div", {},
        el("h1", {}, item.name),
        item.subtitle ? el("div", { class: "sub" }, item.subtitle) : null,
        el("div", { class: "actions" },
          el("button", { class: "btn play-main", onclick: () => play(target) },
            busy() ? "+ Add to queue" : "▶ Play now"))));
    const parts = [backButton(), head];
    if (data.albums && data.albums.length) {
      parts.push(el("h2", { class: "section" }, "Albums"),
        el("ul", { class: "list" }, data.albums.map((a) => itemRow(a))));
    }
    if (data.tracks && data.tracks.length) {
      parts.push(el("h2", { class: "section" }, ["artist", "genre"].includes(item.media_type) ? "Songs" : "Tracks"));
      const inOrder = ["album", "playlist"].includes(item.media_type);
      parts.push(el("ul", { class: "list" }, data.tracks.map((t, i) => itemRow(t, {
        number: item.media_type === "album" ? i + 1 : undefined,
        album: item.media_type === "album",
        // Tapping a song in an album or playlist plays the whole thing from that song.
        onPlay: inOrder ? () => play(item, { startItem: t.item_id }) : undefined,
      }))));
    }
    if (parts.length === 2) parts.push(el("div", { class: "empty" }, "No tracks found"));
    content().replaceChildren(...parts.filter(Boolean));
  } catch (e) { failed(e); }
}

async function searchView(q) {
  loading();
  try {
    const res = await api(`api/search?q=${encodeURIComponent(q)}`);
    const labels = { artists: "Artists", albums: "Albums", playlists: "Playlists", tracks: "Songs" };
    const parts = [];
    for (const [key, label] of Object.entries(labels)) {
      if (!res[key]) continue;
      parts.push(el("h2", { class: "section" }, label), el("ul", { class: "list" }, res[key].map((i) => itemRow(i))));
    }
    content().replaceChildren(...(parts.length ? parts : [el("div", { class: "empty" }, `No results for “${q}”`)]));
  } catch (e) { failed(e); }
}

// ---------- wiring
$("tabs").onclick = (e) => { const s = e.target.dataset.section; if (s) showSection(s); };
$("search-form").onsubmit = (e) => {
  e.preventDefault();
  const q = $("search").value.trim();
  $("search").blur();
  if (q) {
    for (const b of $("tabs").querySelectorAll("button")) b.classList.remove("active");
    state.history = [];
    show(() => searchView(q), { push: false });
  }
  else showSection(state.section);
};
$("search").addEventListener("search", () => { if (!$("search").value) showSection(state.section); });
$("np-toggle").onclick = () => playerCmd("play_pause");
$("np-next").onclick = () => playerCmd("next");
$("np-prev").onclick = () => playerCmd("previous");
$("np-volume").onchange = (e) => playerCmd("volume", { level: Number(e.target.value) });

showSection(state.section);
refreshPlayer();
setInterval(() => { if (!document.hidden) refreshPlayer(); }, 4000);
setInterval(() => { if (!document.hidden) renderProgress(); }, 1000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshPlayer(); });
