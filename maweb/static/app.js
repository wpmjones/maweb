"use strict";

// ---------- small helpers
const $ = (id) => document.getElementById(id);
const PAGE = 60;
const state = {
  players: [],
  playerId: localStorage.getItem("playerId"),
  section: localStorage.getItem("section") || "artists",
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

// ---------- players
const currentPlayer = () => state.players.find((p) => p.id === state.playerId);

async function refreshPlayers() {
  try {
    state.players = await api("api/players");
  } catch (e) {
    return;
  }
  if (!currentPlayer() && state.players.length === 1) selectPlayer(state.players[0].id);
  renderPlayerButton();
  renderNowPlaying();
  if ($("player-dialog").open) renderPlayerList();
}

function selectPlayer(id) {
  state.playerId = id;
  localStorage.setItem("playerId", id);
  renderPlayerButton();
  renderNowPlaying();
}

function renderPlayerButton() {
  const p = currentPlayer();
  $("player-name").textContent = p ? p.name : "Choose a speaker";
  $("player-button").classList.toggle("unset", !p);
}

const STATE_LABEL = { playing: "Playing", paused: "Paused", idle: "Idle" };

function renderPlayerList() {
  const list = $("player-list");
  list.replaceChildren();
  if (!state.players.length) list.append(el("li", { class: "empty" }, "No speakers found"));
  for (const p of state.players) {
    const sub = p.now_playing && p.state === "playing"
      ? `Playing: ${p.now_playing.title}` : STATE_LABEL[p.state] || p.state;
    list.append(el("li", {},
      el("button", {
        class: p.id === state.playerId ? "selected" : "",
        onclick: () => { selectPlayer(p.id); $("player-dialog").close(); },
      }, el("span", {}, p.name), el("span", { class: "state" }, sub))));
  }
}

function renderNowPlaying() {
  const p = currentPlayer();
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
  const vol = $("np-volume");
  vol.classList.toggle("hidden", p.volume == null);
  if (p.volume != null && document.activeElement !== vol) vol.value = p.volume;
}

async function playerCmd(cmd, body) {
  const p = currentPlayer();
  if (!p) return openPlayers();
  try {
    await post(`api/players/${encodeURIComponent(p.id)}/${cmd}`, body);
    setTimeout(refreshPlayers, 400);
  } catch (e) { toast(`Couldn't do that: ${e.message}`); }
}

function openPlayers() {
  renderPlayerList();
  $("player-dialog").showModal();
  refreshPlayers();
}

// ---------- playing
async function play(item, { startItem, option = "play" } = {}) {
  const p = currentPlayer();
  if (!p) { toast("Pick a speaker first"); return openPlayers(); }
  try {
    await post("api/play", { player_id: p.id, uri: item.uri, option, start_item: startItem });
    toast(option === "add" ? `Added to queue` : `Playing on ${p.name}`);
    setTimeout(refreshPlayers, 800);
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
  const browsable = ["artist", "album", "playlist"].includes(item.media_type);
  const open = () => (browsable ? show(() => detailView(item)) : (onPlay || (() => play(item)))());
  return el("li", { class: `row ${item.media_type}` },
    number != null ? el("span", { class: "num" }, String(number)) : art(item.image),
    el("div", { class: "text", onclick: open, role: "button", tabindex: "0" },
      el("div", { class: "title" }, item.name),
      item.subtitle ? el("div", { class: "sub" }, album ? item.subtitle.split(" · ")[0] : item.subtitle) : null),
    el("button", {
      class: "play", "aria-label": `Play ${item.name}`,
      onclick: (e) => { e.stopPropagation(); (onPlay || (() => play(item)))(); },
    }, "▶"));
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
    const head = el("div", { class: "detail-head" },
      art(item.image && item.image.replace("size=300", "size=500")),
      el("div", {},
        el("h1", {}, item.name),
        item.subtitle ? el("div", { class: "sub" }, item.subtitle) : null,
        el("div", { class: "actions" },
          el("button", { class: "btn", onclick: () => play(item) }, "▶ Play"),
          el("button", { class: "btn secondary", onclick: () => play(item, { option: "add" }) }, "+ Queue"))));
    const parts = [backButton(), head];
    if (data.albums && data.albums.length) {
      parts.push(el("h2", { class: "section" }, "Albums"),
        el("ul", { class: "list" }, data.albums.map((a) => itemRow(a))));
    }
    if (data.tracks && data.tracks.length) {
      parts.push(el("h2", { class: "section" }, item.media_type === "artist" ? "Songs" : "Tracks"));
      const inOrder = item.media_type !== "artist";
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
    const labels = { artists: "Artists", albums: "Albums", playlists: "Playlists", tracks: "Songs", radios: "Radio" };
    const parts = [];
    for (const [key, label] of Object.entries(labels)) {
      if (!res[key]) continue;
      parts.push(el("h2", { class: "section" }, label), el("ul", { class: "list" }, res[key].map((i) => itemRow(i))));
    }
    content().replaceChildren(...(parts.length ? parts : [el("div", { class: "empty" }, `No results for “${q}”`)]));
  } catch (e) { failed(e); }
}

// ---------- wiring
$("player-button").onclick = openPlayers;
$("tabs").onclick = (e) => { const s = e.target.dataset.section; if (s) showSection(s); };
$("search-form").onsubmit = (e) => {
  e.preventDefault();
  const q = $("search").value.trim();
  $("search").blur();
  if (q) { state.history = []; show(() => searchView(q), { push: false }); }
  else showSection(state.section);
};
$("search").addEventListener("search", () => { if (!$("search").value) showSection(state.section); });
$("np-toggle").onclick = () => playerCmd("play_pause");
$("np-next").onclick = () => playerCmd("next");
$("np-prev").onclick = () => playerCmd("previous");
$("np-volume").onchange = (e) => playerCmd("volume", { level: Number(e.target.value) });

showSection(state.section);
refreshPlayers();
setInterval(() => { if (!document.hidden) refreshPlayers(); }, 4000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshPlayers(); });
