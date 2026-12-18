/* サーバーの中のタブ: 設定(Windows 版の settings_tab と同じ「ゲーム・サーバー情報・起動・ポート」の並び)。
   PC の中の場所を指定する操作(Java の「パスを指定…」)と Windows ファイアウォール・Tailscale は作らない(PC だけ)。
   まとめて保存する設定は、みな saveEdit を通す。ほかの人と重なったら showConflict を出す(設計 5.4)。 */
import { api, el, modal, state, toast } from "./core.js";
import { JVM_ADDONS, ago, can, changedOnly, jvmPresets, memMb, memSplit, parentOf, routeHash } from "./logic.js";
import { applyOnline } from "./shell.js";
import { watchJob } from "./tab_files.js";
import { copyText, lanAddress } from "./tab_live.js";

const enc = encodeURIComponent;
const srv = (name) => state.servers[name] || {};
const para = (t) => el("p", {}, t);
const memo = { sec: "game" }; // 選んだ種類は画面を移っても覚えておく

// ================= 競合・保存(バックアップ・スケジュールもここを使う) =================
const shown = (v) => (v === undefined || v === null ? "(なし)" : Array.isArray(v) ? v.join(" ") || "(空)"
  : typeof v === "boolean" ? (v ? "オン" : "オフ") : String(v) === "" ? "(空)" : String(v));

// 「ほかの人が先に変えました」。"theirs"(読み直して自分の入力は捨てる)・"overwrite"(force で送り直す)・null(キャンセル)
export function showConflict(err, mine, labels = {}) {
  const det = (err.data && err.data.detail) || {};
  const last = det.last;
  const lines = (det.keys || []).map((k) => {
    const label = labels[k] || k;
    const ch = last && last.changes && last.changes[k];
    const when = ago(Date.now() / 1000 - last.at);
    const head = ch ? `${last.by} が ${when === "たった今" ? when : when + " に"}「${label}」を ${shown(ch[0])} → ${shown(ch[1])} に変えています。`
      : `「${label}」は、ほかの人が先に変えています。`;
    return el("li", {}, `${head}あなたは ${shown(mine[k])} にしようとしています。`);
  });
  return modal("ほかの人が先に変えました", el("ul", {}, lines),
    [{ text: "相手の内容を見る", value: () => "theirs" }, { text: "上書きする", cls: "dan", value: () => "overwrite" }]);
}

function saveFailed(e, labels) {
  const d = e.data && e.data.detail;
  if (e.status === 400 && d && typeof d === "object" && Object.keys(d).length) {
    modal("入力に問題があります", el("ul", {}, Object.entries(d).map(([k, v]) => el("li", {}, `${labels[k] || k}: ${v}`))), [{ text: "OK", value: () => null }]);
  } else toast(e.message);
  return null;
}

// 設定のまとまりを保存する(変えた項目と元の値を送る)。wrap: properties は {changes, base}、ほかは平らに並べる。
// 返す値: PC の返事 / "theirs"(呼ぶ側が読み直す) / null(変更なし・やめた・失敗)
export async function saveEdit(method, path, orig, edited, { wrap = false, labels = {} } = {}) {
  const { changes, base } = changedOnly(orig, edited);
  if (!Object.keys(changes).length) { toast("変更はありません"); return null; }
  const send = (force) => api(method, path, { ...(wrap ? { changes } : changes), base, ...(force ? { force: true } : {}) });
  try {
    return await send(false);
  } catch (e) {
    if (e.status !== 409) return saveFailed(e, labels);
    const keys = (e.data.detail || {}).keys;
    if (!(keys && keys.length) && e.data.error !== "conflict") { toast(e.message); return null; } // 競合以外の 409 は、そのまま知らせる
    const pick = keys && keys.length ? await showConflict(e, changes, labels) // 項目がない競合 = ファイルが MCSM の外で書き換えられた
      : await modal("設定ファイルが変更されています", para("設定ファイルが外で変更されています。読み込み直してください。"), [{ text: "読み込み直す", value: () => "theirs" }]);
    if (pick !== "overwrite") return pick;
    try { return await send(true); } catch (e2) { return saveFailed(e2, labels); }
  }
}

// ================= 小物 =================
const setRow = (title, desc, control) => el("div", { class: "srow" },
  el("div", {}, el("b", {}, title), desc ? el("div", { class: "muted small" }, desc) : null), control);
const card = (title, ...kids) => el("div", { class: "card set" }, title ? el("h3", {}, title) : null, ...kids);
const check = (on, label, onchange) => el("input", { type: "checkbox", role: "switch", checked: !!on, "aria-label": label, onchange });

// メモリの欄: [数字][MB/GB]。中では MB
export function memInput(mb, min, label, onChange) {
  const [v, u] = memSplit(mb);
  const num = el("input", { type: "number", min: 0, step: "any", value: v, "aria-label": label, oninput: onChange });
  const unit = el("select", { "aria-label": label + "の単位" }, ["MB", "GB"].map((x) => el("option", { value: x }, x)));
  unit.value = u;
  let last = u;
  unit.addEventListener("change", () => { // 単位を変えても量は変えない
    const m = memMb(+num.value || 0, last);
    last = unit.value;
    num.value = last === "GB" ? m / 1024 : m;
    onChange();
  });
  return { node: el("div", { class: "mem" }, num, unit), get: () => Math.max(min, memMb(+num.value || 0, unit.value)), valid: () => num.value.trim() !== "" && +num.value > 0, inputs: [num, unit] };
}

// 1 項目の入力。{ inp, get, set }。値はみな文字(server.properties と同じ)
function inputFor(it) {
  const v = String(it.value);
  let inp;
  if (it.kind === "bool" || (it.extra && (v === "true" || v === "false"))) {
    inp = el("input", { type: "checkbox", role: "switch", checked: v === "true" });
    return { inp, get: () => String(inp.checked), set: (x) => { inp.checked = x === "true"; }, ev: "change" };
  }
  if (it.kind === "enum") {
    inp = el("select", {}, it.options.map(([o, t]) => el("option", { value: o }, t)));
    if (!it.options.some(([o]) => o === v)) inp.append(el("option", { value: v }, `${v}(そのまま)`)); // 手で書いた値も消さない
    inp.value = v;
    return { inp, get: () => inp.value, set: (x) => { inp.value = x; }, ev: "change" };
  }
  const n = Number(v);
  const num = it.kind === "int" && v.trim() !== "" && Number.isInteger(n) && (it.min == null || n >= it.min) && (it.max == null || n <= it.max);
  inp = el("input", { type: num ? "number" : it.extra && it.key.includes("password") ? "password" : "text",
    min: num ? it.min : null, max: num ? it.max : null, maxlength: it.max_len || null, value: v, autocapitalize: "off" });
  if (it.kind === "int" && !num) { inp.classList.add("c-warn"); inp.title = `今の値は範囲外です(${it.min}〜${it.max})`; } // 勝手に丸めない
  return { inp, get: () => inp.value, set: (x) => { inp.value = x; }, ev: "input" };
}

const defText = (it) => {
  const d = String(it.default);
  if (it.kind === "bool") return d === "true" ? "オン" : "オフ";
  if (it.kind === "enum") return (it.options.find(([o]) => o === d) || [d, d])[1];
  return d === "" ? "(空)" : d;
};

// ================= ゲーム =================
function gameSection(name, d, adm, reload) {
  const node = el("div");
  if (!d.schema) { node.append(card("", el("div", { class: "muted" }, "このサーバーの設定は、PC の MCSM か設定ファイルで変えてください。"))); return { node, dirty: () => 0 }; }
  if (!d.exists) {
    node.append(el("div", { class: "note top" }, d.schema === "pnx" ? "pnx.yml は、最初の起動で PowerNukkitX が作ります。一度起動してから、ここで変更してください。"
      : `まだ ${d.config_file || "server.properties"} がありません(一度も起動していません)。保存すると新しく作ります。`));
    if (d.schema === "pnx") return { node, dirty: () => 0 };
  }
  const rows = {}, cards = {};
  const labels = Object.fromEntries(d.items.map((i) => [i.key, i.label]));
  const status = el("span", { class: "muted small" });
  const revert = el("button", { class: "needs-online", onclick: () => { for (const r of Object.values(rows)) r.set(r.orig); update(); } }, "元に戻す");
  const save = el("button", { class: "pri needs-online", onclick: () => doSave() }, "保存");
  const search = el("input", { type: "search", placeholder: "設定を検索(例: 難易度、PvP、port)", "aria-label": "設定を検索" });
  const noHit = el("div", { class: "muted hidden" }, "見つかりませんでした");
  const changes = () => Object.keys(rows).filter((k) => rows[k].get() !== rows[k].orig);
  let clash = null;

  const makeRow = (it, title, desc, group, depth) => {
    const f = inputFor(it);
    f.inp.disabled = !adm;
    f.inp.setAttribute("aria-label", title);
    f.inp.addEventListener(f.ev, () => update());
    const badge = el("span", { class: "chg hidden" }, "変更");
    const reset = el("button", { type: "button", class: "sm reset", title: it.extra ? "" : `初期値に戻す(初期値: ${defText(it)})`, "aria-label": "初期値に戻す",
      onclick: () => { f.set(String(it.default)); update(); } }, "↺");
    const left = el("div", { class: "pk" }, el("div", {}, (depth ? "↳ " : "") + title), desc ? el("div", { class: "muted small" }, desc) : null, badge);
    const row = el("div", { class: "prow" + (depth ? " kid" : ""), title: it.key }, left, f.inp, reset);
    rows[it.key] = { ...f, orig: String(it.value), row, badge, reset, it, group, hay: `${title} ${desc} ${it.key}`.toLowerCase() };
    if (it.key === "server-port") { clash = el("div", { class: "c-warn small hidden" }); left.append(clash); }
    return row;
  };

  const top = el("div", { class: "fr" }, el("div", { class: "grow" }, search), adm ? [status, revert, save] : []);
  node.append(top, noHit);
  for (const g of d.groups) {
    const items = d.items.filter((i) => i.group === g);
    if (!items.length) continue;
    cards[g] = card(g, items.map((i) => makeRow(i, i.label, i.desc, g, 0)));
    node.append(cards[g]);
  }
  // その他(一覧にない項目)。関係する項目は親の下にまとめる。管理者でなければ PC は送ってこない
  if (adm) {
    const extra = [...d.extra].sort((a, b) => a.key.localeCompare(b.key)).map((e) => ({ ...e, extra: true }));
    const keys = new Set(extra.map((e) => e.key));
    const par = Object.fromEntries(extra.map((e) => [e.key, parentOf(e.key, keys)]));
    const list = extra.filter((e) => !par[e.key]).flatMap((e) => [[e, 0], ...extra.filter((k) => par[k.key] === e.key).map((k) => [k, 1])]);
    cards["その他"] = card("その他", el("div", { class: "muted small" }, "上にない項目です。名前の意味が分からない項目はそのままにしてください。"),
      list.length ? list.map(([e, dp]) => makeRow(e, e.key, "", "その他", dp)) : el("div", { class: "muted" }, "(ありません)"));
    node.append(cards["その他"]);
    for (const [e] of list) { // 親がオフの間は子を触れないように
      const p = rows[par[e.key]];
      if (p && p.inp.type === "checkbox") {
        const sync = () => { rows[e.key].inp.disabled = !p.inp.checked; rows[e.key].row.classList.toggle("off", !p.inp.checked); };
        p.inp.addEventListener("change", sync);
        sync();
      }
    }
  }

  const filter = () => {
    const q = search.value.trim().toLowerCase();
    const hit = new Set();
    for (const r of Object.values(rows)) {
      const ok = !q || q.split(/\s+/).every((w) => r.hay.includes(w));
      r.row.classList.toggle("hidden", !ok);
      if (ok) hit.add(r.group);
    }
    for (const [g, c] of Object.entries(cards)) c.classList.toggle("hidden", !!q && !hit.has(g));
    noHit.classList.toggle("hidden", !q || hit.size > 0);
  };
  search.addEventListener("input", filter);

  // ほかのサーバーと同じポートなら注意
  const checkClash = () => {
    if (!clash) return;
    const port = Number(rows["server-port"].get());
    const others = Object.values(state.servers).filter((s) => s.name !== name && s.port === port).map((s) => s.name);
    clash.textContent = others.length ? `「${others.join("」「")}」も同じポート ${port} です。同時には起動できません。` : "";
    clash.classList.toggle("hidden", !others.length);
  };
  function update() {
    for (const r of Object.values(rows)) {
      const v = r.get();
      r.badge.classList.toggle("hidden", v === r.orig);
      r.row.classList.toggle("changed", v !== r.orig);
      r.reset.classList.toggle("invisible", !adm || !!r.it.extra || v === String(r.it.default));
    }
    const n = changes().length;
    status.textContent = n ? `${n}件の変更があります` : "";
    save.disabled = revert.disabled = !n;
    checkClash();
  }
  async function doSave() {
    const keys = changes();
    const orig = Object.fromEntries(keys.map((k) => [k, rows[k].orig]));
    const edited = Object.fromEntries(keys.map((k) => [k, rows[k].get()]));
    save.disabled = true;
    const r = await saveEdit("POST", `/servers/${enc(name)}/properties`, orig, edited, { wrap: true, labels });
    if (r === null) { update(); return; }
    if (r !== "theirs") toast("保存しました" + (r.restart_needed ? "(再起動で反映されます)" : ""));
    reload(true);
  }
  update();
  return { node, dirty: () => changes().length };
}

// ================= サーバー情報 =================
function infoSection(name, d, adm) {
  const running = d.running;
  const post = (body) => api("POST", `/servers/${enc(name)}/info`, body);
  const note = el("div", { class: "muted small" }, "名前を変えると、サーバーのフォルダ名も一緒に変わります(停止中のみ)。");
  const nm = el("input", { value: d.name, disabled: !adm || running, "aria-label": "サーバー名", autocapitalize: "off" });
  nm.addEventListener("change", async () => { // 保存ボタンはなし: 入力を終えたら保存(Windows 版と同じ)
    const v = nm.value.trim();
    if (!v || v === d.name) { nm.value = d.name; return; }
    try {
      const r = await post({ name: v });
      toast("保存しました");
      state.servers[r.name] = { ...srv(name), name: r.name }; // 一覧を取り直す前に移っても、そのサーバーの画面になるように
      location.hash = routeHash({ page: "server", server: r.name, tab: "settings" });
    } catch (e) { toast(e.message); nm.value = d.name; }
  });
  let desc0 = d.description || "";
  const desc = el("input", { value: desc0, maxlength: 200, disabled: !adm, placeholder: "例: 友達と遊ぶサバイバル鯖(MCSMの中だけのメモ)", "aria-label": "説明" });
  desc.addEventListener("change", async () => {
    if (desc.value === desc0) return;
    try { await post({ description: desc.value }); desc0 = desc.value; toast("保存しました"); } catch (e) { toast(e.message); desc.value = desc0; }
  });
  const img = el("img", { class: "icon64 hidden", alt: "アイコン" });
  const none = el("div", { class: "icon64 muted" }, "なし");
  const showIcon = (url) => { img.classList.toggle("hidden", !url); none.classList.toggle("hidden", !!url); if (url) img.src = url; };
  const sendIcon = async (url) => {
    try {
      await api("POST", `/servers/${enc(name)}/icon`, { png_base64: url ? url.split(",")[1] : null });
      showIcon(url);
      toast(url ? "アイコンを変えました" : "アイコンを外しました");
    } catch (e) { toast(e.message); }
  };
  const file = el("input", { type: "file", accept: "image/*", class: "hidden", "aria-hidden": "true" });
  file.addEventListener("change", async () => {
    const f = file.files[0];
    file.value = "";
    if (!f) return;
    let bmp;
    try { bmp = await createImageBitmap(f); } catch (_) { toast("画像ファイルを選んでください。"); return; }
    const side = Math.min(bmp.width, bmp.height), c = el("canvas", { width: 64, height: 64 }); // 中央を正方形に切り抜いてから縮める
    c.getContext("2d").drawImage(bmp, (bmp.width - side) / 2, (bmp.height - side) / 2, side, side, 0, 0, 64, 64);
    sendIcon(c.toDataURL("image/png"));
  });
  api("GET", `/servers/${enc(name)}/icon`).then((r) => showIcon(r.png_base64 ? "data:image/png;base64," + r.png_base64 : ""), () => showIcon(""));
  const iconCtl = el("div", {}, el("div", { class: "fr" }, img, none, adm ? [file,
    el("button", { class: "needs-online", onclick: () => file.click() }, "画像を選ぶ…"),
    el("button", { class: "needs-online", onclick: () => sendIcon(null) }, "外す")] : []),
  el("div", { class: "muted small" }, "64×64 に縮めて server-icon.png として保存します。Minecraftのサーバー一覧にも表示されます。"));
  return { node: card("", setRow("サーバー名", "", el("div", { class: "grow" }, nm, note)), setRow("説明", "", desc), setRow("アイコン", "", iconCtl)) };
}

// ================= 起動 =================
const PRIO = [["normal", "通常(おすすめ)"], ["above_normal", "通常以上"], ["high", "高"]];
const LAUNCH_LABELS = { xms_mb: "最小メモリ(MB)", xmx_mb: "最大メモリ(MB)", java_path: "Java", jvm_args: "JVM引数", priority: "優先度", auto_restart: "自動再起動" };
const RUN_NOTE = "起動設定は、サーバーを停止してから変更できます。", IDLE_NOTE = "変更は自動で保存され、次の起動から使われます。";

function launchSection(name, d, body, reload) {
  let la = d.launch;
  const rt = (d.kind || {}).runtime || "java", dis = d.running;
  const note = el("div", { class: "muted small" }, dis ? RUN_NOTE : IDLE_NOTE);
  let timer = 0;
  const changed = () => { if (!dis) { clearTimeout(timer); timer = setTimeout(save, 800); } }; // 保存ボタンはなし: 少し待って自動で保存
  const xms = memInput(la.xms_mb, 128, "最小メモリ", changed), xmx = memInput(la.xmx_mb, 512, rt === "php" ? "メモリの上限" : "最大メモリ", changed);
  const java = el("select", { "aria-label": "Java", onchange: changed }, el("option", { value: la.java_path }, la.java_path));
  const findJava = async () => {
    const ver = (srv(name).info || {}).version;
    try {
      const r = await api("GET", "/java" + (ver ? `?version=${enc(ver)}` : ""));
      const cur = java.value;
      java.replaceChildren(el("option", { value: la.java_path }, la.java_path), ...[...r.installs].sort((a, b) => a.major - b.major).filter((i) => i.path !== la.java_path)
        .map((i) => el("option", { value: i.path }, `Java ${i.major} ・ ${i.path}` + (!r.required || i.major >= r.required ? "" : "(バージョンが足りません)"))));
      java.value = cur;
      toast(`Javaを ${r.installs.length} 個見つけました` + (r.required ? `(このサーバーには Java ${r.required} 以上が必要)` : ""));
    } catch (e) { toast(e.message); }
  };
  const dl = el("button", { class: "needs-online", title: "このサーバーに合う Java を Adoptium(Eclipse Temurin)からダウンロードして使います" }, "ダウンロード…");
  dl.addEventListener("click", async () => {
    dl.disabled = true;
    try {
      const r = await api("POST", `/servers/${enc(name)}/fix-java`, { start: false });
      const j = await watchJob(r.job.id, (x) => { dl.textContent = `${x.percent || 0}%`; }, () => body.isConnected);
      if (j.state === "done") { toast(`${name}: ${j.stage || "Java を入れました"}`); if (body.isConnected) reload(true); }
      else if (j.state !== "left") toast(j.state === "unknown" ? j.message : `ダウンロードできませんでした: ${j.message || ""}`);
    } catch (e) { toast(e.message); }
    dl.textContent = "ダウンロード…";
    dl.disabled = false;
  });
  const args = el("input", { value: la.jvm_args.join(" "), placeholder: "空のままでOK", "aria-label": "JVM引数", autocapitalize: "off", onchange: changed }); // 打っている途中では保存しない(欄を離れたとき)
  const presets = el("details", { class: "menu" }, el("summary", { title: "このサーバーに合う引数から選ぶ" }, "プリセット ▾"), el("div"));
  presets.addEventListener("toggle", () => { // 開いたときに、今の引数とメモリに合わせて作る
    if (!presets.open) return;
    const cur = args.value.split(/\s+/).filter(Boolean);
    const pick = (v) => { presets.open = false; args.value = [v, ...JVM_ADDONS.map((a) => a[1]).filter((a) => cur.includes(a))].filter(Boolean).join(" "); changed(); };
    const add = (a) => { presets.open = false; args.value = [...cur, a].join(" "); changed(); };
    presets.lastChild.replaceChildren(el("div", { class: "muted small" }, "置き換える"),
      ...jvmPresets(srv(name).info || {}, xmx.get()).map(([t, v, n, rec]) => el("button", { type: "button", title: n + (v ? "\n" + v : ""), onclick: () => pick(v) },
        (v === cur.join(" ") ? "✓ " : "") + t + (rec ? "(おすすめ)" : ""))),
      el("div", { class: "muted small" }, "今の引数に足す"),
      ...JVM_ADDONS.map(([t, a, n]) => el("button", { type: "button", title: `${n}\n${a}`, disabled: cur.includes(a), onclick: () => add(a) }, (cur.includes(a) ? "✓ " : "") + t)));
  });
  const prio = el("select", { "aria-label": "優先度" }, PRIO.map(([v, t]) => el("option", { value: v }, t)));
  prio.value = la.priority || "normal";
  const prioWarn = el("div", { class: "c-warn small" }, "同じPCでマイクラを遊ぶと、ゲームの方が重くなることがあります。");
  const syncPrio = () => prioWarn.classList.toggle("hidden", prio.value !== "high");
  prio.addEventListener("change", () => { syncPrio(); changed(); });
  syncPrio();
  const auto = check(la.auto_restart !== false, "落ちたら自動で再起動する", changed);
  for (const i of [...xms.inputs, ...xmx.inputs, java, args, prio, auto, dl]) i.disabled = dis;
  presets.classList.toggle("hidden", dis);

  async function save() {
    const warn = (t) => { note.textContent = t; note.classList.add("c-warn"); };
    if ((rt === "java" && !xms.valid()) || (rt !== "native" && !xmx.valid())) { warn("メモリを入れてください(空・0 のままでは保存しません)。"); return; }
    if (xms.get() > xmx.get()) { warn("最小メモリは最大メモリ以下にしてください(この状態では保存しません)。"); return; }
    note.textContent = IDLE_NOTE;
    note.classList.remove("c-warn");
    const edited = { xms_mb: xms.get(), xmx_mb: xmx.get(), java_path: java.value, jvm_args: args.value.split(/\s+/).filter(Boolean), priority: prio.value, auto_restart: auto.checked };
    const orig = Object.fromEntries(Object.keys(edited).map((k) => [k, la[k]]));
    if (!Object.keys(changedOnly(orig, edited).changes).length) return;
    const r = await saveEdit("POST", `/servers/${enc(name)}/launch`, orig, edited, { labels: LAUNCH_LABELS });
    if (r === "theirs") reload(true);
    else if (r) { la = { ...la, ...edited }; toast("起動設定を保存しました"); }
  }

  const rows = [note];
  if (rt === "java") rows.push(setRow("最小メモリ", "", xms.node));
  if (rt !== "native") rows.push(setRow(rt === "php" ? "メモリの上限" : "最大メモリ", "", xmx.node));
  if (rt === "java") {
    rows.push(setRow("Java", "", el("div", { class: "fr grow" }, java, el("button", { class: "needs-online", disabled: dis, onclick: findJava }, "再検索"), dl)),
      setRow("JVM引数", "Web版で設定できるのは -XX: などのチューニングだけです。", el("div", { class: "fr grow" }, args, presets)));
  }
  rows.push(setRow("優先度", "", el("div", {}, prio, prioWarn)), setRow("自動再起動", "落ちたら自動で再起動する(10分に3回まで)", auto));
  if ((d.kind || {}).key === "bds") {
    const au = check(false, "自動アップデート", async () => {
      try { await api("PUT", `/servers/${enc(name)}/bds-update/auto`, { auto: au.checked }); toast("自動アップデートを" + (au.checked ? "オンにしました" : "オフにしました")); } catch (e) { toast(e.message); au.checked = !au.checked; }
    });
    api("GET", `/servers/${enc(name)}/bds-update`).then((u) => { au.checked = !!u.auto; }, () => {});
    rows.push(setRow("自動アップデート", "新しいバージョンが出たら、だれも遊んでいないときに自動で入れる(6時間ごとに確かめます)", au));
  }
  return { node: card("", rows), flush: () => { if (timer) { clearTimeout(timer); timer = 0; save(); } } };
}

// ================= ポート =================
const FAM = [["v4", "IPv4"], ["v6", "IPv6"]];
const FAILS = "つながらなかったときに考えられること: ① Windows ファイアウォールが許可されていない "
  + "② 回線が「IPv4 over IPv6」(v6プラス・OCN バーチャルコネクト・transix・クロスパスなど)で、IPv4 は外から入れない"
  + "(IPv6 で入ってもらう) ③ マンションの共有回線・CGNAT ④ ルーターのセキュリティ設定。"
  + "※同じ家の Wi-Fi から試すと、開いていても入れないことがあります(スマホのモバイル回線で試してください)";

function portsSection(name, adm) {
  const node = el("div", {}, el("div", { class: "muted" }, "読み込んでいます…")); // ルーターを調べるので少しかかる
  let d = null, asked = false;
  const post = async (path, b, after) => {
    try { const r = await api("POST", `/servers/${enc(name)}/ports${path}`, b || {}); if (node.isConnected) (after || draw)(r); } catch (e) { toast(e.message); load(); }
  };
  const load = async () => {
    try { const r = await api("GET", `/servers/${enc(name)}/ports`); if (node.isConnected) draw(r); } catch (e) { toast(e.message); }
  };
  const addPort = async () => {
    const nm = el("input", { placeholder: "例: Simple Voice Chat", maxlength: 40, "aria-label": "名前" });
    const port = el("input", { type: "number", min: 1, max: 65535, value: 24454, "aria-label": "ポート" });
    const proto = el("select", { "aria-label": "種類" }, (d.protos || ["TCP", "UDP", "TCP/UDP"]).map((t) => el("option", { value: t }, t === "TCP/UDP" ? "TCP と UDP" : t)));
    const r = await modal("ポートを追加", el("div", {}, el("div", { class: "muted small" }, "プラグインなどで使うポートを足します。UPnP がオンなら、サーバーを起動している間一緒に開けます。"),
      el("label", { class: "f" }, "名前", nm), el("label", { class: "f" }, "ポート", port), el("label", { class: "f" }, "種類", proto)),
    [{ text: "追加", value: () => ({ name: nm.value.trim(), port: +port.value, proto: proto.value }) }]);
    if (!r) return;
    if (!r.name) { toast("名前を入れてください"); return; }
    post("", { add: r });
  };
  const removePort = async (p) => {
    if (await modal("ポートを外す", para(`「${p.name}」のポートを一覧から外しますか?(開いていれば閉じます)`), [{ text: "外す", cls: "dan", value: () => true }])) post("", { remove: p.index });
  };
  const howto = () => {
    const rows = [["宛先 IPv6 アドレス", d.ipv6_addr || "(このPCの IPv6 アドレス)"], ...(d.ports || []).map((p) => [`宛先ポート(${p.name})`, `${p.port} / ${p.proto}`]), ["方向", "外 → 内(受信)・許可"]];
    modal("IPv6 の設定のしかた", el("div", {},
      para("このルーターは、MCSM から自動で IPv6 を開けられません(UPnP 非対応)。ルーターの設定画面で、次のどちらかを1回だけ設定してください。そのあとは、MCSM が Windows ファイアウォールで、このサーバーだけを通します。"),
      el("b", {}, "A. IPv6 をルーターで通す(かんたん)"),
      para("ルーターの設定画面で「IPv6 パケットフィルタ」「IPv6 ファイアウォール」「IPv6 セキュリティ」などを探して、外からの IPv6 を通す設定にします。守りは Windows ファイアウォールになります。"),
      el("b", {}, "B. このポートだけルーターで通す(より安全)"),
      para("「フィルタエントリー(IPv6)」などに、次の例外を追加します。PC の IPv6 アドレスやポートが変わったら、直す必要があります。"),
      el("div", { class: "kv" }, rows.flatMap(([k, v]) => [el("span", { class: "muted" }, k), el("code", {}, v)])),
      para("設定したら、「接続テスト」で確かめられます。")), [{ text: "閉じる", value: () => null }]);
  };

  function draw(x) {
    d = x;
    const upnp = !!d.upnp, running = !!d.running, fam = d.families || ["v4", "v6"];
    const r = d.router || {}, ext = d.external || {}, pub = d.public || {};
    if (!r.checked && !asked && adm) { asked = true; post("/router"); } // 初めて開いたときに1回だけ調べる
    const av = {};
    if (r.found) {
      av.v4 = [true, "UPnP で開けられます"];
      av.v6 = !d.ipv6_pc ? [false, "このPCに IPv6 のアドレスがありません"] : r.v6 ? [true, "UPnP で IPv6 の穴あけができます"]
        : [false, "ルーターが UPnP での IPv6 の穴あけに対応していません(ルーターの設定画面で手動で許可できます)"];
    } else if (r.checked) FAM.forEach(([k]) => { av[k] = [false, r.error || ""]; });
    const errs = { v4: d.error || "", v6: running && upnp ? d.error6 || "" : "" };
    const routerAv = el("div", { class: "kv" }, FAM.flatMap(([k, t]) => {
      if (!av[k]) return [el("b", { class: "muted" }, t), el("span", {}, "—")];
      let [ok, why] = av[k];
      if (ok && errs[k]) [ok, why] = [false, errs[k]];
      const reach = (ext[k] || {}).ok;
      const [text, cls] = ok ? ["自動で開けられます", "c-ok"] : reach ? ["手動で開いています", "c-ok"] : ["自動では開けられません", "c-warn"];
      return [el("b", { class: "muted" }, t), el("span", { class: cls, title: reach && !ok ? "MCSM は自動では開けられませんが、ルーターの設定などで開いていて、接続テストで外から入れました。\n" + why : why }, text)];
    }));
    const v6auto = !!(r.found && r.v6);
    const famSeg = el("div", { class: "seg", role: "group", "aria-label": "使用IP" }, FAM.map(([k, t]) => el("button", { type: "button", "aria-pressed": String(fam.includes(k)), disabled: !adm,
      onclick: () => {
        const next = fam.includes(k) ? fam.filter((f) => f !== k) : [...fam, k];
        if (!next.length) { toast("IPv4 か IPv6 のどちらかは選んでください"); return; }
        post("", { families: next });
      } }, t)));
    const test = el("button", { class: "pri needs-online", disabled: !adm || !running, title: running ? "押したときだけ、外部の確認サービス(mcsrvstat.us)に、このPCのグローバルIPとポートへつないでもらって確かめます" : "サーバーを起動してから使えます(動いているサーバーにつないで確かめます)",
      onclick: () => { test.disabled = true; test.textContent = "確認しています…"; post("/check", {}, load); } }, "接続テスト");
    const fails = [];
    const result = el("div", { class: "kv res" }, FAM.flatMap(([k, t]) => {
      if (!fam.includes(k)) return [el("b", { class: "muted" }, t), el("span", { class: "muted" }, "使わない(使用IP で外しています)"), el("span"), el("span")];
      const e = ext[k];
      const ip = e && e.ip;
      const addr = e ? (ip ? (k === "v6" ? `[${ip}]:${ext.port}` : `${ip}:${ext.port}`) : "—") : pub[k] || "—";
      if (e && !e.ok) fails.push(k);
      return [el("b", { class: "muted" }, t), el("code", {}, addr),
        el("span", { title: e ? e.error || (e.ok ? "つながりました" : "つながりませんでした") : "まだ確かめていません" }, e ? (e.ok ? "✅" : "❌") : ""),
        el("button", { class: "sm", disabled: addr === "—", onclick: () => copyText(addr, `${t} のアドレスをコピーしました`) }, "コピー")];
    }));
    const when = ext.at ? new Date(ext.at * 1000).toLocaleString("ja-JP", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }) : "";
    const ports = d.ports || [];
    const stText = (p) => {
      const sv = p.status || {}, v4 = sv.v4 === "open", v6 = sv.v6 === "open";
      if (!upnp) return ["手動で開ける", "muted"];
      if (!running) return ["閉じています(停止中)", "muted"];
      if (v4 || v6) return [`● ルーターで開放(${v4 && v6 ? "IPv4・IPv6" : v4 ? "IPv4" : "IPv6"})`, "c-ok"];
      if ([sv.v4, sv.v6].includes("error")) return ["● 開けられません", "c-bad"];
      return ["● 開けています…", "muted"];
    };
    const manual = el("div", { class: "kv" }, el("span", { class: "muted" }, "転送先(このPCのIP)"), el("code", {}, "このPCのIP"),
      ...ports.flatMap((p) => [el("span", { class: "muted" }, `ポート(${p.name})`), el("code", {}, `${p.port} / ${p.proto}`)]));
    lanAddress().then((ip) => { if (ip) manual.children[1].textContent = ip; });
    node.replaceChildren(
      card("", setRow("自動開放", "サーバーの状態によってポートも自動で切り替えます(起動中だけ開けて、止めたら閉じる)。", check(upnp, "自動開放", (e) => post("", { upnp: e.target.checked }))),
        setRow("使用IP", "開けるもの・接続テスト・ダッシュボードの参加方法に使います。", famSeg),
        setRow("ルーター情報", r.found ? r.name || "ルーター" : !r.checked ? "確認しています…" : r.error || "見つかりませんでした",
          el("div", {}, routerAv, r.checked && fam.includes("v6") && d.ipv6_pc && !v6auto ? el("button", { class: "sm", onclick: howto }, "IPv6 の設定のしかた") : null)),
        setRow("接続テスト", "外部の確認サービスに、外からつないでもらって確かめます。" + (when ? `(前回: ${when})` : ""), test),
        setRow("結果", "", result),
        setRow("Windows ファイアウォール", "Windows ファイアウォールの設定は、PC の MCSM から行ってください(PC で管理者の確認が出るため)。", el("span"))),
      fails.length ? el("div", { class: "note" }, FAILS) : "",
      card("", el("div", { class: "fr" }, el("h3", { class: "grow" }, "使用ポート"),
        adm ? el("button", { class: "needs-online", title: "プラグインなどで使うポートを足せます。UPnP がオンなら、起動している間一緒に開けます", onclick: addPort }, "+ ポートを追加") : null),
      el("table", { class: "tbl" }, el("tbody", {}, ports.map((p) => {
        const [t, cls] = stText(p);
        return el("tr", {}, el("td", {}, el("b", {}, p.name)), el("td", {}, el("code", {}, String(p.port))), el("td", { class: "muted" }, p.proto),
          el("td", { class: cls, title: "ルーターが開放を受け付けた、という意味です。外から本当に入れるかは「接続テスト」で確かめます" }, t),
          el("td", { class: "muted" }, p.source || ""), el("td", { class: "acts" }, adm && p.extra ? el("button", { class: "sm needs-online", onclick: () => removePort(p) }, "外す") : null));
      })))),
      card("手動開放", el("div", { class: "muted small" }, "ルーターの設定画面の「ポート転送」「ポートマッピング」などに、次の内容を入れてください。"), manual));
    applyOnline();
  }
  return { node, load };
}

// ================= タブ =================
const SECS = [["game", "ゲーム"], ["info", "サーバー情報"], ["launch", "起動"], ["ports", "ポート"]];

export function settingsTab(body, name) {
  const adm = can(state.me, "admin");
  const seg = el("div", { class: "seg", role: "group", "aria-label": "設定の種類" });
  const banner = el("div", { class: "note top hidden" }, "サーバーが動いています。ゲーム設定は保存できますが、反映は次の再起動からです。");
  const box = el("div");
  body.append(seg, banner, box);
  const ports = portsSection(name, adm);
  let game = null, launch = null, secs = [], nodes = {};

  const show = (k, loadPorts = true) => {
    if (launch && memo.sec === "launch" && k !== "launch") launch.flush(); // 自動保存の待ち時間中なら、今すぐ保存
    memo.sec = k;
    [...seg.children].forEach((b, i) => b.setAttribute("aria-pressed", String(secs[i][0] === k)));
    for (const [key, n] of Object.entries(nodes)) n.classList.toggle("hidden", key !== k);
    if (k === "ports" && loadPorts) ports.load(); // 開くたびに今の内容で作り直す
  };
  // keep: 作り直さない節(入力の途中のもの)。それ以外は新しい内容に替える
  const build = (d, keep = new Set()) => {
    secs = SECS.filter(([k]) => !(k === "game" && (d.kind || {}).proxy) && !(k === "launch" && !d.launch)); // 管理者でなければ起動の設定は来ない
    if (!keep.has("game")) game = gameSection(name, d, adm, load);
    if (!keep.has("launch")) launch = d.launch ? launchSection(name, d, body, load) : null;
    const fresh = { game: game.node, info: keep.has("info") ? nodes.info : infoSection(name, d, adm).node, ports: ports.node, ...(launch ? { launch: launch.node } : {}) };
    banner.classList.toggle("hidden", !d.running);
    seg.replaceChildren(...secs.map(([k, t]) => el("button", { type: "button", onclick: () => show(k) }, t)));
    for (const [k, n] of Object.entries(fresh)) {
      if (nodes[k] === n) continue;
      if (nodes[k] && nodes[k].isConnected) nodes[k].replaceWith(n); else box.append(n);
    }
    for (const [k, n] of Object.entries(nodes)) if (!(k in fresh)) n.remove();
    nodes = fresh;
    show(secs.some(([k]) => k === memo.sec) ? memo.sec : secs[0][0], !keep.has("ports"));
    applyOnline();
  };
  // 読み直す。force でないときは、入力の途中(欄にカーソルがある・ゲーム設定に書きかけがある)の節は作り直さない
  // (消えてしまうため)。動いているかどうかの表示と、ほかの節だけ新しくする
  async function load(force) {
    if (launch) launch.flush();
    let d;
    try { d = await api("GET", `/servers/${enc(name)}/settings`); } catch (e) { toast(e.message); return; }
    if (!body.isConnected) return;
    const keep = new Set();
    if (!force) {
      for (const [k, n] of Object.entries(nodes)) if (n.contains(document.activeElement)) keep.add(k);
      if (game && game.dirty()) keep.add("game");
    }
    build(d, keep);
  }
  load(true);
  return {
    onEvent: (e) => { if (e.type === "state") load(false); }, // 止まったら、サーバーが書き換えた内容を読み直す
    refresh: () => load(false),
  };
}
