/* ログイン・許可待ち・招待の画面。文言と並びは docs の login.html のとおり。 */
import { el, auth, state } from "./core.js";
import { afterLogin, checkName, checkPassword, fmtCode, fmtLeft } from "./logic.js";

const ROLE_TEXT = {
  admin: "管理者は、サーバーの作成・削除・設定も含めて、すべての操作ができます。",
  operator: "オペレーターは、サーバーの起動・停止・コマンド・バックアップができます。",
  viewer: "「見るだけ」では、サーバーの状態・コンソール・プレイヤー・モニターを見られます。",
};

let timers = [];
let screenNo = 0; // frame() のたびに増える。遅れて届いた返事が、新しい画面を上書きしないための印
let polling = false;
const leave = () => { timers.forEach(clearInterval); timers = []; };

// どの画面も、上にロゴと PC の名前
function frame(cls, ...kids) {
  leave();
  screenNo++;
  const pc = el("div", { class: "pc" }, "🖥 ", el("b", {}, state.pc || "PC"));
  const card = el("div", { class: "card " + cls }, el("div", { class: "logo" }, el("i"), "MCSM"), pc, ...kids);
  document.getElementById("root").replaceChildren(el("div", { class: "stage" }, el("div", { class: "box" }, card)));
}
const big = (t) => el("div", { class: "big", "aria-hidden": "true" }, t);
const p = (t, cls = "muted") => el("p", { class: cls }, t);
const lines = (...ts) => ts.flatMap((t, i) => (i ? [el("br"), t] : [t]));
const steps = (n) => el("div", { class: "steps" }, [1, 2, 3].map((i) => el("i", { class: i <= n ? "on" : "" })));
const toLogin = () => el("button", { onclick: () => { goHome(); loginScreen(); } }, "ログイン画面へ");

function goHome() {
  if (location.pathname !== "/") history.replaceState(null, "", "/" + location.hash);
}

// ログインできた: 切れる前の画面(なければ最初の画面)へ、読み直して入る
function finish() {
  const h = afterLogin(sessionStorage.getItem("mcsm.back"));
  sessionStorage.removeItem("mcsm.back");
  history.replaceState(null, "", "/" + h);
  location.reload();
}

function loginScreen(opt = {}) {
  const bad = opt.err ? "bad" : null;
  const name = el("input", { autocomplete: "username", autocapitalize: "off", class: bad, value: opt.name || "" });
  const pw = el("input", { type: "password", autocomplete: "current-password", class: bad });
  const keep = el("input", { type: "checkbox", checked: true });
  const err = el("div", { class: "err", role: "alert" }, opt.err || "");
  const btn = el("button", { class: "pri" }, "ログイン");
  const go = async (ev) => {
    ev.preventDefault();
    if (btn.disabled) return;
    btn.disabled = true;
    err.textContent = "";
    try {
      const st = await auth("POST", "/login", { name: name.value.trim(), password: pw.value, remember: keep.checked });
      st.state === "ok" ? finish() : waitScreen(st);
    } catch (e) {
      btn.disabled = false;
      if (e.status === 429) lockedScreen(e.message);
      else if (e.data.error === "banned") bannedScreen();
      else loginScreen({ err: e.message, name: name.value, expired: opt.expired });
    }
  };
  const note = opt.expired && el("div", { class: "note top" },
    lines("しばらく使っていなかったので、ログインが切れました。", "ログインすると、さっきの画面に戻ります。"));
  const foot = opt.err
    ? el("div", { class: "foot" }, el("a", { href: "#", onclick: (ev) => { ev.preventDefault(); forgotScreen(); } }, "パスワードを忘れたとき"))
    : el("div", { class: "foot" }, lines("アカウントがない人は、PC の持ち主に", "招待リンク(QR)をもらってください"));
  frame("", note,
    el("form", { onsubmit: go },
      el("label", { class: "f" }, "名前", name), el("label", { class: "f" }, "パスワード", pw),
      el("label", { class: "keep" }, keep, "この端末でログインしたままにする"),
      err, btn),
    foot);
  (opt.err ? pw : name).focus();
}

function lockedScreen(message) {
  frame("center", big("⏳"), el("h3", {}, "少し待ってください"),
    p("パスワードを何度もまちがえたので、この端末からのログインを止めています。"),
    el("div", { class: "note" }, message), // 待つ時間は PC の文言のまま
    toLogin());
}

function forgotScreen() {
  frame("center", big("🔐"), el("h3", {}, "パスワードを忘れたとき"),
    p(lines("PC の持ち主に、PC の MCSM の「アカウント」から", "パスワードを作り直してもらってください。")),
    el("div", { class: "note" }, "メールは使っていないので、自分では作り直せません。作り直すと、ほかの端末からはログアウトします。"),
    toLogin());
}

function bannedScreen() {
  frame("center", big("⛔"), el("h3", {}, "この端末は使えません"),
    p(`${state.pc || "この PC"} の持ち主が、この端末からの利用を止めています。`),
    el("div", { class: "note" }, "心当たりがないときは、PC の持ち主に聞いてください。"));
}

function deniedScreen() {
  frame("center", big("✋"), el("h3", {}, "許可されませんでした"),
    p("PC で「拒否」されたか、5 分たって期限が切れました。"),
    el("button", { class: "pri", onclick: () => { goHome(); loginScreen(); } }, "もう一度ログインする"));
}

// 許可を待つ。新しい端末は「PC で許可してください」、招待から作ったアカウントは ③「あと少しです」
function waitScreen(st, name) {
  const isAccount = st.kind === "account";
  const left = p("", "muted small");
  const tick = () => { left.textContent = `のこり ${fmtLeft(st.expires - Date.now() / 1000)}${isAccount ? "" : " ・ 許可されると自動で進みます"}`; };
  const stop = el("button", { onclick: async () => { await auth("POST", "/logout").catch(() => {}); goHome(); loginScreen(); } }, "やめる");
  const who = name ? `新しいアカウント: ${name}` : "新しいアカウント";
  frame("center", isAccount && steps(3),
    el("h3", {}, isAccount ? "あと少しです" : "PC で許可してください"),
    p(isAccount
      ? `PC の MCSM に「${who}」が出ています。番号が同じか確かめて、許可してもらってください。`
      : "はじめての端末です。PC の MCSM に出ている番号が、下と同じか確かめてから許可してもらってください。"),
    el("div", { class: "code" }, fmtCode(st.code)), el("div", { class: "ring", "aria-hidden": "true" }), left, stop);
  tick();
  timers.push(setInterval(tick, 1000));
  timers.push(setInterval(async () => {
    if (polling) return; // 前の問い合わせがまだ。重ねない
    polling = true;
    const mine = screenNo;
    let s;
    try { s = await auth("GET", "/status"); } catch (_) { return; } // 少し切れただけなら次で取り直す
    finally { polling = false; }
    if (mine !== screenNo || s.state === "pending") return; // 待っているあいだに画面が変わった(やめる など)
    leave();
    if (s.state !== "ok") deniedScreen();
    else if (isAccount) doneScreen(s.account);
    else finish();
  }, 2000));
}

function doneScreen(account) {
  frame("center", big("🎉"), el("h3", {}, "使えるようになりました"),
    p(`${account.name}(${account.role_label})でログインしています。`),
    el("div", { class: "note left" }, lines("📱 スマホならホーム画面に追加すると、アプリのように開けます。",
      "💬 Discord とつなぐと、Discord からも操作できます(アカウントの画面から)。")),
    el("button", { class: "pri", onclick: finish }, "はじめる"));
}

function inviteBadScreen(message) {
  frame("center", big("🔗"), el("h3", {}, "この招待リンクは使えません"),
    p(message || lines("期限が切れたか、もうほかの人が使いました。", "招待リンクは 1 人 1 回だけ使えます。")),
    el("div", { class: "note" }, "PC の持ち主に、新しい招待リンクを作ってもらってください。"),
    toLogin());
}

async function inviteScreen(tok) {
  let info;
  try { info = await auth("GET", "/invite/" + tok); } catch (e) {
    return e.data.error === "banned" ? bannedScreen() : inviteBadScreen(e.message);
  }
  state.pc = info.pc || state.pc;
  if (!info.ok) return inviteBadScreen();
  const hours = Math.max(1, Math.ceil((info.expires - Date.now() / 1000) / 3600));
  frame("", steps(1), el("h3", { class: "center" }, "招待されています"),
    el("div", { class: "role" }, el("div", { class: "ico", "aria-hidden": "true" }, "✉"),
      el("div", {}, el("b", {}, state.pc), " から", el("br"),
        el("span", { class: "muted small" }, "役割: ", el("span", { class: "pill" }, info.role_label), ` ・ 期限 あと ${hours} 時間`))),
    p(`${ROLE_TEXT[info.role] || ""}役割は PC の持ち主があとで変えられます。`, "muted small"),
    p("ほかの PC のアカウントとは別のアカウントになります。", "muted small"),
    el("button", { class: "pri", onclick: () => signupScreen(tok) }, "アカウントを作る"),
    el("div", { class: "foot" }, "もうアカウントがある? ",
      el("a", { href: "#", onclick: (ev) => { ev.preventDefault(); goHome(); loginScreen(); } }, "ログイン")));
}

// ② 名前とパスワード。入れながら確かめ、そろうまで押せない
function signupScreen(tok) {
  const name = el("input", { autocapitalize: "off", autocomplete: "username", maxlength: 16 });
  const pw = el("input", { type: "password", autocomplete: "new-password" });
  const pw2 = el("input", { type: "password", autocomplete: "new-password" });
  const [nameMsg, pwMsg, pw2Msg] = [0, 1, 2].map(() => el("div", { class: "small hint" }));
  const err = el("div", { class: "err", role: "alert" });
  const btn = el("button", { class: "pri", disabled: true }, "作って、PC の許可を待つ");
  const show = (box, msg, okText, typed) => {
    box.textContent = !typed ? "" : msg || okText;
    box.className = "small hint " + (msg ? "bad" : "ok");
  };
  const check = () => {
    const n = checkName(name.value.trim());
    const c = checkPassword(pw.value, pw2.value);
    show(nameMsg, n, "✓ 使える形です", name.value !== "");
    show(pwMsg, c.pw, "", pw.value !== "");
    show(pw2Msg, c.pw2, "✓ 同じです", pw2.value !== "" && !c.pw);
    btn.disabled = !!(n || c.pw || c.pw2);
  };
  [name, pw, pw2].forEach((i) => i.addEventListener("input", check));
  btn.addEventListener("click", async () => {
    btn.disabled = true;
    err.textContent = "";
    const n = name.value.trim();
    try {
      waitScreen(await auth("POST", "/signup", { invite: tok, name: n, password: pw.value }), n);
    } catch (e) {
      const code = e.data.error;
      if (code === "banned") return bannedScreen();
      if (code === "bad_invite") return inviteBadScreen();
      if (code === "name_taken") show(nameMsg, e.message, "", true);
      else err.textContent = e.message;
      btn.disabled = false;
    }
  });
  frame("", steps(2),
    el("label", { class: "f" }, "名前(英数字と _ 、3〜16 文字)", name), nameMsg,
    el("label", { class: "f" }, "パスワード(8 文字以上)", pw), pwMsg,
    el("label", { class: "f" }, "もう一度", pw2), pw2Msg,
    err, btn);
  name.focus();
}

// 最初に呼ぶ。ログイン済みなら "ok"、ほかはログイン周りの画面を出して "shown"
export async function bootAuth() {
  const m = location.pathname.match(/^\/invite\/([A-Za-z0-9_-]+)$/);
  let st;
  try {
    st = await auth("GET", "/status");
  } catch (e) {
    if (e.data.error === "banned") { bannedScreen(); return "shown"; }
    st = { state: "none" };
  }
  state.pc = st.pc || "";
  document.title = state.pc ? `MCSM - ${state.pc}` : "MCSM";
  if (st.state === "ok") {
    Object.assign(state, { me: st.account, device: st.device });
    const back = sessionStorage.getItem("mcsm.back");
    sessionStorage.removeItem("mcsm.back");
    history.replaceState(null, "", "/" + (back ? afterLogin(back) : location.hash));
    return "ok";
  }
  if (st.state === "pending") waitScreen(st);
  else if (m) await inviteScreen(m[1]);
  else loginScreen({ expired: !!sessionStorage.getItem("mcsm.back") });
  return "shown";
}
