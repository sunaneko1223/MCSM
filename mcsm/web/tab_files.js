/* サーバーの中のタブ: ワールド・プラグイン/Mod・Addon(Windows 版の worlds_tab / plugins_tab / addon_tab と同じ項目・並び)。
   PC の中の場所を選ぶ操作(取り込み・書き出し先・ファイルから追加)は、アップロード(押して選ぶか、落とす)とダウンロードにした。
   どのタブも tab(body, name) で中身を作り、{ onEvent?(d), refresh?() } を返す。 */
import { api, el, modal, onLoggedOut, state, toast, webApi } from "./core.js";
import { can, fmtSize, fmtTime, worldFileName } from "./logic.js";
import { applyOnline } from "./shell.js";
import { ask } from "./tab_live.js";

const enc = encodeURIComponent;
const srv = (name) => state.servers[name] || {};
const alive = (body) => body.isConnected; // 画面を移ったら止める
const isStopped = (name) => ["STOPPED", "CRASHED"].includes(srv(name).state);
const restartNote = (name) => (srv(name).state === "RUNNING" ? "(再起動で反映されます)" : "");
const MAX_PLUGIN = 200 * 1024 ** 2; // PC 側の上限(web_api.py の MAX_UPLOAD・MAX_WORLD_UPLOAD)と同じ
const MAX_WORLD = 2 * 1024 ** 3;
const para = (t) => el("p", {}, t);
const fieldOf = (text, input) => el("label", { class: "f" }, text, input);

// ================= 共通: 仕事・アップロード =================
// 仕事(取り込み・書き出し・導入など)が終わるまで見守る。お知らせではなく問い合わせ。
// isAlive() が false になったら(タブを離れたら)やめて { state: "left" }。仕事が一覧から消えた・一覧を取れ続けないときは「状態が分かりません」
const UNKNOWN = { state: "unknown", message: "状態が分かりません" };
const MAX_FAILS = 10;
export async function watchJob(id, onProgress, isAlive = () => true) {
  let fails = 0;
  for (;;) {
    await new Promise((r) => setTimeout(r, 800));
    if (!isAlive()) return { state: "left", message: "" };
    let j;
    try { j = ((await api("GET", "/jobs")).jobs || []).find((x) => x.id === id); fails = 0; } catch (_) { // 401 は api がログイン画面へ
      if (++fails >= MAX_FAILS) return UNKNOWN;
      continue;
    }
    if (!j) return UNKNOWN;
    if (j.state !== "running") return j;
    if (onProgress) onProgress(j);
  }
}

// ファイルを送る(進み具合は送った量から)。成功したら PC の返事(JSON)を返す
function sendFile(url, file, onProgress, setAbort) {
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    x.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(e.loaded, e.total); };
    x.onerror = () => reject(new Error("送れませんでした(つながりが切れました)"));
    x.onabort = () => reject(new Error("やめました"));
    x.onload = () => {
      let d = {};
      try { d = JSON.parse(x.responseText); } catch (_) { /* 空 */ }
      if (x.status === 401) { onLoggedOut(); return; }
      if (x.status === 200) resolve(d); else reject(new Error(d.message || "送れませんでした"));
    };
    x.open("POST", url);
    x.setRequestHeader("X-MCSM", "1");
    setAbort(() => x.abort());
    x.send(file);
  });
}

// タブの上の「送っています」の枠(右下の作業の枠には、PC に着いた仕事が出る)
export function progressBox() {
  const label = el("div", { class: "grow small" }), pct = el("span", { class: "muted small" }), bar = el("i");
  const stop = el("button", { class: "sm" }, "やめる");
  const node = el("div", { class: "card up hidden", role: "status" },
    el("div", { class: "fr" }, label, pct, stop), el("div", { class: "bar" }, bar),
    el("div", { class: "muted small" }, "送っている間は、この画面を開いたままにしてください。送り終わって PC が作業を始めたら、閉じても大丈夫です。"));
  const show = (text, p, extra = "") => { node.classList.remove("hidden"); label.textContent = text; pct.textContent = extra; bar.style.width = (p || 0) + "%"; };
  const end = () => node.classList.add("hidden");
  let busy = false;
  // 仕事を見守る。うまくいったら true
  const follow = async (job, text) => {
    stop.classList.add("hidden");
    show(text, 0);
    const j = await watchJob(job.id, (x) => show(x.stage ? `${text}: ${x.stage}` : text, x.percent, x.percent ? x.percent + "%" : ""), () => node.isConnected);
    end();
    if (j.state === "left") return false;
    if (j.state !== "done") { toast(j.message || "うまくいきませんでした"); return false; }
    return true;
  };
  // 送って、PC の仕事(jobText)があればそれが終わるまで見守る。うまくいったら PC の返事、だめなら null
  const upload = async (url, file, jobText) => {
    if (busy) { toast("いま別のファイルを送っています"); return null; }
    busy = true;
    stop.classList.remove("hidden");
    const text = `${file.name} を送っています`;
    show(text, 0);
    try {
      const d = await sendFile(url, file, (l, t) => show(text, Math.round((l / t) * 100), `${fmtSize(l)} / ${fmtSize(t)}`), (f) => { stop.onclick = f; });
      if (d.job && jobText) return (await follow(d.job, jobText)) ? d : null;
      end();
      return d;
    } catch (e) {
      end();
      toast(e.message);
      return null;
    } finally { busy = false; }
  };
  return { node, follow, upload };
}

// ファイルを選ぶ入れ物(押して選ぶ・落とす)
function picker(accept, onFile) {
  const input = el("input", { type: "file", accept, class: "hidden", "aria-hidden": "true" });
  input.addEventListener("change", () => { if (input.files[0]) onFile(input.files[0]); input.value = ""; });
  const zone = (text) => el("div", { class: "drop needs-online", tabindex: "0", role: "button", onclick: () => input.click(),
    onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); } } }, text);
  return { input, zone, open: () => input.click() };
}

// node にファイルを落としたら onFile(file)。つながっていないとき・ok() が false のときは受けない(.needs-online と同じ)
function dropOn(node, onFile, ok = () => true) {
  const isFile = (e) => e.dataTransfer && [...e.dataTransfer.types].includes("Files") && state.online && ok();
  node.addEventListener("dragover", (e) => { if (isFile(e)) { e.preventDefault(); node.classList.add("over"); } });
  node.addEventListener("dragleave", (e) => { if (!node.contains(e.relatedTarget)) node.classList.remove("over"); });
  node.addEventListener("drop", (e) => {
    if (!isFile(e)) return;
    e.preventDefault();
    node.classList.remove("over");
    if (e.dataTransfer.files[0]) onFile(e.dataTransfer.files[0]);
  });
}

// 「その他 ▾」のようなメニュー。[[文字, 押したとき], ...]
function menu(text, cls, items) {
  const d = el("details", { class: "menu" }, el("summary", { class: cls }, text),
    el("div", {}, items.map(([t, f]) => el("button", { type: "button", onclick: () => { d.open = false; f(); } }, t))));
  return d;
}

// ごみ箱に移せないときは、完全に消してよいか聞き直す
export async function sendToTrash(post, text) {
  try {
    await post({});
    return true;
  } catch (e) {
    if (e.data && e.data.error === "no_trash") {
      if (!(await modal("ごみ箱に移せません", para(text), [{ text: "完全に削除する", cls: "dan", value: () => true }]))) return false;
      try { await post({ permanent: true }); return true; } catch (e2) { toast(e2.message); return false; }
    }
    toast(e.message);
    return false;
  }
}

// ================= ワールド =================
export function worldsTab(body, name) {
  const adm = can(state.me, "admin");
  const up = progressBox();
  const bar = el("div", { class: "fr end" });
  const wrap = el("div", { class: "card tw" });
  const tip = el("div", { class: "muted small" });
  let d = null, sel = "";
  body.append(up.node, bar, wrap, tip);

  const post = (path, b) => api("POST", `/servers/${enc(name)}/worlds/${path}`, b);
  const cur = () => (d ? d.worlds.find((w) => w.name === sel) : null);
  const go = async (promise, msg) => {
    try { await promise; if (msg) toast(msg); if (alive(body)) load(); return true; } catch (e) { toast(e.message); return false; }
  };

  const useIt = (w) => go(post("active", { world: w.name }), `「${w.name}」を使います(次の起動から)`);
  const newWorld = async () => {
    const nm = el("input", { value: "world2", "aria-label": "新しいワールドの名前(フォルダ名)", autocapitalize: "off" });
    const seed = el("input", { "aria-label": "シード値(空ならランダム)", autocapitalize: "off" });
    const r = await modal("ワールドの新規作成", el("div", {}, fieldOf("新しいワールドの名前(フォルダ名)", nm), fieldOf("シード値(空ならランダム)", seed)),
      [{ text: "作る", value: () => ({ world: nm.value.trim(), seed: seed.value.trim() }) }]);
    if (r && r.world) go(post("new", r), `次の起動で「${r.world}」を新しく作ります`);
  };
  const del = async (w) => {
    const ok = await modal("ワールドを削除", para(`ワールド「${w.name}」を削除します。フォルダはごみ箱に移すので、間違えたときは元に戻せます。削除しますか?`),
      [{ text: "削除する", cls: "dan", value: () => true }]);
    if (ok && await sendToTrash((x) => post("delete", { world: w.name, ...x }), "ごみ箱に移せませんでした。完全に削除しますか?(元に戻せません)") && alive(body)) load();
  };
  const reset = async (w) => {
    const ok = await modal("ワールドを作り直す", para(`ワールド「${w.name}」を消して、次の起動で新しく作ります。消す前に自動でバックアップを取るので、あとから戻せます。作り直しますか?`),
      [{ text: "作り直す", cls: "dan", value: () => true }]);
    if (!ok) return;
    const seed = await ask("シード値", "新しいシード値(空ならランダム。今の設定のままにするならキャンセル)");
    try {
      const r = await post("reset", { world: w.name, confirm_name: name, seed });
      if (await up.follow(r.job, "ワールドの作り直し") && alive(body)) load();
    } catch (e) { toast(e.message); }
  };
  const exportIt = async (w) => {
    try {
      const r = await webApi("POST", `/export/${enc(name)}/world`, { world: w.name });
      if (!(await up.follow(r.job, "ワールドの書き出し"))) return;
      toast("ダウンロードを始めます");
      const a = el("a", { href: r.download, download: `${w.name}.zip` }); // PC が zip を書き出し終えてから
      document.body.append(a);
      a.click();
      a.remove();
    } catch (e) { toast(e.message); }
  };
  const importIt = async (file) => {
    if (!/\.(zip|mcworld)$/i.test(file.name)) { toast("zip か .mcworld のファイルを選んでください"); return; }
    if (file.size > MAX_WORLD) { toast("ファイルが大きすぎます(2GBまで)"); return; }
    const nm = el("input", { value: worldFileName(file.name), "aria-label": "サーバーの中での名前(フォルダ名)", autocapitalize: "off" });
    const act = el("input", { type: "checkbox" });
    const r = await modal("ワールドを取り込む", el("div", {}, para(`${file.name}(${fmtSize(file.size)})`),
      fieldOf("サーバーの中での名前(フォルダ名)", nm),
      isStopped(name) ? el("label", { class: "fr small" }, act, "取り込んだら、このワールドを使うようにする") : null),
    [{ text: "アップロードして取り込む", value: () => ({ name: nm.value.trim(), activate: act.checked }) }]);
    if (!r) return;
    const ok = await up.upload(`/web/api/upload/${enc(name)}/world?filename=${enc(file.name)}&name=${enc(r.name)}&activate=${r.activate ? 1 : 0}`, file, "ワールドの取り込み");
    if (ok) { toast("取り込みました"); if (alive(body)) load(); }
  };
  const pick = picker(".zip,.mcworld", importIt);

  const draw = () => {
    if (!d) return;
    if (!cur()) sel = "";
    const w = cur(), stopped = isStopped(name);
    const b = (text, cls, onclick, on) => el("button", { class: "needs-online" + (cls ? " " + cls : ""), disabled: !on, onclick }, text);
    bar.replaceChildren(...(adm ? [
      b("このワールドを使う(次の起動から)", "", () => useIt(w), !!(w && w.exists && !w.active && stopped)),
      b("新規作成…", "pri", newWorld, stopped),
      b("削除…", "dan", () => del(w), !!(w && w.exists && !w.active && stopped)),
      menu("その他 ▾", "needs-online", [["インポート(アップロード)…", pick.open],
        ...(w && w.exists ? [["ダウンロード(zip)…", () => exportIt(w)]] : []),
        ...(w && w.exists && stopped ? [["リセット(作り直す)…", () => reset(w)]] : [])]),
    ] : []));
    if (adm && !stopped) bar.prepend(el("span", { class: "muted small grow" }, "サーバーを停止してから使えます"));
    wrap.replaceChildren(el("table", { class: "tbl" },
      el("thead", {}, el("tr", {}, ["", "ワールド", "使用中", "容量", "最終更新", "フォルダ"].map((h) => el("th", {}, h)))),
      el("tbody", {}, d.worlds.map((x) => el("tr", { class: "pick" + (x.name === sel ? " on" : ""), onclick: () => { sel = x.name; draw(); } },
        el("td", {}, adm ? el("input", { type: "radio", name: "world", checked: x.name === sel, "aria-label": x.name }) : ""),
        el("td", {}, x.name), el("td", {}, x.active ? "● 使用中" : ""),
        el("td", {}, x.exists ? fmtSize(x.size) : "(まだ作られていません)"), el("td", {}, fmtTime(x.mtime)), el("td", {}, x.parts.join("、")))))));
    tip.textContent = d.running ? "サーバーが動いています。切り替え・作り直しは停止してから。書き出しは保存を一時停止して行います。"
      : "使うワールドを切り替えると、次の起動からそのワールドで遊べます。";
    applyOnline();
  };
  const load = async () => {
    const r = await api("GET", `/servers/${enc(name)}/worlds`).catch((e) => { toast(e.message); return null; });
    if (r && alive(body)) { d = r; draw(); }
  };
  if (adm) {
    body.append(pick.input, pick.zone("zip や .mcworld をここに落とすか、押して選ぶと、ワールドとして取り込みます(2GB まで)"));
    dropOn(body, importIt);
  }
  load();
  return { onEvent: (e) => { if (e.type === "state") draw(); }, refresh: load };
}

// ================= プラグイン / Mod / Addon =================
const PACKS = [["resource", "リソースパック"], ["behavior", "ビヘイビアーパック"]];
const memo = {}; // サーバーごとに、開いていた側(プラグイン/Mod・リソース/ビヘイビアー)を覚えておく
const SOURCES = { modrinth: "Modrinth", hangar: "Hangar", poggit: "Poggit(保管庫)" };
const LOADERS = { forge: "Forge", neoforge: "NeoForge", fabric: "Fabric" };

export function pluginsTab(body, name) {
  const pack = (srv(name).kind || {}).key === "bds"; // 統合版公式は Addon(リソース・ビヘイビアーパック)
  const adm = can(state.me, "admin");
  const up = progressBox();
  const top = el("div", { class: "fr" }), notice = el("div", { class: "note top hidden" }), req = el("div", { class: "card fr hidden" });
  const q = el("input", { type: "search", "aria-label": "検索" });
  const fk = el("select", { "aria-label": "フィルター" }, [["all", "すべて"], ["on", "有効だけ"], ["off", "無効だけ"]].map(([v, t]) => el("option", { value: v }, "フィルター: " + t)));
  const so = el("select", { "aria-label": "並び替え" }, [["name", "名前順"], ["file", "ファイル名順"], ["size", "大きい順"]].map(([v, t]) => el("option", { value: v }, "並び替え: " + t)));
  const empty = el("div", { class: "muted" }), list = el("div", { class: "pl" });
  let d = null, which = memo[name] || (pack ? "resource" : "plugins");
  const mods = () => !pack && which === "mods";
  const word = () => (pack ? PACKS.find(([k]) => k === which)[1] : (d && d.addon_label) || (mods() ? "Mod" : "プラグイン"));
  const wb = (b) => (mods() ? { ...b, which: "mods" } : b);
  const items = () => (d ? (pack ? d[which] : d.plugins) || [] : []);
  const base = `/servers/${enc(name)}/${pack ? "packs" : "plugins"}`;

  const exts = () => (pack ? [".mcpack", ".mcaddon", ".zip"] : [mods() ? ".jar" : (srv(name).kind || {}).addon_ext || ".jar"]);
  const addFile = async (file) => {
    if (!exts().some((x) => file.name.toLowerCase().endsWith(x))) { toast(`${exts().join("・")} のファイルを選んでください`); return; }
    if (file.size > MAX_PLUGIN) { toast("ファイルが大きすぎます(200MBまで)"); return; }
    const r = await up.upload(`/web/api/upload/${enc(name)}/${pack ? "pack" : "plugin"}?filename=${enc(file.name)}${mods() ? "&which=mods" : ""}`, file);
    if (!r) return;
    if (pack) {
      const added = r.added || [];
      toast(`${added.length}個入れました: ${added.map((a) => a.name + (a.updated ? "(更新)" : "")).join("、")}${restartNote(name)}`);
      const kinds = new Set(added.map((a) => a.kind));
      if (kinds.size && !kinds.has(which)) which = memo[name] = [...kinds][0];
    } else {
      toast("追加しました" + restartNote(name));
      if (r.warning) await modal("プラグイン", para(r.warning), [{ text: "OK", value: () => true }]);
    }
    if (alive(body)) load();
  };
  const pick = picker("", addFile);
  const setItem = async (p, on) => {
    try {
      await api("POST", `${base}/toggle`, pack ? { kind: which, folder: p.file, enabled: on } : wb({ file: p.file, enabled: on }));
      toast((on ? "有効" : "無効") + "にしました" + restartNote(name));
    } catch (e) { toast(e.message); }
    if (alive(body)) load();
  };
  const del = async (p) => {
    const ok = await modal(`${word()}を削除`, para(`${pack ? p.name : p.file} を削除します(ごみ箱へ)。${pack ? "" : "設定フォルダは残ります。"}`), [{ text: "削除する", cls: "dan", value: () => true }]);
    if (ok && await sendToTrash((x) => api("POST", `${base}/delete`, pack ? { kind: which, folder: p.file, ...x } : wb({ file: p.file, ...x })), "完全に削除しますか?(元に戻せません)") && alive(body)) load();
  };
  const setRequired = async (on, box) => {
    try { await api("PUT", `${base}/required`, { required: on }); toast((on ? "リソースパックを強制します" : "リソースパックを強制しません") + restartNote(name)); } catch (e) { toast(e.message); box.checked = !on; }
  };

  const card = (p) => el("div", { class: "pitem" + (p.enabled ? "" : " off") },
    el("input", { class: "sw", type: "checkbox", role: "switch", checked: p.enabled, disabled: !adm, "aria-label": `${p.name || p.file} を有効にする`, title: "オンで有効、オフで無効(再起動で反映)",
      onchange: (e) => setItem(p, e.target.checked) }),
    el("div", { class: "pn", title: `${p.file}${p.size ? `  (${fmtSize(p.size)})` : ""}${p.authors && p.authors.length ? `\n作者: ${p.authors.join(", ")}` : ""}` }, p.name || "(情報を読めません)"),
    el("div", { class: "pv muted" }, p.version || "—"),
    el("div", { class: "pd muted", title: p.description || "" }, (p.description || "").replace(/\n/g, " ").trim() || "(説明はありません)"),
    adm ? el("button", { class: "act sm dan needs-online", onclick: () => del(p) }, "削除…") : "");
  const drawList = () => {
    const t = q.value.trim().toLowerCase();
    const rows = items().filter((p) => (fk.value === "all" || (fk.value === "on") === !!p.enabled)
      && (!t || `${p.name || ""} ${p.file} ${(p.authors || []).join(" ")}`.toLowerCase().includes(t)));
    const key = so.value;
    rows.sort((a, b) => key === "size" ? (b.size || 0) - (a.size || 0) : key === "file" ? a.file.localeCompare(b.file)
      : (a.name || a.file).toLowerCase().localeCompare((b.name || b.file).toLowerCase()));
    const on = rows.filter((p) => p.enabled), off = rows.filter((p) => !p.enabled);
    const filtered = !!t || fk.value !== "all";
    empty.textContent = rows.length ? "" : filtered && items().length ? `条件に合う${word()}はありません。` : `${word()}は入っていません。`;
    list.replaceChildren(...rows.length ? [el("div", { class: "pitem phead muted small" }, el("span", {}, "有効"), el("span", {}, "名前"), el("span", { class: "pv" }, "バージョン"), el("span", { class: "pd" }, "説明"), el("span")),
      ...[["有効", on, true], ["無効", off, false]].flatMap(([h, g, isOn]) => g.length
        ? [el("div", { class: "psec" + (isOn ? " on" : "") }, `${h}(${g.length})`), ...g.map(card)] : [])] : []);
    applyOnline();
  };
  q.addEventListener("input", drawList);
  fk.addEventListener("change", drawList);
  so.addEventListener("change", drawList);

  const draw = () => {
    if (!d) return;
    if (!pack && !d.hybrid) which = "plugins";
    const vanilla = !pack && d.vanilla;
    zone.classList.toggle("hidden", !canAdd());
    q.placeholder = `${word()}を検索`;
    pick.input.accept = exts().join();
    const sw = (items2, cur, set) => el("div", { class: "seg" }, items2.map(([k, t]) => el("button", { type: "button", "aria-pressed": String(k === cur), onclick: () => set(k) }, t)));
    const choose = (k) => { which = memo[name] = k; d = null; load(); };
    const srcs = [...(d.sources || [])];
    if (srcs.includes("modrinth") && d.hangar !== false) srcs.push("hangar");
    const mk = srcs.length ? [[srcs.join() === "poggit" ? "探して入れる(Poggit の保管庫)…" : mods() ? `探して入れる(Modrinth・${LOADERS[d.mod_loader] || ""})…` : "探して入れる(Modrinth・Hangar)…", () => openMarket(name, d, srcs, mods(), up, () => alive(body) && load())]] : [];
    top.replaceChildren(
      pack ? sw(PACKS, which, choose) : d.hybrid ? sw([["plugins", "プラグイン(plugins)"], ["mods", "Mod(mods)"]], which, choose) : "",
      el("span", { class: "grow" }),
      adm && !vanilla ? (pack ? el("button", { class: "pri needs-online", onclick: pick.open }, `+${word()}を追加`)
        : menu(`+ ${word()}を追加`, "pri needs-online", [...mk, ["ファイルから追加(アップロード)…", pick.open]])) : "");
    const warn = pack && items().some((p) => p.warn);
    const text = vanilla ? "Vanilla はプラグインを使えません(Paper なら使えます)。"
      : warn ? "⚠ の付いたパックは、ワールドの実験的機能(ベータ API など)がオンでないと動きません。サーバーでは切り替えられないので、PCのマイクラでワールドを作るときにオンにして、そのワールドを取り込んでください。"
        : srcs.join() === "poggit" ? "Poggit は今は GitHub の保管庫(poggit/release-archive)だけになっていて、新しい更新はありません。このサーバーの PocketMine で動くバージョンだけを出し、Git のハッシュで確かめてから入れます。"
          : !pack && !d.mc_version ? "このサーバーのバージョンが分からないため、検索ではバージョンで絞り込めません(取り込んだサーバーなど)。" : "";
    notice.textContent = text;
    notice.classList.toggle("hidden", !text);
    req.classList.toggle("hidden", !(pack && which === "resource"));
    if (pack && which === "resource") {
      const box = el("input", { type: "checkbox", role: "switch", checked: !!d.required, disabled: !adm, "aria-label": "リソースパックを強制する",
        title: "オンにすると、入る人はリソースパックのダウンロードを断れません(server.properties の texturepack-required)", onchange: () => setRequired(box.checked, box) });
      req.replaceChildren(el("b", { class: "grow" }, "リソースパックを強制する"), box);
    }
    drawList();
  };
  const load = async () => {
    const r = await api("GET", pack ? base : `${base}${mods() ? "?which=mods" : ""}`).catch((e) => { toast(e.message); return null; });
    if (r && alive(body)) { d = r; draw(); }
  };
  body.append(pick.input, up.node, top, req, notice, el("div", { class: "fr" }, el("div", { class: "grow" }, q), fk, so), empty, list);
  // Vanilla はプラグインを使えないので、落とす場所は出さない
  const canAdd = () => adm && !!d && (pack || !d.vanilla);
  const zone = pick.zone(`${pack ? "アドオン(.mcpack・.mcaddon・.zip)" : "プラグイン・Mod のファイル"}をここに落とすか、押して選ぶと追加します(200MB まで)`);
  zone.classList.add("hidden");
  if (adm) {
    body.append(zone);
    dropOn(body, addFile, canAdd);
  }
  load();
  return { onEvent: (e) => { if (e.type === "state") draw(); }, refresh: load };
}

// ================= 探して入れる =================
function bigDialog(title, content) {
  const bg = el("div", { class: "modal-bg" });
  const close = () => bg.remove();
  bg.append(el("div", { class: "modal wide", role: "dialog", "aria-modal": "true" }, el("h3", {}, title), content,
    el("div", { class: "modal-btns" }, el("button", { onclick: close }, "閉じる"))));
  bg.addEventListener("click", (e) => { if (e.target === bg) close(); });
  document.body.append(bg);
  return close;
}

function openMarket(name, d, srcs, mods, up, done) {
  const w = mods ? "&which=mods" : "";
  const word = d.addon_label || (mods ? "Mod" : "プラグイン");
  const src = el("select", { "aria-label": "検索先" }, srcs.map((k) => el("option", { value: k }, SOURCES[k])));
  const query = el("input", { type: "search", placeholder: `${word}を検索(空なら人気のもの)`, "aria-label": "検索" });
  const sort = el("select", { "aria-label": "並び順" }, [["downloads", "人気順"], ["newest", srcs.join() === "poggit" ? "名前順" : "新しい順"]].map(([v, t]) => el("option", { value: v }, t)));
  const found = el("button", { class: "pri" }, "検索");
  const resBox = el("div", { class: "mk-list" }), more = el("button", { class: "hidden" }, "もっと見る"), det = el("div", { class: "card mk-det" });
  let results = [], offset = 0, current = null, rel = null, deps = [];
  const ver = el("select", { "aria-label": "入れるバージョン" });
  const note = el("div", { class: "muted small" }), depBox = el("div", {});
  const inst = el("button", { class: "pri", disabled: true }, "入れる");
  const page = el("a", { class: "hidden", target: "_blank", rel: "noopener noreferrer" }, "配布ページを開く");
  const close = bigDialog(`${word}を探して入れる`, el("div", { class: "wide" },
    el("div", { class: "cbar" }, src, query, sort, found), el("div", { class: "mk" }, el("div", {}, resBox, more), det)));
  det.append(el("h3", {}, "左の一覧から選んでください"), el("div", { class: "muted small mk-desc" }), el("div", { class: "muted small" }, "入れるバージョン"), ver, note, depBox,
    el("div", { class: "fr" }, page, el("span", { class: "grow" }), inst));

  const showVer = () => {
    const r = rel.releases[ver.selectedIndex];
    depBox.replaceChildren();
    deps = [];
    if (!r) return;
    inst.disabled = !r.installable;
    if (!r.installable) { note.textContent = "このバージョンはファイルが外部サイトにあるため、自動では入れられません。「配布ページを開く」から入れてください。"; return; }
    note.textContent = `ファイル: ${r.filename}` + (r.stable ? "" : "\n開発版です。不安定な場合があります。");
    const ds = r.dependencies.filter((x) => x.id);
    if (ds.length) depBox.append(el("div", { class: "muted small" }, "前提プラグイン(一緒に入れる)"));
    for (const x of ds) {
      const hg = x.source === "hangar"; // Hangar のものは手動で入れてもらう
      const cb = el("input", { type: "checkbox", checked: x.required && !hg, disabled: hg });
      deps.push([cb, x]);
      depBox.append(el("label", { class: "fr small" }, cb, x.title + (x.required ? (hg ? "(必須・手動で入れてください)" : "(必須)") : "(任意)")));
    }
  };
  const pickOne = async (p) => {
    current = p;
    det.querySelector("h3").textContent = p.title;
    det.querySelector(".mk-desc").textContent = p.description || "";
    const web = /^https?:\/\//.test(p.page_url || "");
    page.classList.toggle("hidden", !web);
    if (web) page.href = p.page_url;
    inst.disabled = true;
    ver.replaceChildren(el("option", {}, "バージョンを調べています…"));
    depBox.replaceChildren();
    note.textContent = "";
    try {
      const r = await api("GET", `/servers/${enc(name)}/market/releases?source=${enc(p.source)}&project_id=${enc(p.id)}${w}`);
      if (current !== p) return;
      rel = r;
      if (!r.releases.length) {
        ver.replaceChildren(el("option", {}, "対応するバージョンがありません"));
        note.textContent = `このサーバーのバージョン(${r.mc_version || "不明"})に対応したバージョンがありません。`;
        return;
      }
      ver.replaceChildren(...r.releases.map((x) => el("option", {}, `${x.version}${x.stable ? "" : "(開発版)"}${r.best && x.version === r.best.version ? "(おすすめ)" : ""}`)));
      if (r.best) ver.selectedIndex = Math.max(0, r.releases.findIndex((x) => x.version === r.best.version));
      showVer();
    } catch (e) { toast(e.message); }
  };
  const search = async (reset) => {
    if (reset) { offset = 0; results = []; resBox.replaceChildren(); }
    found.disabled = true;
    try {
      const r = await api("GET", `/servers/${enc(name)}/market/search?source=${src.value}&q=${enc(query.value.trim())}&sort=${sort.value}&offset=${offset}${w}`);
      for (const p of r.results) {
        results.push(p);
        resBox.append(el("button", { type: "button", class: "mk-item", onclick: () => pickOne(p) },
          el("b", {}, p.title + (p.installed ? "(導入済み)" : "")), el("div", { class: "muted small" }, `${p.author} ・ ${(p.downloads || 0).toLocaleString()} DL`),
          el("div", { class: "muted small" }, (p.description || "").slice(0, 90))));
      }
      offset += r.results.length;
      more.classList.toggle("hidden", r.results.length < 20);
      if (!results.length) resBox.append(el("div", { class: "muted" }, "見つかりませんでした(このサーバーのバージョンに対応したものだけを出しています)"));
    } catch (e) { toast(e.message); } finally { found.disabled = false; }
  };
  const install = async () => {
    const r = rel.releases[ver.selectedIndex], p = current;
    const targets = [{ source: p.source, id: p.id, title: p.title, version: r.version },
      ...deps.filter(([cb]) => cb.checked && !cb.disabled).map(([, x]) => ({ source: x.source, id: x.id, title: x.title }))];
    const ok = await modal(`${word}を入れる`, el("div", {}, para(`次の${word}を入れます。`), el("ul", {}, targets.map((t) => el("li", {}, t.title || t.id)))), [{ text: "入れる", value: () => true }]);
    if (!ok) return;
    try {
      const j = await api("POST", `/servers/${enc(name)}/market/install`, { targets, ...(mods ? { which: "mods" } : {}) });
      close();
      if (await up.follow(j.job, `${word}の導入`)) toast(`${word}を入れました`);
      done();
    } catch (e) { toast(e.message); }
  };
  found.addEventListener("click", () => search(true));
  query.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) search(true); });
  more.addEventListener("click", () => search(false));
  ver.addEventListener("change", showVer);
  inst.addEventListener("click", install);
  search(true);
}
