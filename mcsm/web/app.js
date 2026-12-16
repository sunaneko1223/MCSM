/* MCSM Web版。ビルドなしの素の JavaScript。文字は必ず textContent で入れる(HTMLとして読まない)。 */
"use strict";

// ================= 小物 =================
const $root = document.getElementById("root");
function el(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "value") e.value = v;
    else if (k === "checked") e.checked = !!v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids.flat()) if (c !== null && c !== undefined && c !== false) e.append(c instanceof Node ? c : String(c));
  return e;
}
const txt = (t, cls) => el("span", { class: cls }, t);
function toast(t) {
  const d = el("div", { class: "toast" }, t);
  document.body.append(d);
  setTimeout(() => d.remove(), 3500);
}
function fmtMB(mb) { return mb == null ? "-" : mb >= 1024 ? (mb / 1024).toFixed(1) + " GB" : Math.round(mb) + " MB"; }
function fmtSize(b) { return b == null ? "-" : fmtMB(b / 1048576); }
function fmtTime(t) { if (!t) return "-"; const d = new Date(t * 1000); return d.toLocaleString("ja-JP", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" }); }
function ago(t) {
  if (!t) return "-";
  const s = Date.now() / 1000 - t;
  return s < 90 ? "今" : s < 3600 ? Math.round(s / 60) + "分前" : s < 86400 ? Math.round(s / 3600) + "時間前" : Math.round(s / 86400) + "日前";
}
const enc = encodeURIComponent;

class ApiError extends Error { constructor(status, d) { super(d.message || "エラー"); this.status = status; this.data = d; } }
async function api(method, path, body) {
  const r = await fetch("/web/api/v1" + path, {
    method, credentials: "same-origin",
    headers: { "Content-Type": "application/json", "X-MCSM": "1" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let d = {};
  try { d = await r.json(); } catch (_) { /* 空 */ }
  if (r.status === 401) { boot(); throw new ApiError(401, d); }
  if (!r.ok) throw new ApiError(r.status, d);
  return d;
}
async function auth(method, path, body) {
  const r = await fetch("/web/api/auth" + path, {
    method, credentials: "same-origin",
    headers: { "Content-Type": "application/json", "X-MCSM": "1" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new ApiError(r.status, d);
  return d;
}
async function me(method, path, body) {
  const r = await fetch("/web/api/me" + path, {
    method, credentials: "same-origin",
    headers: { "Content-Type": "application/json", "X-MCSM": "1" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const d = await r.json().catch(() => ({}));
  if (r.status === 401) { boot(); throw new ApiError(401, d); }
  if (!r.ok) throw new ApiError(r.status, d);
  return d;
}
function run(p, okMsg) {
  return p.then((d) => { if (okMsg) toast(okMsg); return d; }).catch((e) => { if (e.status !== 401) alert(e.message); throw e; });
}
function modal(title, body, buttons) {
  return new Promise((res) => {
    const bg = el("div", { class: "modal-bg" });
    const close = (v) => { bg.remove(); res(v); };
    const row = el("div", { class: "row", style: "justify-content:flex-end;margin-top:14px" },
      el("button", { onclick: () => close(null) }, "キャンセル"),
      ...(buttons || []).map((b) => el("button", { class: b.cls || "pri", onclick: () => close(b.value()) }, b.text)));
    bg.append(el("div", { class: "modal" }, el("h3", {}, title), body, row));
    bg.addEventListener("click", (e) => { if (e.target === bg) close(null); });
    document.body.append(bg);
  });
}

// ================= 状態 =================
const S = { me: null, pc: "", servers: {}, ws: null, route: [], last: null, consoleView: null };
const ROLE = { viewer: 0, operator: 1, admin: 2 };
const can = (need) => S.me && ROLE[S.me.role] >= ROLE[need];
const TYPES = [
  ["je", "paper", "Paper", "軽くて速い定番(おすすめ)"], ["je", "purpur", "Purpur", "Paperに細かい設定を増やしたもの"],
  ["je", "vanilla", "Vanilla", "Mojang公式"], ["je", "spigot", "Spigot", "CraftBukkitを軽くしたもの"],
  ["je", "craftbukkit", "CraftBukkit", "プラグインの元祖"], ["je", "fabric", "Fabric", "軽いModローダー"],
  ["je", "forge", "Forge", "定番のModローダー"], ["je", "neoforge", "NeoForge", "Forgeから分かれたもの"],
  ["je", "quilt", "Quilt", "Fabricから分かれたもの"], ["je", "legacy_fabric", "Legacy Fabric", "1.13以前用のFabric"],
  ["je", "mohist", "Mohist", "Forge+プラグイン(更新停止)"], ["je", "arclight", "Arclight", "Mod+プラグイン"],
  ["je", "velocity", "Velocity", "プロキシ(おすすめ)"], ["je", "bungeecord", "BungeeCord", "定番のプロキシ"],
  ["be", "bds", "Bedrock", "Mojang公式の統合版サーバー"], ["be", "pocketmine", "PocketMine-MP", "PHP製(更新停止)"],
  ["be", "powernukkitx", "PowerNukkitX", "Java製の統合版サーバー"], ["be", "waterdogpe", "WaterdogPE", "統合版用のプロキシ"],
];
const AGREE = {
  bds: ["Minecraft 利用規約とプライバシーポリシー", "https://www.minecraft.net/eula"],
  powernukkitx: ["PowerNukkitX のライセンス(LGPL-3.0)", "https://github.com/PowerNukkitX/PowerNukkitX/blob/master/LICENSE"],
};
const NO_AGREE = ["pocketmine", "waterdogpe", "velocity", "bungeecord"];
const NO_JAVA = ["bds", "pocketmine"];

// ================= 起動とログイン =================
async function boot() {
  if (S.ws) { S.ws.onclose = null; S.ws.close(); S.ws = null; }
  const m = location.pathname.match(/^\/invite\/([A-Za-z0-9_-]+)$/);
  let st;
  try { st = await auth("GET", "/status"); } catch (_) { st = { state: "none" }; }
  if (st.state === "ok") {
    if (m) history.replaceState(null, "", "/");
    S.me = st.account; S.pc = st.pc || ""; S.device = st.device;
    return startApp();
  }
  if (st.state === "pending") return waitScreen(st);
  if (m) return signupScreen(m[1]);
  loginScreen();
}

function screen(...kids) { $root.replaceChildren(el("div", { class: "center" }, el("div", { class: "box" }, el("div", { class: "logo" }, el("i"), "MCSM"), ...kids))); }

function loginScreen(msg) {
  const name = el("input", { autocomplete: "username", autocapitalize: "off" });
  const pw = el("input", { type: "password", autocomplete: "current-password" });
  const e = el("div", { class: "err" }, msg || "");
  const go = async () => {
    e.textContent = "";
    try {
      const st = await auth("POST", "/login", { name: name.value.trim(), password: pw.value });
      st.state === "ok" ? boot() : waitScreen(st);
    } catch (x) { e.textContent = x.message; }
  };
  pw.addEventListener("keydown", (ev) => ev.key === "Enter" && go());
  screen(el("p", { class: "muted", style: "text-align:center;margin:4px 0 22px" }, "PC の MCSM にログイン"),
    el("label", { class: "f" }, "名前"), name, el("label", { class: "f" }, "パスワード"), pw, el("div", { style: "height:14px" }), e,
    el("button", { class: "pri", style: "width:100%;padding:12px", onclick: go }, "ログイン"),
    el("p", { class: "muted", style: "text-align:center;margin-top:18px" }, "初めての端末は、PC の MCSM で「許可」が必要です。アカウントは PC で作った招待リンクから作れます。"));
  name.focus();
}

async function signupScreen(invite) {
  let ok = false;
  try { ok = (await auth("GET", "/invite/" + invite)).ok; } catch (x) { return screen(el("p", { class: "err", style: "text-align:center" }, x.message)); }
  if (!ok) return screen(el("p", { style: "text-align:center" }, "この招待リンクは使えません(期限切れ・使用済み)。"), el("p", { class: "muted", style: "text-align:center" }, "PC の MCSM で新しい招待リンクを作ってもらってください。"), el("button", { style: "width:100%", onclick: () => { history.replaceState(null, "", "/"); boot(); } }, "ログイン画面へ"));
  const name = el("input", { autocapitalize: "off", maxlength: 16 });
  const pw = el("input", { type: "password", autocomplete: "new-password" });
  const pw2 = el("input", { type: "password", autocomplete: "new-password" });
  const e = el("div", { class: "err" });
  const go = async () => {
    e.textContent = "";
    if (pw.value !== pw2.value) { e.textContent = "パスワードが一致しません"; return; }
    try { waitScreen(await auth("POST", "/signup", { invite, name: name.value.trim(), password: pw.value })); } catch (x) { e.textContent = x.message; }
  };
  screen(el("h3", { style: "text-align:center;margin-top:18px" }, "アカウントを作る"),
    el("p", { class: "muted", style: "text-align:center;margin:0 0 14px" }, "PC の MCSM に招待されています。"),
    el("label", { class: "f" }, "名前(英数字と _ 、3〜16文字)"), name, el("label", { class: "f" }, "パスワード(8文字以上)"), pw,
    el("label", { class: "f" }, "もう一度"), pw2, el("div", { style: "height:12px" }), e,
    el("button", { class: "pri", style: "width:100%;padding:12px", onclick: go }, "作って PC の許可を待つ"),
    el("p", { class: "muted", style: "text-align:center;margin-top:16px" }, "作ったあと、PC の MCSM で許可されると使えます。この招待リンクは1人だけ使えます。"));
}

function waitScreen(st) {
  const kindText = st.kind === "account" ? "新しいアカウント" : "新しい端末からのログイン";
  screen(el("h3", { style: "text-align:center;margin-top:20px" }, "PC で許可してください"),
    el("p", { class: "muted", style: "text-align:center" }, `PC の MCSM に「${kindText}」が出ています。確認コードが同じか見て、許可してもらってください。`),
    el("div", { class: "code" }, (st.code || "").replace(/(\d{3})(\d{3})/, "$1 $2")), el("div", { class: "spin" }),
    el("p", { class: "muted", style: "text-align:center" }, "5分以内に許可されないと、やり直しになります。"),
    el("button", { style: "width:100%", onclick: async () => { await auth("POST", "/logout").catch(() => {}); history.replaceState(null, "", "/"); boot(); } }, "やめる"));
  const t = setInterval(async () => {
    let s;
    try { s = await auth("GET", "/status"); } catch (_) { return; }
    if (s.state === "pending") return;
    clearInterval(t);
    if (s.state === "ok") { history.replaceState(null, "", "/"); boot(); } else { history.replaceState(null, "", "/"); loginScreen("許可されませんでした(拒否・期限切れ)。もう一度試してください。"); }
  }, 2000);
}

// ================= 画面の骨組み =================
async function startApp() {
  await loadServers();
  connectWs();
  window.onhashchange = render;
  render();
}
async function loadServers() {
  const list = await api("GET", "/servers");
  S.servers = Object.fromEntries(list.map((s) => [s.name, s]));
}
function connectWs() {
  const ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/web/api/events");
  S.ws = ws;
  ws.onmessage = (m) => {
    let d; try { d = JSON.parse(m.data); } catch (_) { return; }
    const s = d.server && S.servers[d.server];
    if (d.type === "state" && s) { s.state = d.new; refreshServer(d.server); }
    else if (d.type === "players" && s) { s.online = d.online; if (S.route[0] === "s" && S.route[1] === d.server && ["dash", "players"].includes(S.route[2] || "dash")) render(); else renderListIfShown(); }
    else if (d.type === "log" && S.consoleView && S.consoleView.server === d.server) S.consoleView.add(d.text, d.level);
    else if (d.type === "servers") loadServers().then(render);
    else if (d.type === "job" && S.onJob) S.onJob(d.job);
  };
  ws.onclose = (e) => { S.ws = null; if (e.code === 4401) { boot(); return; } setTimeout(() => S.me && connectWs(), 3000); };
}
let refreshTimer = null;
function refreshServer(name) {
  clearTimeout(refreshTimer);
  refreshTimer = setTimeout(async () => {
    try { S.servers[name] = await api("GET", "/servers/" + enc(name)); } catch (_) { /* 消えた */ }
    if (S.route[0] === "s" && S.route[1] === name && (S.route[2] || "dash") === "console") updateHead(); else render();
  }, 300);
}
function renderListIfShown() { if (!S.route[0]) render(); }

function nav() {
  const r = S.route;
  const item = (href, label, on) => el("a", { class: "nav" + (on ? " on" : ""), href }, label);
  return el("div", { class: "side" }, el("div", { class: "logo" }, el("i"), "MCSM", txt(" Web", "muted")),
    item("#/", "サーバー一覧", !r[0] || r[0] === "s"),
    can("admin") ? item("#/create", "+ 新しいサーバー", r[0] === "create") : null,
    item("#/account", "アカウント", r[0] === "account"),
    el("div", { class: "user" }, el("div", {}, el("b", {}, S.me.name), " ", txt(roleLabel(), "pill RUNNING")),
      el("div", { class: "muted" }, S.device || ""), S.pc ? el("div", { class: "muted" }, "PC: " + S.pc) : null,
      el("a", { onclick: logout, style: "display:block;margin-top:6px;color:var(--muted)" }, "ログアウト")));
}
const roleLabel = () => ({ admin: "管理者", operator: "オペレーター", viewer: "見るだけ" })[S.me.role];
async function logout() { await auth("POST", "/logout").catch(() => {}); S.me = null; boot(); }

function bottom() {
  const r = S.route, srv = S.last && S.servers[S.last] ? S.last : Object.keys(S.servers)[0];
  const tab = (href, icon, label, on) => el("a", { href, class: on ? "on" : "" }, el("b", {}, icon), label);
  const sv = srv ? "#/s/" + enc(srv) + "/" : "#/";
  return el("div", { class: "bottom" },
    tab("#/", "■", "サーバー", !r[0]),
    tab(sv + "console", "▶", "コンソール", r[0] === "s" && r[2] === "console"),
    tab(sv + "players", "☺", "プレイヤー", r[0] === "s" && r[2] === "players"),
    tab(sv + "more", "≡", "その他", r[0] === "s" && !["console", "players"].includes(r[2] || "")));
}

function render() {
  S.route = location.hash.replace(/^#\/?/, "").split("/").filter(Boolean).map(decodeURIComponent);
  S.consoleView = null;
  S.onJob = null;
  const main = el("div", { class: "main" });
  const top = el("div", { class: "top" }, el("div", { class: "logo" }, el("i"), "MCSM"), el("a", { href: "#/account", class: "muted" }, `${S.me.name} ・ ${roleLabel()}`));
  $root.replaceChildren(el("div", { class: "app" }, nav(), el("div", { class: "grow", style: "display:flex;flex-direction:column;min-height:0" }, top, main)), bottom());
  const [p, name, tab] = S.route;
  if (!p) return listPage(main);
  if (p === "create") return can("admin") ? createPage(main) : listPage(main);
  if (p === "account") return accountPage(main);
  if (p === "s" && S.servers[name]) { S.last = name; return detailPage(main, name, tab || "dash"); }
  location.hash = "#/";
}

// ================= アカウント(Discord とつなぐ)=================
async function accountPage(main) {
  main.append(el("div", { class: "head" }, el("h2", {}, "アカウント")));
  const page = el("div", { class: "col", style: "max-width:760px" });
  main.append(page);
  page.append(el("div", { class: "card" }, el("h3", {}, "自分のアカウント"),
    el("div", { class: "kv" }, txt("名前", "muted"), el("span", {}, S.me.name), txt("役割", "muted"), el("span", {}, roleLabel()),
      S.device ? txt("この端末", "muted") : null, S.device ? el("span", {}, S.device) : null),
    el("a", { onclick: logout, style: "display:inline-block;margin-top:10px;color:var(--danger)" }, "ログアウト")));
  const box = el("div", { class: "card col" });
  page.append(box);
  let d;
  try { d = await me("GET", "/discord"); } catch (e) { box.append(el("div", { class: "err" }, e.message)); return; }
  const draw = () => {
    const linked = d.links.length > 0;
    const head = el("div", { class: "row" }, el("h3", {}, "Discord とつなぐ"), el("span", { class: "pill" + (linked ? " RUNNING" : "") }, linked ? "つないでいます" : "つないでいません"));
    const rows = d.links.map((x) => el("div", { class: "linked" },
      el("span", { class: "avatar" }, (x.discord_name || "?")[0].toUpperCase()),
      el("div", { class: "grow" }, el("b", {}, x.discord_name), el("div", { class: "muted small" }, "Discord" + (x.at ? " ・ " + new Date(x.at * 1000).toLocaleDateString("ja-JP") + " につないだ" : ""))),
      el("button", { class: "sm dan", onclick: async () => {
        if (!confirm(`Discord の「${x.discord_name}」とのつながりを外します。`)) return;
        try { d = await me("DELETE", "/discord/" + enc(x.discord_id)); toast("外しました"); draw(); } catch (e) { alert(e.message); }
      } }, "外す")));
    const code = el("input", { placeholder: "例: 7K2-Q9M", class: "code-in", autocomplete: "off", maxlength: "9" });
    const e = el("div", { class: "err" });
    const go = async () => {
      if (!code.value.trim()) return;
      e.textContent = "";
      try { d = await me("POST", "/discord", { code: code.value }); toast("つなぎました"); draw(); } catch (x) {
        // つなぐ前に、相手の Discord の名前を見て確かめてもらう(人のコードを貼らされていないか)
        if (x.data && x.data.error === "confirm" && confirm(x.message)) {
          try { d = await me("POST", "/discord", { code: code.value, confirm: true }); toast("つなぎました"); draw(); } catch (y) { e.textContent = y.message; }
        } else if (!(x.data && x.data.error === "confirm")) e.textContent = x.message;
      }
    };
    code.addEventListener("keydown", (ev) => ev.key === "Enter" && go());
    box.replaceChildren(head,
      !d.enabled ? el("div", { class: "notice" }, "PC の MCSM で Discord 連携がオフになっています。つないでおくと、オンにしたときから使えます。") : null,
      linked ? rows : el("div", { class: "muted" }, `つなぐと、Discord の /mcsm コマンドをこのアカウントの役割(${roleLabel()})で使えます。`),
      linked ? el("div", { class: "muted small" }, "別の Discord アカウントにつなぎ直すときは、外してからもう一度 /mcsm link。") : el("ol", { class: "steps" },
        el("li", {}, "Discord で ", el("code", {}, "/mcsm link"), " を実行する"), el("li", {}, "出てきたコード(10分間使えます)を下に入れて「つなぐ」")),
      linked ? null : el("div", { class: "row wrap", style: "align-items:flex-end" },
        el("div", { style: "flex:1 1 220px;max-width:280px" }, el("label", { class: "f" }, "つなぐコード"), code), el("button", { class: "pri", onclick: go }, "つなぐ")),
      linked ? null : e);
  };
  draw();
}

// ================= サーバー一覧 =================
function typeOf(s) { return (s.info && s.info.type) || (s.kind && s.kind.key) || ""; }
function typeLabel(s) { const t = TYPES.find((x) => x[1] === typeOf(s)); return (t ? t[2] : typeOf(s)) + (s.info && s.info.version && s.info.version !== "latest" ? " " + s.info.version : ""); }
function stateActions(s) {
  const a = s.allowed_actions || [];
  if (!can("operator")) return [];
  const out = [];
  if (a.includes("start")) out.push(el("button", { class: "pri", onclick: (e) => { e.stopPropagation(); run(api("POST", `/servers/${enc(s.name)}/start`), "起動します"); } }, "起動"));
  if (a.includes("stop")) out.push(el("button", { onclick: (e) => { e.stopPropagation(); run(api("POST", `/servers/${enc(s.name)}/stop`), "停止します"); } }, "停止"));
  if (a.includes("restart")) out.push(el("button", { onclick: (e) => { e.stopPropagation(); run(api("POST", `/servers/${enc(s.name)}/restart`), "再起動します"); } }, "再起動"));
  return out;
}
function listPage(main) {
  const names = Object.keys(S.servers);
  main.append(el("div", { class: "head" }, el("h2", {}, "サーバー"), txt(`(${names.length})`, "muted"), el("div", { class: "grow" }),
    can("admin") ? el("button", { class: "pri", onclick: () => (location.hash = "#/create") }, "+ 新しいサーバー") : null));
  if (!names.length) main.append(el("div", { class: "card muted" }, can("admin") ? "サーバーがありません。「+ 新しいサーバー」から作れます。" : "見られるサーバーがありません。PC の管理者に頼んでください。"));
  for (const n of names) {
    const s = S.servers[n];
    const be = s.kind && s.kind.edition === "be";
    main.append(el("div", { class: "card srv", onclick: () => (location.hash = "#/s/" + enc(n)) },
      el("div", { class: "ico" + (be ? " be" : "") }, (typeLabel(s)[0] || "?").toUpperCase()),
      el("div", { class: "grow" }, el("div", { class: "row wrap" }, el("b", {}, n), el("span", { class: "pill " + s.state }, s.state_label)),
        el("div", { class: "muted" }, [typeLabel(s), `${(s.online || []).length}/${s.max_players ?? "-"}人`, s.mem_mb != null ? "メモリ " + fmtMB(s.mem_mb) + (s.xmx_mb ? "/" + fmtMB(s.xmx_mb) : "") : null].filter(Boolean).join(" ・ "))),
      el("div", { class: "row" }, stateActions(s).slice(0, 1))));
  }
}

// ================= サーバーの詳細 =================
const TABS = [["dash", "ダッシュボード"], ["console", "コンソール"], ["players", "プレイヤー"], ["worlds", "ワールド"], ["plugins", "プラグイン"],
  ["backups", "バックアップ"], ["schedules", "スケジュール"], ["monitor", "モニター"], ["settings", "設定"], ["ports", "ポート"]];
let headBox = null;
function updateHead() {
  if (!headBox) return;
  const s = S.servers[headBox.name];
  if (!s) return;
  const a = s.allowed_actions || [];
  headBox.box.replaceChildren(el("h2", {}, s.name), el("span", { class: "pill " + s.state }, s.state_label), txt(typeLabel(s), "muted"), el("div", { class: "grow" }),
    el("div", { class: "row acts" }, ...stateActions(s),
      can("admin") && a.includes("kill") ? el("button", { class: "dan", onclick: async () => { if (confirm(`「${s.name}」を強制終了します。保存されていない変更は失われます。`)) run(api("POST", `/servers/${enc(s.name)}/kill`, { confirm: true }), "強制終了しました"); } }, "強制終了") : null));
}
function detailPage(main, name, tab) {
  const s = S.servers[name];
  const box = el("div", { class: "head" });
  headBox = { name, box };
  updateHead();
  const kind = s.kind || {};
  const tabs = TABS.filter(([k]) => {
    if (k === "plugins") return kind.addons || kind.key === "bds";
    if (k === "players" || k === "worlds") return !kind.proxy;
    return true;
  });
  const label = (k, l) => (k === "plugins" ? (kind.key === "bds" ? "Addon" : kind.addon_label || l) : l);
  main.append(box, el("div", { class: "tabs" }, tabs.map(([k, l]) => el("a", { class: k === tab ? "on" : "", href: `#/s/${enc(name)}/${k}` }, label(k, l)))));
  const body = el("div", { class: "col" });
  main.append(body);
  const f = { dash: dashTab, console: consoleTab, players: playersTab, worlds: worldsTab, plugins: kind.key === "bds" ? packsTab : pluginsTab,
    backups: backupsTab, schedules: schedulesTab, monitor: monitorTab, settings: settingsTab, ports: portsTab, more: moreTab }[tab] || dashTab;
  f(body, s).catch((e) => body.append(el("div", { class: "err" }, e.message)));
}
async function moreTab(body, s) {
  body.append(el("div", { class: "card list" }, TABS.filter(([k]) => !["console", "players"].includes(k)).map(([k, l]) =>
    el("a", { class: "item", href: `#/s/${enc(s.name)}/${k}`, style: "color:var(--text)" }, l))));
}

async function dashTab(body, s) {
  const pub = s.public || {};
  if (s.kind && s.kind.key === "bds") {
    const u = await api("GET", `/servers/${enc(s.name)}/bds-update`).catch(() => null);
    if (u && u.available) body.append(el("div", { class: "card row wrap" },
      el("div", { class: "grow" }, el("b", {}, `新しいバージョンがあります: ${u.latest}`), el("div", { class: "muted small" }, `今は ${u.current}。統合版はクライアントとサーバーのバージョンが違うと入れません。`)),
      can("admin") ? el("button", { class: "pri", disabled: u.updating, onclick: async () => {
        if (!confirm(u.online ? `${u.online} 人が遊んでいます。止めて ${u.latest} にアップデートしますか?` : `${u.latest} にアップデートします(先にバックアップを作ります)。`)) return;
        const j = await run(api("POST", `/servers/${enc(s.name)}/bds-update`, { force: !!u.online }), "アップデートしています…");
        S.onJob = (job) => { if (j && job.id === j.job.id && job.state !== "running") { toast(job.state === "done" ? job.stage : job.message || "できませんでした"); render(); } };
      } }, u.updating ? "アップデートしています…" : "アップデートする") : null));
  }
  body.append(el("div", { class: "stat" },
    stat("状態", s.state_label), stat("プレイヤー", `${(s.online || []).length} / ${s.max_players ?? "-"}`),
    stat("メモリ", s.mem_mb != null ? fmtMB(s.mem_mb) + (s.xmx_mb ? " / " + fmtMB(s.xmx_mb) : "") : "-"), stat("CPU", s.cpu != null ? s.cpu + " %" : "-")));
  const rows = [["LAN", pub.lan], ["IPv4", pub.v4], ["IPv6", pub.v6]].filter((x) => x[1]);
  body.append(el("div", { class: "card" }, el("h3", {}, "参加用アドレス"),
    rows.length ? rows.map(([k, v]) => el("div", { class: "row" }, txt(k, "muted"), el("b", { class: "grow" }, v),
      el("button", { class: "sm", onclick: () => navigator.clipboard && navigator.clipboard.writeText(v).then(() => toast("コピーしました")) }, "コピー")))
      : el("div", { class: "muted" }, `ポート ${s.port}`)));
  if ((s.online || []).length) body.append(el("div", { class: "card" }, el("h3", {}, "オンライン"), el("div", {}, s.online.join("、"))));
}
const stat = (k, v) => el("div", { class: "card" }, txt(k, "muted"), el("b", {}, v));

async function consoleTab(body, s) {
  const box = el("div", { class: "console" });
  const d = await api("GET", `/servers/${enc(s.name)}/console?lines=500`);
  const add = (t, level, prev) => {
    const cls = prev ? "prev" : t.startsWith("[MCSM]") ? "MCSM" : level || (/\b(WARN|WARNING)\b/.test(t) ? "WARN" : /\b(ERROR|SEVERE)\b/.test(t) ? "ERROR" : "");
    const stick = box.scrollTop + box.clientHeight >= box.scrollHeight - 30;
    box.append(el("div", { class: cls }, t));
    while (box.childNodes.length > 3000) box.firstChild.remove();
    if (stick) box.scrollTop = box.scrollHeight;
  };
  if (d.previous && d.lines.length) add("— 前回の起動のログ —", "", true);
  d.lines.forEach((t) => add(t, "", d.previous));
  S.consoleView = { server: s.name, add };
  body.append(box);
  if (can("operator")) {
    const inp = el("input", { placeholder: "コマンド(例: say こんにちは)", autocapitalize: "off" });
    const send = () => { const t = inp.value.trim(); if (!t) return; inp.value = ""; run(api("POST", `/servers/${enc(s.name)}/command`, { text: t })); };
    inp.addEventListener("keydown", (e) => e.key === "Enter" && send());
    body.append(el("div", { class: "row" }, inp, el("button", { class: "pri", onclick: send }, "送信")));
  }
  setTimeout(() => (box.scrollTop = box.scrollHeight), 0);
}

async function playersTab(body, s) {
  const d = await api("GET", `/servers/${enc(s.name)}/players`);
  const bds = d.style === "bds";
  const act = (action, target, reason) => run(api("POST", `/servers/${enc(s.name)}/players`, { action, target, reason: reason || "" }), "しました").then(() => render());
  const op = can("operator");
  const online = el("div", { class: "card list" }, el("h3", {}, `オンライン(${d.online.length})`),
    d.online.length ? d.online.map((n) => el("div", { class: "item" }, el("b", { class: "grow" }, n), op ? el("div", { class: "row wrap" },
      el("button", { class: "sm", onclick: () => act("op", n) }, "OP"),
      el("button", { class: "sm", onclick: () => { const r = prompt("キックの理由(なくてもよい)", ""); if (r !== null) act("kick", n, r); } }, "キック"),
      bds ? null : el("button", { class: "sm dan", onclick: () => { const r = prompt(`${n} をBANします。理由(なくてもよい)`, ""); if (r !== null) act("ban", n, r); } }, "BAN")) : null))
      : el("div", { class: "muted" }, d.running ? "だれもいません" : "サーバーが止まっています"));
  body.append(online);
  const section = (title, items, removeAct, addAct, addLabel) => {
    const inp = el("input", { placeholder: bds || d.style === "txt" ? "ゲーマータグ" : "プレイヤー名", autocapitalize: "off" });
    return el("div", { class: "card list" }, el("h3", {}, `${title}(${items.length})`),
      items.map((i) => el("div", { class: "item" }, el("span", { class: "grow" }, i.name || i.ip, i.reason ? txt("  " + i.reason, "muted") : null),
        op ? el("button", { class: "sm", onclick: () => act(removeAct, i.name || i.ip) }, "外す") : null)),
      op && addAct ? el("div", { class: "row", style: "margin-top:8px" }, inp, el("button", { onclick: () => inp.value.trim() && act(addAct, inp.value.trim()) }, addLabel)) : null);
  };
  body.append(section("OP", d.ops, "deop", "op", "OPにする"));
  body.append(section(bds ? "許可リスト(Allowlist)" : "ホワイトリスト", d.whitelist, "whitelist_remove", "whitelist_add", "追加"));
  if (!bds) body.append(section("BAN", d.bans, "pardon", "ban", "BANする"));
}

async function worldsTab(body, s) {
  const d = await api("GET", `/servers/${enc(s.name)}/worlds`);
  const adm = can("admin");
  const be = s.kind && s.kind.edition === "be";
  body.append(el("div", { class: "card list" }, el("h3", {}, "ワールド"),
    d.worlds.map((w) => {
      const prog = el("div", { class: "prog hidden" }, el("div", { class: "muted small" }), el("div", { class: "bar" }, el("i")));
      const dl = adm && w.exists ? el("button", { class: "sm", onclick: () => exportWorld(s, w.name, dl, prog) }, "ダウンロード") : null;
      return el("div", { class: "item wrap" },
        el("div", { class: "grow" }, el("b", {}, w.name), w.active ? txt(" 使用中", "pill RUNNING") : null,
          el("div", { class: "muted" }, w.exists ? `${fmtSize(w.size)} ・ ${fmtTime(w.mtime)}` : "まだ作られていません(次の起動で作られます)")),
        prog, dl,
        adm && !w.active ? el("button", { class: "sm", onclick: () => run(api("POST", `/servers/${enc(s.name)}/worlds/active`, { world: w.name }), "次の起動からこのワールドを使います").then(render) }, "使う") : null);
    }),
    adm ? el("div", { class: "muted small", style: "margin-top:6px" }, "ダウンロードは zip に書き出してから始まります。動いているサーバーは、書き出しの間だけ保存を止めます。") : null));
  if (!adm) return;
  body.append(worldUploadCard(s, be));
  const n = el("input", { placeholder: "新しいワールドの名前" }), seed = el("input", { placeholder: "シード(なくてもよい)" });
  body.append(el("div", { class: "card" }, el("h3", {}, "新しいワールド"), el("div", { class: "muted" }, "今のワールドは残ります。次の起動で作られます。"),
    el("div", { class: "row wrap", style: "margin-top:8px" }, n, seed, el("button", { class: "pri", onclick: () => n.value.trim() && run(api("POST", `/servers/${enc(s.name)}/worlds/new`, { world: n.value.trim(), seed: seed.value }), "新しいワールドにしました").then(render) }, "作る"))));
}
// 仕事(取り込み・書き出し)が終わるまで見守る。画面が描き直されても止まらないよう、お知らせではなく問い合わせで
async function waitJob(id, onProgress) {
  for (;;) {
    await new Promise((r) => setTimeout(r, 800));
    let j;
    try { j = (await api("GET", "/jobs")).jobs.find((x) => x.id === id); } catch (e) { if (e.status === 401) throw e; continue; }
    if (!j) return { state: "error", message: "仕事が見つかりません" };
    if (j.state !== "running") return j;
    if (onProgress) onProgress(j);
  }
}
async function exportWorld(s, world, btn, prog) {
  btn.disabled = true;
  prog.classList.remove("hidden");
  const [label, bar] = [prog.children[0], prog.children[1].firstChild];
  label.textContent = "書き出しの準備…";
  let r;
  try {
    const x = await fetch(`/web/api/export/${enc(s.name)}/world`, { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json", "X-MCSM": "1" }, body: JSON.stringify({ world }) });
    r = await x.json().catch(() => ({}));
    if (!x.ok) throw new Error(r.message || "書き出せませんでした");
  } catch (e) { alert(e.message); btn.disabled = false; prog.classList.add("hidden"); return; }
  const job = await waitJob(r.job.id, (j) => { if (j.percent != null) { label.textContent = `書き出し中… ${j.percent}%`; bar.style.width = j.percent + "%"; } });
  {
    btn.disabled = false;
    prog.classList.add("hidden");
    if (job.state === "done") { toast("ダウンロードを始めます"); location.href = r.download; }
    else alert(job.message || "書き出せませんでした");
  }
}
function worldUploadCard(s, be) {
  const running = !["STOPPED", "CRASHED"].includes(s.state);
  const file = el("input", { type: "file", accept: ".zip,.mcworld", class: "hidden" });
  const pick = el("b", {}, "ファイルをここに置くか、押して選ぶ");
  const zone = el("label", { class: "drop" }, file, pick, txt(be ? "統合版: .mcworld / zip ・ 2GB まで" : "Java版: ワールドの zip ・ 2GB まで", "muted"));
  const name = el("input", { placeholder: "ワールドの名前(フォルダ名)" });
  const now = el("input", { type: "checkbox", checked: !running, disabled: running });
  const go = el("button", { class: "pri" }, "アップロード");
  const prog = el("div", { class: "uprog hidden" });
  let chosen = null;
  const choose = (f) => {
    if (!f) return;
    if (!/\.(zip|mcworld)$/i.test(f.name)) { alert("zip か .mcworld のファイルを選んでください"); return; }
    if (f.size > 2 * 1024 ** 3) { alert("ファイルが大きすぎます(2GBまで)"); return; }
    chosen = f;
    pick.textContent = `${f.name}(${fmtSize(f.size)})`;
    if (!name.value.trim()) name.value = f.name.replace(/\.(zip|mcworld)$/i, "").replace(/[\\/:*?"<>|]/g, "_");
  };
  file.addEventListener("change", () => choose(file.files[0]));
  zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("on"); });
  zone.addEventListener("dragleave", () => zone.classList.remove("on"));
  zone.addEventListener("drop", (e) => { e.preventDefault(); zone.classList.remove("on"); choose(e.dataTransfer.files[0]); });
  go.addEventListener("click", () => {
    if (!chosen) { alert("ファイルを選んでください"); return; }
    if (!name.value.trim()) { alert("ワールドの名前を入れてください"); return; }
    const xhr = new XMLHttpRequest();
    const label = el("span", {}, `${chosen.name} を送っています`), pct = txt("", "muted"), bar = el("i");
    const stop = el("button", { class: "sm", onclick: () => xhr.abort() }, "やめる");
    const note = txt("送り終わると PC で取り込み(展開)が始まります。画面は閉じないでください", "muted small");
    prog.replaceChildren(el("div", { class: "row wrap", style: "justify-content:space-between" }, label, pct), el("div", { class: "bar" }, bar),
      el("div", { class: "row wrap", style: "justify-content:space-between" }, note, stop));
    prog.classList.remove("hidden");
    go.disabled = true;
    const done = (msg) => { go.disabled = false; if (msg) alert(msg); };
    xhr.upload.onprogress = (e) => {
      if (!e.lengthComputable) return;
      const p = Math.round((e.loaded / e.total) * 100);
      pct.textContent = `${fmtSize(e.loaded)} / ${fmtSize(e.total)} ・ ${p}%`;
      bar.style.width = p + "%";
    };
    xhr.onabort = () => { prog.classList.add("hidden"); done(); toast("やめました"); };
    xhr.onerror = () => { prog.classList.add("hidden"); done("送れませんでした(つながりが切れました)"); };
    xhr.onload = async () => {
      let d = {};
      try { d = JSON.parse(xhr.responseText); } catch (_) { /* 空 */ }
      if (xhr.status === 401) { boot(); return; }
      if (xhr.status !== 200) { prog.classList.add("hidden"); done(d.message || "送れませんでした"); return; }
      stop.remove();
      label.textContent = "PC で取り込んでいます";
      note.textContent = "";
      const job = await waitJob(d.job.id, (j) => { if (j.percent != null) { pct.textContent = j.percent + "%"; bar.style.width = j.percent + "%"; } });
      {
        if (job.state === "done") { toast(now.checked ? "取り込んで、使うワールドにしました" : "取り込みました"); render(); }
        else { prog.classList.add("hidden"); done(job.message || "取り込めませんでした"); }
      }
    };
    xhr.open("POST", `/web/api/upload/${enc(s.name)}/world?filename=${enc(chosen.name)}&name=${enc(name.value.trim())}&activate=${now.checked ? 1 : 0}`);
    xhr.setRequestHeader("X-MCSM", "1");
    xhr.send(chosen);
  });
  return el("div", { class: "card col" }, el("h3", {}, "ワールドをアップロード"), zone,
    el("div", { class: "row wrap", style: "align-items:flex-end" },
      el("div", { style: "flex:1 1 240px;max-width:320px" }, el("label", { class: "f" }, "ワールドの名前(フォルダ名)"), name),
      el("label", { class: "row", style: "min-height:40px" }, now, "上げたらすぐ使う"), go),
    el("div", { class: "muted small" }, running ? "サーバーが動いているので、取り込みだけします。止めてから「使う」を押してください。" : "「すぐ使う」は、サーバーが停止中のときだけ選べます。"),
    prog);
}

async function pluginsTab(body, s) {
  S.plugWhich = S.plugWhich || {};
  const mods = S.plugWhich[s.name] === "mods"; // ハイブリッド(Mohist・Arclight)の Mod 側
  const d = await api("GET", `/servers/${enc(s.name)}/plugins${mods ? "?which=mods" : ""}`);
  const wb = (b) => (mods ? { ...b, which: "mods" } : b);
  const word = d.addon_label || "プラグイン";
  if (d.vanilla) { body.append(el("div", { class: "card muted" }, "このサーバーはプラグイン・Mod を使えません(Vanilla)。")); return; }
  const adm = can("admin");
  const ext = mods ? ".jar" : (s.kind && s.kind.addon_ext) || ".jar";
  const seg = d.hybrid ? el("div", { class: "seg" }, [["plugins", "プラグイン"], ["mods", "Mod"]].map(([k, l]) =>
    el("button", { class: (k === "mods") === mods ? "on" : "", onclick: () => { S.plugWhich[s.name] = k; render(); } }, l))) : null;
  if (seg && !adm) body.append(el("div", { class: "row wrap" }, seg));
  if (adm) body.append(el("div", { class: "row wrap" }, seg, el("div", { class: "grow" }),
    uploadButton(s, "plugin", ext, `+ ファイルから追加(${ext})`, mods ? "&which=mods" : ""),
    d.sources && d.sources.length ? el("button", { class: "pri", onclick: () => marketModal(s, d) }, "探して入れる") : null));
  if (d.running) body.append(el("div", { class: "notice" }, "変更はサーバーの再起動から反映されます。"));
  body.append(el("div", { class: "card list" }, el("h3", {}, `${word}(${d.plugins.length})`),
    d.plugins.length ? d.plugins.map((p) => el("div", { class: "item" },
      el("div", { class: "grow" }, el("b", {}, p.name || p.file), p.version ? txt("  " + p.version, "muted") : null, el("div", { class: "muted small" }, p.file)),
      adm ? el("label", { class: "row small" }, el("input", { type: "checkbox", checked: p.enabled, onchange: (e) => run(api("POST", `/servers/${enc(s.name)}/plugins/toggle`, wb({ file: p.file, enabled: e.target.checked })), e.target.checked ? "有効にしました" : "無効にしました") }), "有効") : txt(p.enabled ? "有効" : "無効", "muted"),
      adm ? el("button", { class: "sm dan", onclick: () => confirm(`${p.name || p.file} を削除します(ごみ箱へ)。`) && run(api("POST", `/servers/${enc(s.name)}/plugins/delete`, wb({ file: p.file })), "削除しました").then(render) }, "削除") : null))
      : el("div", { class: "muted" }, "入っていません")));
}
function uploadButton(s, kind, accept, label, extra = "") {
  const f = el("input", { type: "file", accept, class: "hidden" });
  f.addEventListener("change", async () => {
    const file = f.files[0];
    if (!file) return;
    toast("送っています…");
    const r = await fetch(`/web/api/upload/${enc(s.name)}/${kind}?filename=${enc(file.name)}${extra}`, { method: "POST", credentials: "same-origin", headers: { "X-MCSM": "1" }, body: file });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) alert(d.message || "送れませんでした"); else { toast("入れました"); render(); }
  });
  return el("span", {}, f, el("button", { onclick: () => f.click() }, label));
}
async function marketModal(s, pd) {
  const sources = [...pd.sources, ...(pd.hangar && pd.sources.includes("modrinth") ? ["hangar"] : [])];
  const src = el("select", {}, sources.map((k) => el("option", { value: k }, { modrinth: "Modrinth", hangar: "Hangar", poggit: "Poggit(保管庫)" }[k])));
  const q = el("input", { placeholder: "探す言葉" });
  const out = el("div", { class: "list" });
  const search = async () => {
    out.replaceChildren(el("div", { class: "muted" }, "探しています…"));
    try {
      const r = await api("GET", `/servers/${enc(s.name)}/market/search?source=${src.value}&q=${enc(q.value)}${pd.which === "mods" ? "&which=mods" : ""}`);
      out.replaceChildren(...(r.results.length ? r.results.map((p) => el("div", { class: "item" },
        el("div", { class: "grow" }, el("b", {}, p.title), txt(`  ${p.author || ""} ・ ${(p.downloads || 0).toLocaleString()}`, "muted"), el("div", { class: "muted small" }, p.description || "")),
        p.installed ? txt("入っています", "muted") : el("button", { class: "sm pri", onclick: async (e) => {
          e.target.disabled = true;
          const j = await run(api("POST", `/servers/${enc(s.name)}/market/install`, { targets: [{ source: src.value, id: p.id }], ...(pd.which === "mods" ? { which: "mods" } : {}) }));
          e.target.textContent = "入れています…";
          S.onJob = (job) => { if (job.id === j.job.id && job.state !== "running") { e.target.textContent = job.state === "done" ? "入れました" : "失敗"; if (job.state !== "done") alert(job.message); } };
        } }, "入れる"))) : [el("div", { class: "muted" }, "見つかりませんでした")]));
    } catch (e) { out.replaceChildren(el("div", { class: "err" }, e.message)); }
  };
  q.addEventListener("keydown", (e) => e.key === "Enter" && search());
  const body = el("div", { class: "col" }, el("div", { class: "row" }, src, q, el("button", { onclick: search }, "探す")),
    src.value === "poggit" ? el("div", { class: "notice" }, "Poggit は保管庫(新しい更新なし)。このサーバーの PocketMine で動くものだけ出します。") : null, out);
  search();
  await modal("探して入れる", body, []);
  render();
}

async function packsTab(body, s) {
  const d = await api("GET", `/servers/${enc(s.name)}/packs`);
  const kind = S.packKind || "resource";
  const adm = can("admin");
  const seg = el("div", { class: "seg" }, [["resource", "リソースパック"], ["behavior", "ビヘイビアーパック"]].map(([k, l]) =>
    el("button", { class: k === kind ? "on" : "", onclick: () => { S.packKind = k; render(); } }, l)));
  const word = kind === "resource" ? "リソースパック" : "ビヘイビアーパック";
  body.append(el("div", { class: "row wrap" }, seg, el("div", { class: "grow" }), adm ? uploadButton(s, "pack", ".mcpack,.mcaddon,.zip", `+${word}を追加`) : null));
  if (kind === "resource") body.append(el("div", { class: "card row" }, el("b", { class: "grow" }, "リソースパックを強制する"),
    el("input", { type: "checkbox", checked: d.required, disabled: !adm, onchange: (e) => run(api("PUT", `/servers/${enc(s.name)}/packs/required`, { required: e.target.checked }), "変えました") })));
  const items = d[kind] || [];
  if (items.some((p) => p.warn)) body.append(el("div", { class: "notice" }, "⚠ のパックは、ワールドの実験的機能がオンでないと動きません。"));
  body.append(el("div", { class: "card list" }, el("h3", {}, `${word}(${items.length})`),
    items.length ? items.map((p) => el("div", { class: "item" },
      el("div", { class: "grow" }, el("b", {}, p.name), txt("  " + p.version, "muted"), el("div", { class: "muted small" }, p.description)),
      el("input", { type: "checkbox", checked: p.enabled, disabled: !adm, onchange: (e) => run(api("POST", `/servers/${enc(s.name)}/packs/toggle`, { kind, folder: p.file, enabled: e.target.checked }), "変えました") }),
      adm ? el("button", { class: "sm dan", onclick: () => confirm(`${p.name} を削除します(ごみ箱へ)。`) && run(api("POST", `/servers/${enc(s.name)}/packs/delete`, { kind, folder: p.file }), "削除しました").then(render) }, "削除") : null))
      : el("div", { class: "muted" }, "入っていません")));
}

async function backupsTab(body, s) {
  const d = await api("GET", `/servers/${enc(s.name)}/backups`);
  if (can("operator")) {
    const note = el("input", { placeholder: "メモ(なくてもよい)" });
    body.append(el("div", { class: "row" }, note, el("button", { class: "pri", onclick: async () => {
      const j = await run(api("POST", `/servers/${enc(s.name)}/backups`, { note: note.value }), "バックアップを始めました");
      S.onJob = (job) => { if (job.id === (j.job && j.job.id) && job.state !== "running") { toast(job.message || "終わりました"); render(); } };
    } }, "今すぐバックアップ")));
  }
  body.append(el("div", { class: "card list" }, el("h3", {}, `バックアップ(${d.backups.length})`),
    d.backups.length ? d.backups.map((b) => el("div", { class: "item" },
      el("div", { class: "grow" }, el("b", {}, fmtTime(b.created_at)), txt(`  ${b.kind === "auto" ? "自動" : "手動"} ・ ${fmtSize(b.size)}`, "muted"), b.note ? el("div", { class: "muted small" }, b.note) : null),
      can("admin") ? el("button", { class: "sm", onclick: async () => {
        const v = prompt(`このバックアップに戻します。今のワールドは上書きされます。\n確認のため、サーバー名「${s.name}」を入力してください。`);
        if (v === null) return;
        const j = await run(api("POST", `/servers/${enc(s.name)}/backups/restore`, { backup_id: b.id, confirm_name: v }), "復元を始めました");
        S.onJob = (job) => { if (j.job && job.id === j.job.id && job.state !== "running") toast(job.message || "終わりました"); };
      } }, "復元") : null,
      can("admin") ? el("button", { class: "sm dan", onclick: () => confirm("このバックアップを削除します(ごみ箱へ)。") && run(api("POST", `/servers/${enc(s.name)}/backups/${enc(b.id)}/delete`, {}), "削除しました").then(render) }, "削除") : null))
      : el("div", { class: "muted" }, "まだありません")));
}

const DAYS = "月火水木金土日";
async function schedulesTab(body, s) {
  const d = await api("GET", `/servers/${enc(s.name)}/schedules`);
  const adm = can("admin");
  body.append(el("div", { class: "card list" }, el("h3", {}, `スケジュール(${d.tasks.length})`),
    d.tasks.length ? d.tasks.map((t) => el("div", { class: "item" },
      el("div", { class: "grow" }, el("b", {}, `${t.when}  ${t.kind_label}`), el("div", { class: "muted small" }, t.summary + (t.next_run ? ` ・ 次: ${fmtTime(t.next_run)}` : ""))),
      adm ? el("input", { type: "checkbox", checked: t.enabled, onchange: (e) => run(api("PUT", `/servers/${enc(s.name)}/schedules/${t.id}`, { enabled: e.target.checked }), "変えました") }) : txt(t.enabled ? "有効" : "無効", "muted"),
      can("operator") ? el("button", { class: "sm", onclick: () => confirm("今すぐ実行します。") && run(api("POST", `/servers/${enc(s.name)}/schedules/${t.id}/run`), "実行しました") }, "今すぐ") : null,
      adm ? el("button", { class: "sm dan", onclick: () => confirm("このスケジュールを削除します。") && run(api("DELETE", `/servers/${enc(s.name)}/schedules/${t.id}`), "削除しました").then(render) }, "削除") : null))
      : el("div", { class: "muted" }, "ありません")));
  if (!adm) return;
  const kind = el("select", {}, [["restart", "再起動"], ["stop", "停止"], ["start", "起動"], ["command", "コマンド"]].map(([k, l]) => el("option", { value: k }, l)));
  const time = el("input", { type: "time", value: "04:00" });
  const cmd = el("input", { placeholder: "コマンド(例: say おはよう)" });
  const days = DAYS.split("").map((c, i) => el("label", { class: "row small" }, el("input", { type: "checkbox", checked: true, "data-d": i }), c));
  const notify = el("select", {}, [0, 1, 5, 10, 30].map((n) => el("option", { value: n }, n ? `${n}分前に通知` : "通知しない")));
  const cmdRow = el("div", {}, cmd), notRow = el("div", {}, notify);
  const sync = () => { cmdRow.classList.toggle("hidden", kind.value !== "command"); notRow.classList.toggle("hidden", !["stop", "restart"].includes(kind.value)); };
  kind.onchange = sync; sync();
  body.append(el("div", { class: "card col" }, el("h3", {}, "スケジュールを追加"), el("div", { class: "row wrap" }, kind, time), el("div", { class: "row wrap" }, days), cmdRow, notRow,
    el("button", { class: "pri", onclick: () => run(api("POST", `/servers/${enc(s.name)}/schedules`, {
      kind: kind.value, time: time.value, days: days.map((l) => l.firstChild).filter((c) => c.checked).map((c) => +c.dataset.d), command: cmd.value, notify_min: +notify.value,
    }), "追加しました").then(render) }, "追加")));
}

async function monitorTab(body, s) {
  const rng = S.monRange || "3600";
  const seg = el("div", { class: "seg" }, [["600", "10分"], ["3600", "1時間"], ["86400", "24時間"], ["start", "起動してから"]].map(([k, l]) =>
    el("button", { class: k === rng ? "on" : "", onclick: () => { S.monRange = k; render(); } }, l)));
  body.append(seg);
  const d = await api("GET", `/servers/${enc(s.name)}/metrics?range=${rng}`);
  const sm = d.summary || {};
  const v = (x, f) => (x ? `${f(x.now)}(平均 ${f(x.avg)}・最大 ${f(x.max)})` : "-");
  body.append(el("div", { class: "stat" }, stat("メモリ", v(sm.mem_mb, fmtMB)), stat("CPU", v(sm.cpu, (n) => n + "%")),
    stat("プレイヤー", v(sm.players, (n) => n + "人")), d.tps_supported ? stat("TPS", v(sm.tps, (n) => n)) : null));
  for (const [i, title, max] of [[2, "メモリ(MB)", d.xmx_mb], [1, "CPU(%)", 100], [3, "プレイヤー", null], ...(d.tps_supported ? [[4, "TPS", 20]] : [])]) {
    const c = el("canvas");
    body.append(el("div", {}, txt(title, "muted"), c));
    requestAnimationFrame(() => drawChart(c, d.points, d.t0, d.t1, i, max));
  }
}
function drawChart(c, pts, t0, t1, idx, max) {
  const w = (c.width = c.clientWidth * devicePixelRatio), h = (c.height = c.clientHeight * devicePixelRatio);
  const g = c.getContext("2d");
  const vals = pts.map((p) => p[idx]).filter((x) => x != null);
  const top = Math.max(max || 0, ...vals, 1) * 1.1;
  g.strokeStyle = "#262b35"; g.lineWidth = 1;
  for (let i = 1; i < 4; i++) { g.beginPath(); g.moveTo(0, (h * i) / 4); g.lineTo(w, (h * i) / 4); g.stroke(); }
  g.strokeStyle = "#34d399"; g.lineWidth = 2 * devicePixelRatio; g.beginPath();
  let first = true;
  for (const p of pts) {
    if (p[idx] == null) { first = true; continue; }
    const x = ((p[0] - t0) / (t1 - t0)) * w, y = h - (p[idx] / top) * h;
    first ? g.moveTo(x, y) : g.lineTo(x, y);
    first = false;
  }
  g.stroke();
  if (!vals.length) { g.fillStyle = "#6b7385"; g.font = `${13 * devicePixelRatio}px sans-serif`; g.fillText("記録がありません", 12 * devicePixelRatio, 24 * devicePixelRatio); }
}

async function settingsTab(body, s) {
  const d = await api("GET", `/servers/${enc(s.name)}/settings`);
  const adm = can("admin");
  if (!d.schema) { body.append(el("div", { class: "card muted" }, "このサーバーの設定は、PC の MCSM か設定ファイルで変えてください。")); }
  else if (!d.exists && d.schema === "pnx") { body.append(el("div", { class: "card muted" }, "pnx.yml は最初の起動で作られます。一度起動してから変更してください。")); }
  else {
    const inputs = {};
    for (const g of d.groups) {
      const items = d.items.filter((i) => i.group === g);
      if (!items.length) continue;
      const grid = el("div", { class: "form-grid" });
      for (const i of items) {
        let inp;
        if (i.kind === "bool") inp = el("input", { type: "checkbox", checked: i.value === "true" });
        else if (i.kind === "enum") inp = el("select", {}, i.options.map(([v, l]) => el("option", { value: v }, l)));
        else inp = el("input", { type: i.kind === "int" ? "number" : "text", min: i.min, max: i.max, maxlength: i.max_len });
        if (i.kind !== "bool") inp.value = i.value;
        inp.disabled = !adm;
        inputs[i.key] = [inp, i];
        grid.append(el("div", {}, el("div", {}, i.label), i.desc ? el("div", { class: "d" }, i.desc) : null), inp);
      }
      body.append(el("div", { class: "card" }, el("h3", {}, g), grid));
    }
    if (adm) body.append(el("div", { class: "row" }, el("div", { class: "grow" }), el("button", { class: "pri", onclick: async () => {
      const changes = {};
      for (const [k, [inp, i]] of Object.entries(inputs)) {
        const v = i.kind === "bool" ? String(inp.checked) : String(inp.value);
        if (v !== i.value) changes[k] = v;
      }
      if (!Object.keys(changes).length) return toast("変更はありません");
      const r = await run(api("POST", `/servers/${enc(s.name)}/properties`, { changes, fingerprint: d.fingerprint }), "保存しました");
      if (r.restart_needed) toast("保存しました。再起動すると反映されます。");
      render();
    } }, "保存")));
  }
  if (adm && d.launch && (d.kind || {}).runtime !== "native") {
    const xmx = el("input", { type: "number", min: 512, step: 256, value: d.launch.xmx_mb });
    body.append(el("div", { class: "card" }, el("h3", {}, "起動の設定"), el("div", { class: "form-grid" },
      el("div", {}, "最大メモリ(MB)"), xmx),
      el("div", { class: "row", style: "margin-top:10px" }, el("div", { class: "grow muted small" }, "Java の場所などは PC の MCSM で変えてください。"),
        el("button", { onclick: () => run(api("POST", `/servers/${enc(s.name)}/launch`, { xmx_mb: +xmx.value, xms_mb: Math.min(+xmx.value, d.launch.xms_mb) }), "保存しました") }, "保存"))));
  }
}

async function portsTab(body, s) {
  const d = await api("GET", `/servers/${enc(s.name)}/ports`);
  const adm = can("admin");
  body.append(el("div", { class: "card row" }, el("div", { class: "grow" }, el("b", {}, "自動開放(UPnP)"), el("div", { class: "muted small" }, "サーバーの状態に合わせて、ルーターのポートを開け閉めします。")),
    el("input", { type: "checkbox", checked: d.upnp, disabled: !adm, onchange: (e) => run(api("POST", `/servers/${enc(s.name)}/ports`, { upnp: e.target.checked }), "変えました") })));
  const ST = { open: "開いている", closed: "閉じている", error: "失敗" };
  const stText = (st) => (st ? `IPv4 ${ST[st.v4] || "-"} / IPv6 ${ST[st.v6] || "-"}` : "-");
  const head = el("tr", {}, ["名前", "ポート", "種類", "状態"].map((t) => el("th", {}, t)));
  const rows = d.ports.map((p) => el("tr", {}, el("td", {}, p.name), el("td", {}, String(p.port)), el("td", {}, p.proto), el("td", {}, stText(p.status))));
  body.append(el("div", { class: "card" }, el("h3", {}, "使うポート"), el("table", {}, head, rows)));
  const ext = d.external;
  const res = el("div", { class: "muted" }, ext ? Object.entries(ext).filter(([k]) => ["v4", "v6"].includes(k)).map(([k, v]) => `${k === "v4" ? "IPv4" : "IPv6"} ${v.ip || ""} ${v.ok ? "✅" : "❌"}`).join("  ") : "まだ確かめていません");
  body.append(el("div", { class: "card" }, el("h3", {}, "外から入れるか"), res, adm ? el("button", { style: "margin-top:8px", onclick: () => run(api("POST", `/servers/${enc(s.name)}/ports/check`, {}), "確かめました").then(render).catch(() => {}) }, "接続テスト") : null));
  body.append(el("div", { class: "muted small" }, "Windows ファイアウォールの設定は、PC の MCSM から行ってください(PC で管理者の確認が出るため)。"));
}

// ================= 新しいサーバー(管理者)=================
async function createPage(main) {
  const st = { ed: "je", type: "paper" };
  main.append(el("div", { class: "head" }, el("h2", {}, "新しいサーバー")));
  const body = el("div", { class: "col" });
  main.append(body);
  const defaults = await api("GET", "/create/defaults");
  const draw = async () => {
    body.replaceChildren();
    const seg = el("div", { class: "seg" }, [["je", "Java版"], ["be", "統合版"]].map(([k, l]) =>
      el("button", { class: k === st.ed ? "on" : "", onclick: () => { st.ed = k; st.type = TYPES.find((t) => t[0] === k)[1]; draw(); } }, l)));
    body.append(seg, el("div", { class: "types" }, TYPES.filter((t) => t[0] === st.ed).map(([, k, l, dsc]) =>
      el("div", { class: "typecard" + (k === st.type ? " on" : ""), onclick: () => { st.type = k; draw(); } }, el("b", {}, l), el("div", { class: "muted small" }, dsc)))));
    const ver = el("select", {}, el("option", {}, "読み込み中…"));
    const snap = el("input", { type: "checkbox" });
    const name = el("input", { placeholder: "サーバー名" });
    const be = st.ed === "be";
    const port = el("input", { type: "number", value: be ? defaults.port_be : defaults.port });
    const mem = el("input", { type: "number", value: 2048, step: 256, min: 512 });
    const players = el("input", { type: "number", value: be ? 10 : 20, min: 1 });
    const motd = el("input", { placeholder: be ? "サーバー一覧に出る名前" : "サーバー一覧で名前の下に出る文" });
    const agreeInfo = AGREE[st.type] || (NO_AGREE.includes(st.type) ? null : ["Minecraft EULA(利用規約)", "https://aka.ms/MinecraftEULA"]);
    const agree = el("input", { type: "checkbox" });
    const javaBox = el("div", { class: "muted" });
    const e = el("div", { class: "err" });
    const loadVers = async () => {
      ver.replaceChildren(el("option", {}, "読み込み中…"));
      try {
        const d = await api("GET", `/catalog/${st.type}?snapshots=${snap.checked}`);
        const bds = st.type === "bds", newest = bds ? (d.versions.find((v) => v.stable) || {}).id : null;
        ver.replaceChildren(...d.versions.map((v) => el("option", { value: v.id }, v.id === "latest" ? "最新" : v.id + (v.id === newest ? "(最新)" : v.stable ? "" : bds ? "(プレビュー版)" : "(開発版)"))));
        if (newest) ver.value = newest;
        if (st.type === "bds") ver.append(el("option", { value: "__custom__" }, "バージョン番号を入力…"));
        checkJava();
      } catch (x) { ver.replaceChildren(); e.textContent = x.message; }
    };
    const checkJava = async () => {
      if (NO_JAVA.includes(st.type)) { javaBox.textContent = st.type === "pocketmine" ? "PocketMine 公式の PHP を一緒に入れます。" : "Java はいりません。"; st.java = null; return; }
      javaBox.textContent = "Java を確かめています…";
      const j = await api("GET", `/java?version=${enc(ver.value)}&type=${st.type}`);
      st.java = j.chosen;
      st.javaMajor = j.download_major;
      javaBox.replaceChildren(j.chosen ? `Java ${j.chosen.major} を使います。` : `合う Java(${j.download_major || j.required || ""})がありません。`,
        j.chosen ? "" : el("button", { class: "sm", style: "margin-left:8px", onclick: async (ev) => {
          ev.target.disabled = true; ev.target.textContent = "ダウンロード中…";
          const r = await run(api("POST", "/java/download", { major: j.download_major }));
          S.onJob = (job) => { if (r.job && job.id === r.job.id && job.state !== "running") { if (job.state === "done") checkJava(); else { alert(job.message); ev.target.disabled = false; } } };
        } }, `Java ${j.download_major} をダウンロード`));
    };
    ver.onchange = () => {
      if (ver.value === "__custom__") {
        const v = prompt("使うバージョンの番号(例: 1.21.50.07)。参加する人のマイクラと同じにしてください。");
        if (v && /^\d+\.\d+\.\d+(\.\d+)?$/.test(v.trim())) { ver.insertBefore(el("option", { value: v.trim() }, v.trim() + "(番号で指定)"), ver.lastChild); ver.value = v.trim(); } else ver.selectedIndex = 0;
      }
      checkJava();
    };
    snap.onchange = loadVers;
    const create = async () => {
      e.textContent = "";
      if (!name.value.trim()) { e.textContent = "サーバー名を入れてください"; return; }
      if (agreeInfo && !agree.checked) { e.textContent = "同意すると作成できます"; return; }
      if (!NO_JAVA.includes(st.type) && !st.java) { e.textContent = "このままでは作成できません。Java をダウンロードしてください。"; return; }
      const b = { name: name.value.trim(), server_type: st.type, version: ver.value, port: +port.value, xmx_mb: +mem.value, xms_mb: Math.min(1024, +mem.value),
        max_players: +players.value, motd: motd.value, eula: true, java_path: st.java ? st.java.path : null, java_major: st.java ? st.java.major : null,
        prepare: ["spigot", "craftbukkit"].includes(st.type) ? "build" : "", port_v6: ["bds", "pocketmine"].includes(st.type) ? +port.value + 1 : null };
      try {
        const r = await api("POST", "/servers/create", b);
        const prog = el("div", { class: "notice" }, "作っています…");
        body.append(prog);
        S.onJob = (job) => {
          if (!r.job || job.id !== r.job.id) return;
          prog.textContent = `${job.stage || ""} ${job.percent != null ? job.percent + "%" : ""}`;
          if (job.state === "done") { toast("作りました"); loadServers().then(() => (location.hash = "#/s/" + enc(b.name))); }
          else if (job.state !== "running") { prog.remove(); e.textContent = job.message || "作れませんでした"; }
        };
      } catch (x) { e.textContent = x.message; }
    };
    body.append(el("div", { class: "card" }, el("div", { class: "form-grid" },
      el("div", {}, "バージョン"), el("div", { class: "row" }, ver, st.type === "bungeecord" || st.type === "waterdogpe" ? null : el("label", { class: "row small" }, snap, st.type === "bds" ? "プレビュー版" : "開発版")),
      el("div", {}, "サーバー名"), name,
      ["velocity", "bungeecord", "waterdogpe"].includes(st.type) ? null : el("div", {}, be ? "ポート(UDP)" : "ポート"), ["velocity", "bungeecord", "waterdogpe"].includes(st.type) ? null : port,
      st.type === "bds" ? null : el("div", {}, "メモリ(MB)"), st.type === "bds" ? null : mem,
      el("div", {}, "最大人数"), players, el("div", {}, "説明"), motd,
      el("div", {}, NO_JAVA.includes(st.type) ? "必要なもの" : "Java"), javaBox)),
      agreeInfo ? el("div", { class: "card row" }, el("label", { class: "row grow" }, agree, `${agreeInfo[0]} を読んで、同意します`), el("a", { href: agreeInfo[1], target: "_blank", rel: "noopener" }, "開く")) : null,
      e, el("div", { class: "row" }, el("div", { class: "grow" }), el("button", { class: "pri", onclick: create }, "作成")));
    loadVers();
  };
  draw();
}

boot();
