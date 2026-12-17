/* サーバー一覧(Windows 版の ServerListPage と同じ並び)。1 台 = 1 行。押すとそのサーバーのタブが開く。
   状態や人数の知らせは、行を作り直さずその場で書き換える(スクロールを保つ)。 */
import { el, state } from "./core.js";
import { can, listMeta, listState, listSummary, routeHash } from "./logic.js";
import { DOT } from "./shell.js";

export function renderList(main) {
  const summary = el("div", { class: "muted" });
  const box = el("div", { class: "slist" });
  const rows = new Map(); // 名前 → { dot, st, meta }
  const names = () => Object.keys(state.servers).sort((a, b) => a.localeCompare(b));

  const paint = (name) => {
    const s = state.servers[name], r = rows.get(name);
    if (!s || !r) return;
    r.dot.className = "dot big " + (s.missing ? "crash" : DOT[s.state] || "");
    r.st.textContent = listState(s);
    r.meta.textContent = listMeta(s);
  };
  const paintAll = () => {
    summary.textContent = listSummary(Object.values(state.servers));
    rows.forEach((_, n) => paint(n));
  };

  for (const n of names()) {
    const r = { dot: el("span"), st: el("span", { class: "muted" }), meta: el("span", { class: "muted small" }) };
    rows.set(n, r);
    box.append(el("a", { class: "card srv", href: routeHash({ page: "server", server: n, tab: "dash" }) },
      r.dot, el("div", { class: "grow" }, el("b", {}, n), el("div", {}, r.meta)), r.st));
  }
  if (!rows.size) {
    box.append(el("div", { class: "card muted" }, can(state.me, "admin")
      ? "まだサーバーがありません。「+ サーバーを作成」から作ってください。"
      : "まだサーバーがありません。"));
  }
  main.append(el("div", { class: "head" }, el("div", { class: "grow" }, el("h2", {}, "サーバー一覧"), summary),
    can(state.me, "admin") ? el("a", { class: "btn pri", href: "#/create" }, "+ サーバーを作成") : null), box);
  paintAll();
  return { refresh: paintAll, onEvent: (d) => { if (d.server) paint(d.server); summary.textContent = listSummary(Object.values(state.servers)); } };
}
