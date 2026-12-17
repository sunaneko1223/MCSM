/* Web版の入口。ログイン周りを済ませてから画面を出す(骨組みは Task 7 で作る)。 */
import { bootAuth } from "./auth.js";
import { auth, el, state } from "./core.js";

if ((await bootAuth()) === "ok") {
  const out = el("button", { onclick: async () => { await auth("POST", "/logout").catch(() => {}); location.reload(); } }, "ログアウト");
  document.getElementById("root").replaceChildren(el("div", { class: "stage" }, el("div", { class: "box" },
    el("div", { class: "card center" }, el("h3", {}, "ログインしました"), el("p", { class: "muted" }, `${state.me.name}(${state.me.role_label})`), out))));
}
