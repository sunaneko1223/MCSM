/* Web版の入口。ログイン周りを済ませてから、骨組みの中に各ページを出す。
   画面を作り直すのは、ページ・サーバー・タブか、サーバーの名前の組が変わったときだけ
   (コンソールの入力・スクロール・書きかけの欄を消さないため)。ほかの知らせは、今のページがその場で直す。 */
import { bootAuth } from "./auth.js";
import { renderAccount } from "./account.js";
import { api, el, events, state } from "./core.js";
import { renderCreate } from "./create.js";
import { parseRoute, routeHash, viewKey } from "./logic.js";
import { renderRemote } from "./remote.js";
import { renderServer } from "./server.js";
import { applyOnline, openTabs, refreshTabs, renderShell } from "./shell.js";

let shown = ""; // 今出している画面の viewKey
let page = null; // 今のページ { onEvent?(d), refresh?() }

// まだ作っていないページ(サーバー一覧)の仮の札
const todo = (title) => (main) => main.append(el("div", { class: "head" }, el("h2", {}, title)),
  el("div", { class: "card muted" }, "この画面はこれから作ります。"));

async function loadServers() {
  try {
    const list = await api("GET", "/servers");
    state.servers = Object.fromEntries(list.map((s) => [s.name, s]));
  } catch (_) { /* つながらないときは、前の一覧のまま。つながり直したら取り直す */ }
}

// 状態が変わったサーバーを取り直す(ボタン・状態の言葉のため)。続けて来ても 1 回にまとめる
const reloadTimers = new Map();
function reloadServer(name) {
  clearTimeout(reloadTimers.get(name));
  reloadTimers.set(name, setTimeout(async () => {
    reloadTimers.delete(name);
    try { state.servers[name] = await api("GET", "/servers/" + encodeURIComponent(name)); } catch (_) { return; }
    refreshTabs();
    if (page && page.onEvent) page.onEvent({ type: "server", server: name });
  }, 300));
}

// 作り直したら true
function render() {
  const r = parseRoute(location.hash);
  const go = (hash) => { location.replace(hash); return true; };
  if (r.page === "server" && !state.servers[r.server]) {
    const first = openTabs()[0];
    return go(first ? routeHash({ page: "server", server: first, tab: "dash" }) : "#/list");
  }
  if ((r.page === "remote" && !state.me.owner) || (r.page === "create" && state.me.role !== "admin")) return go("#/list");
  const key = viewKey(r, Object.keys(state.servers));
  if (key === shown) return false;
  shown = key;
  page = null;
  const pages = { server: (m) => renderServer(m, r), create: renderCreate, account: renderAccount, remote: renderRemote };
  renderShell(r, (main) => { page = (pages[r.page] || todo("サーバー一覧"))(main) || null; });
  return true;
}

// 一覧を取り直したあと: 名前の組が同じなら、タブと今のページだけ直す
async function reloadAll() {
  await loadServers();
  if (render()) return;
  refreshTabs();
  if (page && page.refresh) page.refresh();
}

function onEvent(d) {
  if (d.type === "online") {
    applyOnline();
    if (d.online) reloadAll();
    return;
  }
  if (d.type === "servers") { reloadAll(); return; }
  if (d.type === "job") { if (page && page.onJob) page.onJob(d.job); return; } // 作成中のビルドの出力
  if (d.type === "web_pending") { if (page && page.onEvent) page.onEvent(d); return; } // 新しい端末(API & Remote の許可待ち)
  const s = d.server && state.servers[d.server];
  if (!s) return;
  if (d.type === "state") { s.state = d.new; refreshTabs(); reloadServer(d.server); }
  else if (d.type === "players") s.online = d.online;
  if (page && page.onEvent) page.onEvent(d);
}

if ((await bootAuth()) === "ok") {
  await loadServers();
  events(onEvent);
  addEventListener("hashchange", render);
  render();
}
