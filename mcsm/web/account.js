/* 自分のアカウント(Web版だけにある画面)。名前と役割・パスワードを変える・ログインしている端末・Discord とつなぐ。
   自分のものだけを /web/api/me で触る(PC の許可はいらない)。 */
import { el, me, modal, state, toast } from "./core.js";
import { ago, checkPassword, deviceIcon } from "./logic.js";

const enc = encodeURIComponent;
const now = () => Date.now() / 1000;

// パスワードの欄(打ちまちがいは開き直して見せる)
const pwInput = (label, value) => el("input", { type: "password", "aria-label": label, autocomplete: label === "今のパスワード" ? "current-password" : "new-password", value: value || "" });

// 「パスワードを変える」。変えたら true
async function changePassword() {
  let vals = ["", "", ""], msg = "";
  for (;;) {
    const cur = pwInput("今のパスワード", vals[0]), pw = pwInput("新しいパスワード", vals[1]), pw2 = pwInput("もう一度", vals[2]);
    setTimeout(() => cur.focus(), 0);
    const got = await modal("パスワードを変える", el("div", {},
      el("label", { class: "f" }, "今のパスワード", cur), el("label", { class: "f" }, "新しいパスワード(8 文字以上)", pw), el("label", { class: "f" }, "もう一度", pw2),
      el("div", { class: "err", role: "alert" }, msg),
      el("div", { class: "muted small" }, "変えると、この端末のほかはログアウトします。")),
    [{ text: "変える", value: () => [cur.value, pw.value, pw2.value] }]);
    if (!got) return false;
    vals = got;
    const c = checkPassword(got[1], got[2]);
    msg = !got[0] ? "今のパスワードを入れてください" : c.pw || c.pw2;
    if (msg) continue;
    try {
      await me("POST", "/password", { current: got[0], new: got[1] });
      toast("パスワードを変えました。ほかの端末はログアウトしました");
      return true;
    } catch (e) { msg = e.message; } // まちがい・回数が多くて止まっている(PC の言葉のまま)
  }
}

function selfCard(onChanged) {
  const m = state.me;
  return el("div", { class: "card" }, el("h3", {}, "自分"),
    el("div", { class: "kv" }, el("span", { class: "muted" }, "名前"), el("b", {}, m.name),
      el("span", { class: "muted" }, "役割"), el("span", {}, el("span", { class: "pill" }, m.owner ? "オーナー" : m.role_label))),
    el("button", { style: "margin-top:12px", onclick: async () => { if (await changePassword()) onChanged(); } }, "パスワードを変える"));
}

function devicesCard() {
  const box = el("div", { class: "card" }, el("h3", {}, "ログインしている端末"), el("div", { class: "muted small" }, "読み込んでいます…"));
  const load = async () => {
    let d;
    try { d = await me("GET", "/devices"); } catch (e) { box.replaceChildren(el("h3", {}, "ログインしている端末"), el("div", { class: "err" }, e.message)); return; }
    const out = async (x) => {
      const ok = await modal("ログアウト", el("p", {}, `${x.label} をログアウトします。この端末でまた使うときは、ログインと PC の許可がもう一度要ります。`),
        [{ text: "ログアウト", cls: "dan", value: () => true }]);
      if (!ok) return;
      try { await me("DELETE", "/devices/" + enc(x.id)); toast("ログアウトしました"); } catch (e) { toast(e.message); }
      load();
    };
    box.replaceChildren(el("h3", {}, "ログインしている端末"), ...d.devices.map((x) => el("div", { class: "srow" },
      el("div", { class: "grow" }, el("span", { "aria-hidden": "true" }, deviceIcon(x.label) + " "), x.label,
        el("div", { class: "muted small" }, x.id === d.current ? "この端末" : (x.session === false ? "ログアウト中 ・ " : "") + ago(now() - x.last_seen))),
      x.id === d.current ? null : el("button", { class: "sm", onclick: () => out(x) }, "ログアウト"))));
  };
  load();
  return { node: box, load };
}

// Discord とつなぐ(前の画面の中身のまま)
function discordCard() {
  const box = el("div", { class: "card" });
  let d;
  const roleLabel = state.me.role_label;
  const draw = () => {
    const linked = d.links.length > 0;
    const head = el("div", { class: "head" }, el("h3", { style: "margin:0" }, "Discord とつなぐ"), el("span", { class: "pill" }, linked ? "つないでいます" : "つないでいません"));
    const unlink = async (x) => {
      const ok = await modal("Discord", el("p", {}, `Discord の「${x.discord_name}」とのつながりを外します。`), [{ text: "外す", cls: "dan", value: () => true }]);
      if (!ok) return;
      try { d = await me("DELETE", "/discord/" + enc(x.discord_id)); toast("外しました"); draw(); } catch (e) { toast(e.message); }
    };
    const rows = d.links.map((x) => el("div", { class: "srow" },
      el("div", { class: "grow" }, el("b", {}, x.discord_name), el("div", { class: "muted small" }, "Discord" + (x.at ? " ・ " + new Date(x.at * 1000).toLocaleDateString("ja-JP") + " につないだ" : ""))),
      el("button", { class: "sm dan", onclick: () => unlink(x) }, "外す")));
    const code = el("input", { placeholder: "例: 7K2-Q9M", autocomplete: "off", maxlength: "9", "aria-label": "つなぐコード" });
    const e = el("div", { class: "err" });
    const go = async () => {
      if (!code.value.trim()) return;
      e.textContent = "";
      try { d = await me("POST", "/discord", { code: code.value }); toast("つなぎました"); draw(); return; } catch (x) {
        if (!(x.data && x.data.error === "confirm")) { e.textContent = x.message; return; }
        // つなぐ前に、相手の Discord の名前を見て確かめてもらう(人のコードを貼らされていないか)
        if (!(await modal("Discord", el("p", {}, x.message), [{ text: "つなぐ", value: () => true }]))) return;
      }
      try { d = await me("POST", "/discord", { code: code.value, confirm: true }); toast("つなぎました"); draw(); } catch (y) { e.textContent = y.message; }
    };
    code.addEventListener("keydown", (ev) => ev.key === "Enter" && go());
    box.replaceChildren(head,
      !d.enabled ? el("div", { class: "note top left" }, "PC の MCSM で Discord 連携がオフになっています。つないでおくと、オンにしたときから使えます。") : null,
      linked ? rows : el("div", { class: "muted small" }, `つなぐと、Discord の /mcsm コマンドをこのアカウントの役割(${roleLabel})で使えます。`),
      linked ? el("div", { class: "muted small" }, "別の Discord アカウントにつなぎ直すときは、外してからもう一度 /mcsm link。") : el("ol", { class: "pop-list small" },
        el("li", {}, "Discord で ", el("code", {}, "/mcsm link"), " を実行する"), el("li", {}, "出てきたコード(10分間使えます)を下に入れて「つなぐ」")),
      linked ? null : el("div", { class: "cbar" }, code, el("button", { class: "pri", onclick: go }, "つなぐ")),
      linked ? null : e);
  };
  me("GET", "/discord").then((x) => { d = x; draw(); }, (x) => box.replaceChildren(el("h3", {}, "Discord とつなぐ"), el("div", { class: "err" }, x.message)));
  return box;
}

export function renderAccount(main) {
  const devs = devicesCard();
  main.append(el("div", { class: "head" }, el("h2", {}, "アカウント")),
    el("div", { class: "acc-grid" }, selfCard(devs.load), devs.node, discordCard()));
  return { refresh: devs.load };
}
