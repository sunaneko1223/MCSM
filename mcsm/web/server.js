/* サーバーの画面: 見出し(状態の点・名前・状態・ボタン)、統合版のアップデートのお知らせ、中のタブ。
   タブの中身は tab_*.js の tab(body, name)。BODY にないタブは、まだ作っていない札を出す。 */
import { api, el, modal, state } from "./core.js";
import { can, innerTabs, routeHash } from "./logic.js";
import { DOT, applyOnline } from "./shell.js";
import { backupsTab, schedulesTab } from "./tab_backup.js";
import { pluginsTab, worldsTab } from "./tab_files.js";
import { settingsTab } from "./tab_settings.js";
import { consoleTab, dashTab, playersTab, run } from "./tab_live.js";

const BODY = { dash: dashTab, console: consoleTab, players: playersTab, worlds: worldsTab, plugins: pluginsTab, backups: backupsTab, schedules: schedulesTab, settings: settingsTab };
const enc = encodeURIComponent;
const updSkip = new Set(); // 「あとで」を押した (サーバー, 版)

export const serverAction = (name, act, msg) => run(api("POST", `/servers/${enc(name)}/${act}`), msg);

// 見出しの右のボタン。できない操作は出さない(最後に止めるのは PC の RULES)
function stateButtons(s) {
  if (!can(state.me, "operate")) return [];
  const a = s.allowed_actions || [];
  const post = (act, msg) => serverAction(s.name, act, msg);
  const b = (text, cls, onclick) => el("button", { class: "needs-online" + (cls ? " " + cls : ""), onclick }, text);
  const out = [];
  if (a.includes("start")) out.push(b("起動", "pri", () => post("start", "起動します")));
  if (a.includes("stop")) out.push(b("再起動", "", () => post("restart", "再起動します")), b("停止", "dan", () => post("stop", "停止します")));
  if (s.state === "STARTING") out.push(el("button", { disabled: true }, "起動中…"));
  if (s.state === "STOPPING") out.push(el("button", { disabled: true }, "停止中…"));
  // 強制終了は管理者だけ。止まらないときの最後の手段なので、主なボタンとは分けて小さく出す
  if (a.includes("kill") && can(state.me, "admin")) {
    out.push(b("強制終了…", "sm dan kill", async () => {
      const ok = await modal("強制終了", el("p", {}, `「${s.name}」を強制終了します。保存されていない変更は失われます。`),
        [{ text: "強制終了する", cls: "dan", value: () => true }]);
      if (ok) run(api("POST", `/servers/${enc(s.name)}/kill`, { confirm: true }), "強制終了しました");
    }));
  }
  return out;
}

// 統合版公式: 新しいバージョンのお知らせ(Windows 版と同じく、タブの上)
async function loadUpdate(box, name) {
  const s = state.servers[name];
  if (!s || (s.kind || {}).key !== "bds") return;
  const u = await api("GET", `/servers/${enc(name)}/bds-update`).catch(() => null);
  if (!box.isConnected) return;
  if (!u || !u.available || updSkip.has(name + "\n" + u.latest)) { box.classList.add("hidden"); return; }
  const go = async () => {
    const n = Number(u.online) || 0;
    const q = n ? `${n} 人が遊んでいます。止めて ${u.latest} にアップデートしてもいいですか?`
      : `${u.latest} にアップデートします。先にバックアップを作り、` + (u.running ? "サーバーを止めて入れ替えてから、起動し直します。" : "入れ替えます。");
    if (!(await modal("アップデート", el("p", {}, q), [{ text: "アップデートする", value: () => true }]))) return;
    if (await run(api("POST", `/servers/${enc(name)}/bds-update`, { force: !!n }), "アップデートしています…")) loadUpdate(box, name);
  };
  box.replaceChildren(
    el("div", { class: "grow" }, el("b", {}, `新しいバージョンがあります: ${u.latest}(今は ${u.current})`),
      el("div", { class: "muted small" }, "統合版は、クライアントとサーバーのバージョンが違うと入れません。スマホ・Switch などが自動で更新されたら、サーバーも合わせてください。")),
    el("button", { onclick: () => { updSkip.add(name + "\n" + u.latest); box.classList.add("hidden"); } }, "あとで"),
    can(state.me, "admin") ? el("button", { class: "pri needs-online", disabled: !!u.updating, onclick: go },
      u.updating ? "アップデートしています…" : "アップデートする") : "");
  box.classList.remove("hidden");
  applyOnline();
}

export function renderServer(main, route) {
  const name = route.server;
  const tabs = innerTabs(state.servers[name]);
  if (!tabs.some(([k]) => k === route.tab)) { // そのサーバーにないタブ(プロキシのプレイヤーなど)
    location.replace(routeHash({ ...route, tab: "dash" }));
    return null;
  }
  const head = el("div", { class: "head" });
  const upd = el("div", { class: "card upd hidden" });
  const drawHead = () => {
    const s = state.servers[name];
    if (!s) return;
    head.replaceChildren(el("span", { class: "dot big " + (DOT[s.state] || "") }), el("h2", {}, s.name),
      el("span", { class: "muted" }, s.state_label || ""), el("span", { class: "grow" }), ...stateButtons(s));
    applyOnline();
  };
  const bar = el("nav", { class: "itabs", "aria-label": "サーバーの中のタブ" }, ...tabs.map(([k, label]) =>
    el("a", { class: "itab" + (k === route.tab ? " on" : ""), href: routeHash({ page: "server", server: name, tab: k }),
      "aria-current": k === route.tab ? "page" : null }, label)));
  const body = el("div", { class: "tbody" });
  main.append(head, upd, bar, body);
  drawHead();
  loadUpdate(upd, name);
  const make = BODY[route.tab];
  const tab = make ? make(body, name) : (body.append(el("div", { class: "card muted" }, "この画面はこれから作ります。")), null);
  return {
    onEvent(d) {
      if (d.server !== name) return;
      if (d.type === "state" || d.type === "server") drawHead();
      if (d.type === "state") loadUpdate(upd, name); // アップデートの間は止まって動き直す
      if (tab && tab.onEvent) tab.onEvent(d);
    },
    refresh() {
      drawHead();
      loadUpdate(upd, name);
      if (tab && tab.refresh) tab.refresh();
    },
  };
}
