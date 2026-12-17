/* 画面の骨組み: 左のメニュー・サーバーのタブ・つながっていない帯・右下の作業の枠。
   各ページは renderShell(route, content) の content(main) で中身を入れる。 */
import { api, auth, el, state } from "./core.js";
import { routeHash, tabsAfterClose, tabsAfterOpen, whereFromHost } from "./logic.js";

const TABS_KEY = "mcsm.tabs";
export const DOT = { RUNNING: "run", STARTING: "start", STOPPING: "start", CRASHED: "crash" };
const JOBS_EVERY = 2000;

const readTabs = () => {
  try {
    const t = JSON.parse(localStorage.getItem(TABS_KEY));
    return Array.isArray(t) ? t.filter((x) => typeof x === "string") : [];
  } catch (_) { return []; }
};
const saveTabs = (t) => {
  try { localStorage.setItem(TABS_KEY, JSON.stringify(t)); } catch (_) { /* 覚えられなくても使える */ }
};
// 開いているタブのうち、いまもあるサーバーだけ(消えたサーバーは、覚えたままにして出さない)
export const openTabs = () => readTabs().filter((n) => state.servers[n]);
export const forgetTab = (name) => saveTabs(tabsAfterClose(readTabs(), name)); // 消したサーバーのタブ
const serverHash = (name) => routeHash({ page: "server", server: name, tab: "dash" });

let cur = null; // いまの骨組み { route, strip, sel }

// ---------- つながっていないとき: .needs-online を押せなくする ----------
// つながり方が変わったときと、ページ(や後から足した部品)を出したあとに呼ぶ
export function applyOnline() {
  for (const e of document.querySelectorAll(".needs-online")) {
    if (!state.online && !e.disabled) { e.disabled = true; e.dataset.off = "1"; } // 元から押せないものは触らない
    else if (state.online && e.dataset.off) { e.disabled = false; delete e.dataset.off; }
  }
}

// ---------- ホーム画面に追加 ----------
let installEvent = null;
addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); installEvent = e; });

function otherPcs() {
  const bg = el("div", { class: "modal-bg" });
  const close = () => bg.remove();
  const hint = el("div", { class: "note hidden" }, "ブラウザのメニューの「ホーム画面に追加」から追加してください。");
  const add = async () => {
    if (!installEvent) { hint.classList.remove("hidden"); return; }
    const ev = installEvent;
    installEvent = null;
    await ev.prompt();
  };
  bg.addEventListener("click", (e) => { if (e.target === bg) close(); });
  bg.append(el("div", { class: "modal", role: "dialog", "aria-modal": "true" },
    el("h3", {}, "ほかの人の MCSM を開くには"),
    el("p", { class: "small muted" }, "Web版は PC ごとに別のページです。ここから別の PC には移れません。"),
    el("ul", { class: "small muted pop-list" },
      el("li", {}, "ブックマークか、ホーム画面のアイコンから開く(名前は PC の名前になります)"),
      el("li", {}, "何台も使うなら MCSM アプリが便利です。登録した PC を上から切り替えられます")),
    hint,
    el("div", { class: "modal-btns" }, el("button", { onclick: close }, "閉じる"),
      el("button", { class: "pri", onclick: add }, "この PC をホーム画面に追加"))));
  document.body.append(bg);
}

// ---------- 上のタブ ----------
function tabEl(name, active) {
  const s = state.servers[name];
  const close = () => {
    saveTabs(tabsAfterClose(readTabs(), name));
    if (!active) return fillTabs();
    const next = openTabs()[0];
    location.hash = next ? serverHash(next) : "#/list"; // 開いていたタブを閉じたら、ほかのタブか一覧へ
  };
  return el("div", { class: "stab" + (active ? " on" : "") },
    el("a", { href: serverHash(name), "aria-current": active ? "page" : null },
      el("span", { class: "dot " + (DOT[s.state] || ""), title: s.state_label || "" }), name),
    el("button", { class: "x", "aria-label": `${name} のタブを閉じる(サーバーは止まりません)`, onclick: close }, "×"));
}

function fillTabs() {
  if (!cur) return;
  const { route, strip, sel } = cur;
  const tabs = openTabs();
  strip.replaceChildren(...tabs.map((n) => tabEl(n, route.page === "server" && route.server === n)),
    el("a", { class: "stab plus", href: "#/list", "aria-label": "サーバー一覧へ" }, "＋"));
  sel.replaceChildren(el("option", { value: "" }, "サーバーを選ぶ"),
    ...tabs.map((n) => el("option", { value: n, selected: route.server === n }, n)));
}
export const refreshTabs = fillTabs; // サーバーの状態が変わったとき

// ---------- 左のメニュー ----------
function side(route) {
  const nav = (href, ic, lb, on) => el("a", { class: "nav" + (on ? " on" : ""), href, title: lb, "aria-current": on ? "page" : null },
    el("span", { class: "ic", "aria-hidden": "true" }, ic), el("span", { class: "lb" }, lb));
  const dash = route.server || openTabs()[0] || Object.keys(state.servers)[0]; // Windows 版のダッシュボード = サーバーの最初のタブ
  const logout = async () => { await auth("POST", "/logout").catch(() => {}); location.reload(); };
  const me = state.me;
  return el("nav", { class: "side", "aria-label": "メニュー" },
    el("div", { class: "slogo" }, el("i"), el("span", {}, "MCSM")),
    el("div", { class: "pcbox", title: "つないでいる PC: " + (state.pc || "PC") }, el("span", { class: "muted small" }, "つないでいる PC"),
      el("span", { class: "pcshort small" }, el("span", { "aria-hidden": "true" }, "🖥"), el("span", {}, state.pc || "PC")),
      el("b", {}, "🖥 " + (state.pc || "PC")), el("span", { class: "muted small" }, whereFromHost(location.host)),
      el("a", { class: "small", href: "#", onclick: (e) => { e.preventDefault(); otherPcs(); } }, "ほかの PC は?")),
    nav(dash ? serverHash(dash) : "#/list", "▦", "ダッシュボード", route.page === "server"),
    nav("#/list", "☰", "サーバー一覧", route.page === "list"),
    nav("#/account", "☺", "アカウント", route.page === "account"),
    me.owner ? nav("#/remote", "⇄", "API & Remote", route.page === "remote") : null,
    el("div", { class: "me" },
      el("div", { class: "meinfo" }, el("b", {}, me.name), " ", el("span", { class: "pill" }, me.role_label),
        state.device ? el("div", { class: "muted small" }, "この端末: " + state.device) : null),
      el("a", { class: "nav", href: "#", title: "ログアウト", onclick: (e) => { e.preventDefault(); logout(); } },
        el("span", { class: "ic", "aria-hidden": "true" }, "⏻"), el("span", { class: "lb" }, "ログアウト"))));
}

// ---------- 右下の作業の枠 ----------
let jobsBox = null;
const dismissed = new Set();

function drawJobs(jobs) {
  const shown = jobs.filter((j) => j.state === "running" && !dismissed.has(j.id));
  jobsBox.classList.toggle("hidden", !shown.length);
  if (!shown.length) return;
  jobsBox.replaceChildren(
    el("div", { class: "jobs-head" }, el("b", {}, "作業"),
      el("a", { href: "#", class: "muted small", onclick: (e) => { e.preventDefault(); shown.forEach((j) => dismissed.add(j.id)); drawJobs(jobs); } }, "閉じる")),
    ...shown.map((j) => el("div", { class: "job" },
      el("div", { class: "small" }, `${j.name}: ${j.stage || "作業中"}${j.percent ? ` ${j.percent}%` : ""}`),
      el("div", { class: "bar" }, el("i", { style: `width:${Math.min(100, j.percent || 0)}%` })))),
    el("div", { class: "muted small" }, "このタブを閉じても PC では続きます"));
}

function startJobs() {
  if (jobsBox) return;
  jobsBox = el("div", { class: "jobs hidden", role: "status" });
  document.body.append(jobsBox);
  const tick = async () => {
    if (!document.hidden && state.online) {
      try { drawJobs((await api("GET", "/jobs")).jobs || []); } catch (_) { /* つながらない間は、前の表示のまま */ }
    }
    setTimeout(tick, JOBS_EVERY);
  };
  tick();
}

// ---------- 骨組み ----------
export function renderShell(route, content) {
  if (route.page === "server" && route.server && state.servers[route.server]) saveTabs(tabsAfterOpen(readTabs(), route.server));
  const strip = el("div", { class: "stabs" });
  const sel = el("select", { "aria-label": "サーバー", onchange: (e) => { if (e.target.value) location.hash = serverHash(e.target.value); } });
  const sidebar = side(route);
  const toggle = () => sidebar.classList.toggle("open");
  const main = el("main", { class: "main" });
  cur = { route, strip, sel };
  fillTabs();
  document.getElementById("root").replaceChildren(el("div", { class: "app" }, sidebar,
    el("div", { class: "scrim", onclick: toggle }),
    el("div", { class: "right" },
      el("div", { class: "banner", role: "alert" }, "PC の MCSM とつながっていません。つなぎ直しています…"),
      strip,
      el("div", { class: "ssel" }, el("button", { class: "menu-btn", "aria-label": "メニュー", onclick: toggle }, "≡"), sel),
      main)));
  content(main);
  applyOnline();
  startJobs();
}
