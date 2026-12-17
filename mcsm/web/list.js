/* サーバー一覧(Windows 版の ServerListPage と同じ並び)。1 台 = 1 行。押すとそのサーバーのタブが開く。
   状態や人数の知らせは、行を作り直さずその場で書き換える(スクロールを保つ)。 */
import { api, el, modal, state, toast } from "./core.js";
import { kindLabel } from "./create.js";
import { can, listButtons, listMeta, listState, listSummary, routeHash } from "./logic.js";
import { DOT, applyOnline, forgetTab } from "./shell.js";
import { serverAction } from "./server.js";

// Windows 版の「サーバーを削除」と同じ確認。ごみ箱が使えないときは、完全に削除するかを聞く
async function deleteServer(s, reload) {
  const body = el("div", {}, el("p", {}, `「${s.name}」をフォルダごと削除します。`), el("p", { class: "muted small" }, `フォルダ: ${s.dir || ""}`),
    el("p", {}, "ワールドも含めて消えます。フォルダはごみ箱に移すので、間違えたときは元に戻せます。"));
  if (!(await modal("サーバーを削除", body, [{ text: "削除する", cls: "dan", value: () => true }]))) return;
  const path = `/servers/${encodeURIComponent(s.name)}/delete`;
  try {
    let d;
    try { d = await api("POST", path, { confirm_name: s.name }); } catch (e) {
      if ((e.data || {}).error !== "no_trash") throw e;
      const ok = await modal("ごみ箱に移せません", el("p", {}, "この場所ではごみ箱が使えませんでした。完全に削除すると元に戻せません。完全に削除しますか?"),
        [{ text: "完全に削除する", cls: "dan", value: () => true }]);
      if (!ok) return;
      d = await api("POST", path, { confirm_name: s.name, permanent: true });
    }
    forgetTab(s.name);
    toast(d.trashed ? "ごみ箱に移しました" : "削除しました");
    reload(); // servers の知らせを待たずに、一覧を取り直す
  } catch (e) { toast(e.message); }
}

export function renderList(main, reload) {
  const summary = el("div", { class: "muted" });
  const box = el("div", { class: "slist" });
  const rows = new Map(); // 名前 → { dot, st, meta, ops }
  const names = () => Object.keys(state.servers).sort((a, b) => a.localeCompare(b));

  const paint = (name) => {
    const n = name, s = state.servers[name], r = rows.get(name);
    if (!s || !r) return;
    r.dot.className = "dot big " + (s.missing ? "crash" : DOT[s.state] || "");
    r.st.textContent = listState(s);
    r.meta.textContent = listMeta(s, kindLabel);
    const b = listButtons(s, state.me);
    const btn = (text, cls, fn, tip) => el("button", { class: "sm needs-online " + cls, title: tip, onclick: fn }, text);
    r.ops.replaceChildren(...[
      b.run === "start" ? btn("起動", "pri", () => serverAction(n, "start", "起動します")) : null,
      b.run === "stop" ? btn("停止", "", () => serverAction(n, "stop", "停止します")) : null,
      b.del ? btn("削除", "dan", () => deleteServer(s, reload), "サーバーをフォルダごと削除します(止まっているときだけ)") : null].filter(Boolean));
  };
  const paintAll = () => {
    summary.textContent = listSummary(Object.values(state.servers));
    rows.forEach((_, n) => paint(n));
    applyOnline();
  };

  for (const n of names()) {
    const r = { dot: el("span"), st: el("span", { class: "muted" }), meta: el("span", { class: "muted small" }), ops: el("div", { class: "fr", style: "margin:0" }) };
    rows.set(n, r);
    box.append(el("div", { class: "card srv" },
      el("a", { class: "srv-link grow", href: routeHash({ page: "server", server: n, tab: "dash" }) },
        r.dot, el("div", { class: "grow" }, el("b", {}, n), el("div", {}, r.meta)), r.st), r.ops));
  }
  if (!rows.size) {
    box.append(el("div", { class: "card muted" }, can(state.me, "admin")
      ? "まだサーバーがありません。「+ サーバーを作成」から作ってください。"
      : "まだサーバーがありません。"));
  }
  main.append(el("div", { class: "head" }, el("div", { class: "grow" }, el("h2", {}, "サーバー一覧"), summary),
    can(state.me, "admin") ? el("a", { class: "btn pri", href: "#/create" }, "+ サーバーを作成") : null), box);
  paintAll();
  return { refresh: paintAll, onEvent: (d) => { if (d.server) { paint(d.server); applyOnline(); } summary.textContent = listSummary(Object.values(state.servers)); } };
}
