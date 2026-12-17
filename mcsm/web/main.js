/* Web版の入口。ログイン周りを済ませてから、骨組みの中に各ページを出す。 */
import { bootAuth } from "./auth.js";
import { api, el, events, state } from "./core.js";
import { parseRoute, routeHash } from "./logic.js";
import { openTabs, refreshTabs, renderShell } from "./shell.js";

async function loadServers() {
  try {
    const list = await api("GET", "/servers");
    state.servers = Object.fromEntries(list.map((s) => [s.name, s]));
  } catch (_) { /* つながらないときは、前の一覧のまま。つながり直したら取り直す */ }
}

// ページの中身は Task 8〜12 で作る。それまでの仮の札
const todo = (title) => (main) => main.append(el("div", { class: "head" }, el("h2", {}, title)),
  el("div", { class: "card muted" }, "この画面はこれから作ります。"));

function render() {
  const r = parseRoute(location.hash);
  const go = (hash) => { location.replace(hash); };
  if (r.page === "server" && !state.servers[r.server]) {
    const first = openTabs()[0];
    return go(first ? routeHash({ page: "server", server: first, tab: "dash" }) : "#/list");
  }
  if ((r.page === "remote" && !state.me.owner) || (r.page === "create" && state.me.role !== "admin")) return go("#/list");
  const title = { list: "サーバー一覧", account: "アカウント", remote: "API & Remote", create: "サーバーを作成",
    server: `${r.server} / ${r.tab}` }[r.page];
  renderShell(r, todo(title));
}

function onEvent(d) {
  const s = d.server && state.servers[d.server];
  if (d.type === "state" && s) { s.state = d.new; refreshTabs(); }
  else if (d.type === "servers" || (d.type === "online" && d.online)) loadServers().then(render);
}

if ((await bootAuth()) === "ok") {
  await loadServers();
  events(onEvent);
  addEventListener("hashchange", render);
  render();
}
