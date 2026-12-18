/* サーバーを作成(管理者だけ): Windows 版の作成ウィザード(create_wizard.py)と同じ 4 段
   「サーバーを選択 → サーバー設定 → 起動の設定 → 確認」。置き場所は選ばせない(PC が決めた場所に作る)。
   作り始めたら段階と進み具合を出す。タブを閉じても PC では続き、右下の作業の枠からも見られる。 */
import { api, el, modal, state, toast } from "./core.js";
import { jvmPresets, nextStep, routeHash, suggestMemory } from "./logic.js";
import { applyOnline } from "./shell.js";
import { watchJob } from "./tab_files.js";
import { memInput } from "./tab_settings.js";

const enc = encodeURIComponent;
const STEPS = ["サーバーを選択", "サーバー設定", "起動の設定", "確認"];

// [見出し, 説明, [[キー, 名前, 説明]]](Windows 版の CATALOG と同じ)
const CATALOG = {
  je: [
    ["Official", "Mojang公式のサーバー。そのままのMinecraft", [["vanilla", "Vanilla", "Mojang公式のサーバー"]]],
    ["Plugin", "プラグインで機能を足せるサーバー", [["craftbukkit", "CraftBukkit", "プラグインの元祖(Bukkit)を動かすサーバー"], ["spigot", "Spigot", "CraftBukkitを軽くしたもの"],
      ["paper", "Paper", "軽くて速い定番。プラグインが使える(おすすめ)"], ["purpur", "Purpur", "Paperに細かい設定を増やしたもの"]]],
    ["Mod", "Modを入れて遊べるサーバー(参加する人にも同じModが必要です)", [["forge", "Forge", "昔からある定番のModローダー"], ["neoforge", "NeoForge", "Forgeから分かれた新しいModローダー"],
      ["fabric", "Fabric", "軽くて新しいバージョンに早く対応するModローダー"], ["legacy_fabric", "Legacy Fabric", "古いバージョン(1.13以前)用のFabric"], ["quilt", "Quilt", "Fabricから分かれたModローダー"]]],
    ["Proxy", "複数のサーバーを1つにつなぐもの(単体では遊べません)", [["velocity", "Velocity", "新しくて速いプロキシ(おすすめ)"], ["bungeecord", "BungeeCord", "昔からある定番のプロキシ"]]],
    ["Plugin+Mod", "プラグインとModを両方使えるサーバー", [["mohist", "Mohist", "Forge+Bukkitのプラグイン(更新は止まっています)"], ["arclight", "Arclight", "Forge / NeoForge / Fabric+Bukkitのプラグイン"]]],
  ],
  be: [
    ["Official", "Mojang公式の統合版サーバー", [["bds", "Bedrock", "Mojang公式の統合版サーバー(Bedrock Dedicated Server)"]]],
    ["Plugin", "統合版でプラグインが使えるサーバー", [["pocketmine", "PocketMine-MP", "PHP製。2026年7月から更新が止まっています"], ["powernukkitx", "PowerNukkitX", "Java製の統合版サーバー"]]],
    ["Proxy", "統合版のサーバーを1つにつなぐもの", [["waterdogpe", "WaterdogPE", "統合版用のプロキシ"]]],
  ],
};
const EDITION = {}, NAME = {}, TIP = {};
for (const [ed, secs] of Object.entries(CATALOG)) for (const [, , items] of secs) for (const [k, n, t] of items) { EDITION[k] = ed; NAME[k] = n; TIP[k] = t; }

export const kindLabel = (k) => NAME[k] || k;
const PROXY = ["velocity", "bungeecord", "waterdogpe"];
const runtime = (t) => (t === "bds" ? "native" : t === "pocketmine" ? "php" : "java");
const twoPorts = (t) => t === "bds" || t === "pocketmine"; // IPv4 と IPv6 で別のポート
const BDS_VER = /^\d+\.\d+\.\d+(\.\d+)?$/;
const PREPARE = {
  build: ["サーバーをビルドする(公式・おすすめ)", "SpigotMC 公式の BuildTools で、この PC でサーバーを作ります。どのバージョンでも作れます。数分〜十数分かかります。"],
  mirror: ["ミラーサイトからダウンロードする", "getbukkit.org(公式ではない配布サイト)から取得します。すぐ終わります。新しいバージョンがないことや、中身を確かめられないことがあります。"],
};
const BUILD_STEPS = ["BuildTools を取得", "Git を用意", "ソースを取得", "ビルド", "仕上げ"];
const FIX_STEP = { bad_name: 1, dup_name: 1, dup_dir: 1, long_path: 1, dir_exists: 1, dup_port: 2, bad_port: 2, invalid: 2 }; // PC の言葉を出して、直す段へ戻す

// 同意が要るもの(Java版は EULA、統合版公式は利用規約、PowerNukkitX はライセンス。プロキシ・PocketMine はなし)
function agreement(t) {
  if (t === "bds") {
    return { title: "Minecraft 利用規約とプライバシーポリシー", desc: "公式サーバーをダウンロードするには、Minecraft の利用規約(EULA)とプライバシーポリシーへの同意が必要です。",
      check: "利用規約とプライバシーポリシーを読んで、同意します", links: [["利用規約を開く", "https://www.minecraft.net/eula"], ["プライバシーポリシーを開く", "https://go.microsoft.com/fwlink/?LinkId=521839"]],
      note: "ダウンロード元: minecraft.net(公式)。公式のチェックサムがないため、ZIPが壊れていないことと bedrock_server.exe が入っていることを確かめてから展開します。" };
  }
  if (t === "powernukkitx") {
    return { title: "PowerNukkitX のライセンス", desc: "PowerNukkitX は最初の起動でライセンス(LGPL-3.0)への同意を求めます。ここで同意すると、その画面は出ません。",
      check: "ライセンスを読んで、同意します", links: [["ライセンスを開く", "https://github.com/PowerNukkitX/PowerNukkitX/blob/master/LICENSE"]] };
  }
  if (t === "pocketmine" || PROXY.includes(t)) return null;
  return { title: "Minecraft EULA(利用規約)", desc: "サーバーを動かすには、Mojangの EULA への同意が必要です。", check: "EULAを読んで、同意します", links: [["EULAを開く", "https://aka.ms/MinecraftEULA"]] };
}

const row = (title, desc, control) => el("div", { class: "srow" }, el("div", {}, el("b", {}, title), desc ? el("div", { class: "muted small" }, desc) : null), control);
const card = (title, ...kids) => el("div", { class: "card set" }, title ? el("h3", {}, title) : null, ...kids);
// replaceChildren は null を文字の "null" にしてしまうので、空の値は除いて入れる
const put = (node, ...kids) => node.replaceChildren(...kids.flat().filter(Boolean));
const memText = (mb) => (mb % 512 === 0 && mb >= 1024 ? `${mb / 1024} GB` : `${mb} MB`);
const okJava = (i) => [...i.installs].filter((j) => (!i.required || j.major >= i.required) && (!i.max || j.major <= i.max)).sort((a, b) => a.major - b.major);

export function renderCreate(main) {
  // 入力は、段を行き来しても残るよう、ここに持つ
  const w = { step: 0, mode: "beginner", ed: "je", type: "paper", prepare: "", loader: "", name: "", motd: "", players: 10, icon: "", iconCv: null,
    version: "", versions: null, snap: false, mem: 2048, memTouched: false, port: 0, port6: 0, portEd: "", php: "8.2", jvm: "", agree: false,
    java: null, javaInfo: null, javaErr: false, javaJob: null, job: null };
  let defaults = { port: 25565, port_be: 19132 };
  let vSeq = 0, jSeq = 0; // 古い問い合わせの返事を捨てるため(バージョン・Java)
  let jv = null; // いま出している Java の欄 { box, adv, auto }
  let createBtn = null;
  const alive = () => main.isConnected;
  const err = el("div", { class: "err", role: "alert" });
  const stepsBar = el("div", { class: "wsteps", "aria-label": "手順" });
  const body = el("div");
  const nav = el("div", { class: "fr end" });
  main.append(el("div", { class: "head" }, el("h2", {}, "サーバーを作成")), stepsBar, body, err, nav);
  api("GET", "/create/defaults").then((d) => { defaults = d; }).catch(() => {});

  const isProxy = () => PROXY.includes(w.type);
  const adv = () => w.mode === "advanced";
  const needAgree = () => !!agreement(w.type);

  function setType(k) {
    if (k === w.type) return;
    Object.assign(w, { type: k, version: "", versions: null, javaInfo: null, java: null, loader: "", agree: false, prepare: ["spigot", "craftbukkit"].includes(k) ? "build" : "" });
  }

  // ---------- 1. サーバーを選択 ----------
  function pickStep() {
    const seg = (items, cur, set, label) => el("div", { class: "seg", role: "group", "aria-label": label },
      items.map(([k, t]) => el("button", { type: "button", "aria-pressed": String(cur === k), onclick: () => { set(k); draw(); } }, t)));
    const desc = el("div", { class: "muted small" }, w.type && EDITION[w.type] === w.ed ? `選択中: ${NAME[w.type]} ― ${TIP[w.type]}` : "種類を選んでください。");
    const secs = CATALOG[w.ed].map(([head, d, items]) => el("div", { class: "tsec" },
      el("div", { class: "fr" }, el("b", {}, head), el("span", { class: "muted small" }, d)),
      el("div", { class: "types" }, items.map(([k, n, t]) => el("button", { type: "button", class: "typecard", title: t, "aria-pressed": String(k === w.type),
        onclick: () => { setType(k); draw(); } }, n)))));
    const prep = ["spigot", "craftbukkit"].includes(w.type) && EDITION[w.type] === w.ed ? card(`${NAME[w.type]} の用意のしかた`,
      el("div", { class: "muted small" }, `${NAME[w.type]} は公式から jar が配られていないため、どちらかの方法で用意します。`),
      Object.entries(PREPARE).map(([k, [t, d]]) => el("label", { class: "pick" }, el("input", { type: "radio", name: "prepare", checked: w.prepare === k, onchange: () => { w.prepare = k; } }),
        el("span", {}, el("b", {}, t), el("div", { class: "muted small" }, d))))) : null;
    put(body, 
      el("div", { class: "fr" }, el("span", { class: "muted small" }, "作り方"), seg([["beginner", "初心者向け"], ["advanced", "上級者向け"]], w.mode, (k) => { w.mode = k; }, "作り方")),
      seg([["je", "Java版"], ["be", "統合版"]], w.ed, (k) => { w.ed = k; if (EDITION[w.type] !== k) setType(""); }, "エディション"),
      ...secs, prep, desc);
  }

  // ---------- 2. サーバー設定 ----------
  function serverStep() {
    const name = el("input", { value: w.name, placeholder: "例: サバイバル鯖", "aria-label": "サーバー名", autocapitalize: "off", oninput: () => { w.name = name.value; err.textContent = ""; } });
    const motd = el("input", { value: w.motd, "aria-label": "説明(MOTD)", placeholder: "空なら「名前 (MCSM)」", oninput: () => { w.motd = motd.value; } });
    const players = el("input", { type: "number", min: 1, max: 1000, value: w.players, "aria-label": "最大人数", oninput: () => { w.players = Math.max(1, Math.round(+players.value) || 1); w.memTouched = false; } });
    const cv = el("canvas", { width: 64, height: 64, class: "icon64", role: "img", "aria-label": "アイコンの見本" });
    const paint = () => { const c = cv.getContext("2d"); c.clearRect(0, 0, 64, 64); if (w.iconCv) c.drawImage(w.iconCv, 0, 0); };
    const file = el("input", { type: "file", accept: "image/*", class: "hidden" });
    file.addEventListener("change", async () => { // 真ん中の正方形を 64×64 に縮めて PNG にする
      const f = file.files[0];
      file.value = "";
      if (!f) return;
      try {
        const bmp = await createImageBitmap(f);
        const side = Math.min(bmp.width, bmp.height), o = document.createElement("canvas");
        o.width = o.height = 64;
        o.getContext("2d").drawImage(bmp, (bmp.width - side) / 2, (bmp.height - side) / 2, side, side, 0, 0, 64, 64);
        w.iconCv = o;
        w.icon = o.toDataURL("image/png").split(",")[1];
        paint();
      } catch (_) { err.textContent = "画像ファイルを選んでください。"; }
    });
    paint();
    const iconCtl = el("div", { class: "fr" }, cv, el("button", { type: "button", onclick: () => file.click() }, "画像を選ぶ…"),
      el("button", { type: "button", onclick: () => { w.icon = ""; w.iconCv = null; paint(); } }, "外す"), file);
    put(body, card("", row("サーバー名", "", name), ...(isProxy() ? [] : [row("説明(MOTD)", w.type === "bds" || w.type === "pocketmine" || w.type === "powernukkitx" ? "サーバー一覧に出る名前" : "サーバー一覧で名前の下に出る文", motd),
      row("最大人数", "", players)]), row("アイコン", "", iconCtl)),
      isProxy() ? el("div", { class: "muted small" }, "プロキシは MOTD・最大人数を自分の設定ファイルで決めるので、名前とアイコンだけです。") : null);
  }

  // ---------- 3. 起動の設定 ----------
  async function loadVersions(sel) {
    const my = ++vSeq, key = `${w.type}|${w.snap && adv()}`;
    if (!w.versions || w.versions.key !== key) {
      sel.replaceChildren(el("option", {}, "読み込み中…"));
      try { w.versions = { key, list: (await api("GET", `/catalog/${w.type}?snapshots=${w.snap && adv()}`)).versions }; } catch (e) {
        if (my === vSeq && alive()) { sel.replaceChildren(el("option", { value: "" }, "読み込めませんでした")); err.textContent = e.message; }
        return;
      }
    }
    if (my !== vSeq || !alive() || !sel.isConnected) return;
    const bds = w.type === "bds", list = w.versions.list, newest = bds ? (list.find((v) => v.stable) || {}).id : null;
    const dev = bds ? "(プレビュー版)" : "(開発版)";
    const opts = list.map((v) => el("option", { value: v.id }, v.id === "latest" ? "最新(いつも新しいビルド)" : v.id + (v.id === newest ? "(最新)" : v.stable ? "" : dev)));
    if (bds) opts.push(el("option", { value: "__custom__" }, "バージョン番号を入力…"));
    sel.replaceChildren(...opts);
    if (w.version && !list.some((v) => v.id === w.version) && bds) sel.insertBefore(el("option", { value: w.version }, `${w.version}(番号で指定)`), sel.lastChild);
    sel.value = w.version || newest || (list[0] || {}).id || "";
    versionChanged(sel.value);
  }
  function versionChanged(v) {
    w.version = v;
    loadExtras();
    checkJava();
  }
  // Arclight のローダー・PocketMine の PHP は、バージョンごとに違う
  async function loadExtras() {
    const v = w.version;
    if (!v) return;
    if (w.type === "arclight") {
      const sel = document.getElementById("w-loader");
      if (sel) sel.replaceChildren(el("option", { value: "" }, "読み込み中…"));
      try {
        const ls = (await api("GET", `/arclight/${enc(v)}/loaders`)).loaders || [];
        if (v !== w.version || !alive()) return;
        w.loader = ls.includes(w.loader) ? w.loader : ls[0] || "";
        const s = document.getElementById("w-loader");
        if (s) { s.replaceChildren(...(ls.length ? ls : [""]).map((l) => el("option", { value: l }, { neoforge: "NeoForge", forge: "Forge", fabric: "Fabric" }[l] || "このバージョンは安定版がありません"))); s.value = w.loader; }
      } catch (e) { err.textContent = e.message; }
    } else if (w.type === "pocketmine") {
      try { w.php = String((await api("GET", `/pocketmine/${enc(v)}/php`)).php || "8.2"); } catch (_) { /* 前の値のまま */ }
      const t = document.getElementById("w-php");
      if (t && v === w.version) t.textContent = `PHP ${w.php}(PocketMine 公式・作成時に自動で入れます)`;
    }
  }

  function launchStep() {
    const t = w.type, rt = runtime(t), be = EDITION[t] === "be";
    if (w.portEd !== w.ed) { // Java版と統合版で、ポートの初期値が違う
      w.portEd = w.ed;
      w.port = defaults[be ? "port_be" : "port"] || (be ? 19132 : 25565);
      w.port6 = w.port + 1;
    }
    if (!w.memTouched) w.mem = suggestMemory(w.players, t);
    const ver = el("select", { "aria-label": "バージョン", onchange: async (e) => {
      if (e.target.value !== "__custom__") { versionChanged(e.target.value); return; }
      const inp = el("input", { placeholder: "1.21.50.07", "aria-label": "バージョン番号", autocapitalize: "off" });
      const v = await modal("バージョン番号を入力", el("div", {}, el("p", { class: "muted small" }, "使うバージョンの番号(例: 1.21.50.07)。参加する人のマイクラと同じバージョンにしてください(マイクラのタイトル画面の右下に出ています)。"), inp),
        [{ text: "決める", value: () => inp.value.trim() }]);
      if (v && BDS_VER.test(v)) { w.version = v; loadVersions(ver); } else { if (v) err.textContent = "バージョンは「1.21.50.07」のように、数字と点で入れてください。"; ver.value = w.version; }
    } });
    const snap = el("input", { type: "checkbox", checked: w.snap, onchange: (e) => { w.snap = e.target.checked; loadVersions(ver); } });
    const rows = [row("バージョン", "", el("div", { class: "fr grow" }, ver, adv() && t !== "bungeecord" && t !== "waterdogpe" ? el("label", { class: "fr" }, snap, t === "bds" ? "プレビュー版も表示" : "開発版も表示") : null))];
    if (t === "arclight") rows.push(row("ローダー", "どのローダーの上で動かすか(バージョンごとに使えるものが違います)", el("select", { id: "w-loader", "aria-label": "ローダー", onchange: (e) => { w.loader = e.target.value; } })));
    if (rt !== "native") {
      const m = memInput(w.mem, 512, "メモリ", () => { if (m.valid()) { w.memTouched = true; w.mem = m.get(); } });
      rows.push(row(rt === "php" ? "メモリの上限" : "メモリ", rt === "php" ? "PocketMine は上限を pocketmine.yml で決めます(2回目の起動から書き込みます)" : `最大人数 ${w.players}人 に合わせたメモリです。PCのメモリの半分くらいまでにしてください。`, m.node));
    }
    if (!isProxy()) {
      const port = el("input", { type: "number", min: 1, max: 65535, value: w.port, "aria-label": "ポート", oninput: () => { w.port = Math.round(+port.value) || 0; } });
      const port6 = el("input", { type: "number", min: 1, max: 65535, value: w.port6, "aria-label": "IPv6 ポート", oninput: () => { w.port6 = Math.round(+port6.value) || 0; } });
      if (twoPorts(t)) port.addEventListener("input", () => { w.port6 = Math.min(65535, w.port + 1); port6.value = w.port6; });
      rows.push(row(twoPorts(t) ? "IPv4 ポート" : "ポート", be ? "統合版は UDP を使います(Java版の 25565 とは別です)" : "", port));
      if (twoPorts(t)) rows.push(row("IPv6 ポート", "", port6));
    }
    if (rt === "php") rows.push(row("PHP", "", el("span", { id: "w-php", class: "small" }, `PHP ${w.php}(PocketMine 公式・作成時に自動で入れます)`)));
    if (rt === "java") {
      if (adv()) {
        const box = el("div", { class: "fr grow" });
        jv = { box, adv: true };
        rows.push(row("Java", "", box));
        const args = el("input", { value: w.jvm, placeholder: "空のままでOK", "aria-label": "JVM引数", autocapitalize: "off", onchange: () => { w.jvm = args.value.trim(); } });
        const pre = el("select", { "aria-label": "JVM引数のプリセット", onchange: (e) => { args.value = w.jvm = e.target.value; e.target.selectedIndex = 0; } }, el("option", { value: "", disabled: true, selected: true }, "プリセット…"),
          ...jvmPresets({ type: t, version: w.version, java_major: (w.java || {}).major }, w.mem).map(([n, v, d, rec]) => el("option", { value: v, title: d }, n + (rec ? "(おすすめ)" : ""))));
        rows.push(row("JVM引数", "Web版で設定できるのは -XX: などのチューニングだけです。", el("div", { class: "fr grow" }, args, pre)));
      } else {
        const box = el("div", { class: "small" });
        jv = { box, adv: false };
      }
    }
    put(body, card("", ...rows), jv && !jv.adv ? jv.box : null,
      isProxy() ? el("div", { class: "muted small" }, t === "waterdogpe" ? "WaterdogPE のポートは、最初の起動でできる config.yml で変えられます(初期値 19132)。"
        : "プロキシのポートは、最初の起動でできる設定ファイル(velocity.toml / config.yml)で変えられます(初期値 25577)。") : null,
      t === "bds" ? el("div", { class: "muted small" }, "統合版は UDP を使います。メモリの上限はなく、Java も使いません。") : null);
    loadVersions(ver);
    drawJava();
  }

  // ---------- Java(見つける・選ぶ・ダウンロード) ----------
  async function checkJava() {
    if (runtime(w.type) !== "java" || !w.version) return;
    const my = ++jSeq;
    w.javaInfo = null;
    w.javaErr = false;
    drawJava();
    try {
      const i = await api("GET", `/java?version=${enc(w.version)}&type=${w.type}`);
      if (my !== jSeq || !alive()) return;
      w.javaInfo = i;
      const ok = okJava(i);
      if (!w.java || !ok.some((j) => j.path === w.java.path)) w.java = i.chosen;
    } catch (e) { if (my === jSeq && alive()) { w.javaErr = true; err.textContent = e.message; } }
    drawJava();
  }
  function drawJava() {
    if (!jv || !jv.box.isConnected) return;
    const i = w.javaInfo, kids = [];
    if (w.javaJob) {
      kids.push(el("div", { class: "grow" }, el("div", { class: "small" }, `Java をダウンロードしています: ${w.javaJob.text}`), el("div", { class: "bar" }, el("i", { style: `width:${Number(w.javaJob.percent) || 0}%` })),
        el("div", { class: "muted small" }, "ダウンロードが終わるまで「作成」は押せません")),
      el("button", { type: "button", onclick: () => w.javaJob.id && api("POST", `/jobs/${w.javaJob.id}/cancel`, {}).catch(() => {}) }, "取り消す"));
    } else if (!i) {
      kids.push(w.javaErr ? [el("span", { class: "c-warn small" }, "Java を調べられませんでした。"), el("button", { type: "button", class: "needs-online", onclick: checkJava }, "再検索")]
        : el("span", { class: "muted small" }, "Java を探しています…"));
    } else if (w.java) {
      const ok = okJava(i);
      kids.push(jv.adv ? el("select", { "aria-label": "Java", onchange: (e) => { w.java = ok.find((j) => j.path === e.target.value); } },
        ok.map((j) => el("option", { value: j.path, selected: j.path === w.java.path }, `Java ${j.major} ・ ${j.path}`))) : el("span", { class: "c-ok" }, `Java ${w.java.major} を使います。`));
      if (jv.adv) kids.push(el("button", { type: "button", class: "needs-online", onclick: checkJava }, "再検索"));
    } else {
      const need = i.max && i.required === i.max ? `Java ${i.max}` : i.required ? `Java ${i.required} 以上` : "Java";
      const mb = i.download_size >= 1024 ** 2 ? `(約${Math.round(i.download_size / 1024 ** 2)}MB)` : "";
      kids.push(el("span", { class: "c-warn small" }, `このバージョンには ${need} が必要ですが、PCに見つかりませんでした。`),
        el("button", { type: "button", class: "pri needs-online", onclick: downloadJava }, `Java ${i.download_major} をダウンロードする${mb}`),
        el("button", { type: "button", class: "needs-online", onclick: checkJava }, "再検索"),
        el("span", { class: "muted small" }, "Adoptium(Eclipse Temurin・無料)から取り、MCSM の java フォルダに置きます。PCに入っている Java やほかのアプリには影響しません。"));
      if (jv.auto && i.auto_download) { i.auto_download = false; downloadJava(); return; } // 自動でダウンロードする設定
    }
    put(jv.box, ...kids);
    applyOnline();
    updateCreate();
  }
  async function downloadJava() {
    const i = w.javaInfo;
    if (!i || w.javaJob) return;
    i.auto_download = false; // 失敗しても繰り返さない
    w.javaJob = { id: "", percent: 0, text: "準備しています…" };
    drawJava();
    try {
      const r = await api("POST", "/java/download", { major: i.download_major });
      w.javaJob.id = r.job.id;
      const j = await watchJob(r.job.id, (x) => { w.javaJob.percent = x.percent || 0; w.javaJob.text = x.stage || ""; drawJava(); }, alive);
      const res = j.result || {};
      if (j.state === "done" && res.path) { w.java = { path: res.path, major: res.major }; i.installs.push(w.java); }
      else if (j.state !== "left") err.textContent = j.state === "cancelled" ? "Java のダウンロードを取り消しました。" : `Java をダウンロードできませんでした: ${j.message || ""}`;
    } catch (e) { err.textContent = e.message; }
    w.javaJob = null;
    drawJava();
  }

  // ---------- 4. 確認 ----------
  function confirmStep() {
    const t = w.type, rt = runtime(t), be = EDITION[t] === "be", name = w.name.trim();
    const rows = [["種類", `${be ? "統合版" : "Java版"} ・ ${NAME[t]}`], ["バージョン", w.version === "latest" ? "最新" : w.version], ["サーバー名", name]];
    if (["spigot", "craftbukkit"].includes(t)) rows.push(["用意のしかた", PREPARE[w.prepare][0]]);
    if (t === "arclight" && w.loader) rows.push(["ローダー", { neoforge: "NeoForge", forge: "Forge", fabric: "Fabric" }[w.loader] || w.loader]);
    if (!isProxy()) rows.push(["説明(MOTD)", w.motd.trim() || `${name} (MCSM)`], ["最大人数", `${w.players}人`]);
    if (rt !== "native") rows.push(["メモリ", memText(w.mem)]);
    rows.push(["ポート", isProxy() ? "設定ファイルで変更" : twoPorts(t) ? `${w.port}(IPv6 ${w.port6})・UDP` : `${w.port}${be ? "・UDP" : ""}`]);
    if (adv() && rt === "java") rows.push(["JVM引数", w.jvm || "なし"]);
    if (w.icon) rows.push(["アイコン", "あり"]);
    const parts = [card("作成する内容", el("div", { class: "kv" }, rows.flatMap(([k, v]) => [el("span", { class: "muted" }, k), el("span", {}, v)])))];
    if (rt === "java") {
      const box = el("div");
      jv = { box, adv: false, auto: true };
      parts.push(card("Java", box));
    } else if (rt === "php") {
      parts.push(card("PHP", el("div", { class: "small" }, `PocketMine 公式の PHP ${w.php}(Windows 用)を、作成のときに一緒に入れます(チェックサム確認あり)。サーバーのフォルダの bin\\php に置くので、PCには何もインストールされません。`)));
    }
    const ag = agreement(t);
    if (ag) {
      const chk = el("input", { type: "checkbox", checked: w.agree, onchange: () => { w.agree = chk.checked; updateCreate(); } });
      parts.push(card(ag.title, el("div", { class: "small" }, ag.desc), el("div", { class: "fr" }, el("label", { class: "fr grow" }, chk, ag.check),
        ag.links.map(([l, u]) => el("a", { href: u, target: "_blank", rel: "noopener" }, l))), ag.note ? el("div", { class: "muted small" }, ag.note) : null));
    }
    put(body, ...parts);
    drawJava();
  }

  function updateCreate() {
    if (!createBtn || !createBtn.isConnected) return;
    const rt = runtime(w.type);
    createBtn.disabled = (needAgree() && !w.agree) || (rt === "java" && (!w.java || !!w.javaJob)) || !state.online;
  }

  // ---------- 作成 ----------
  async function create() {
    const t = w.type, rt = runtime(t);
    err.textContent = "";
    const body = { name: w.name.trim(), server_type: t, version: w.version, port: w.port, xms_mb: Math.min(1024, w.mem), xmx_mb: w.mem, max_players: w.players,
      java_path: rt === "java" && w.java ? w.java.path : null, java_major: rt === "java" && w.java ? w.java.major : null, eula: true,
      port_v6: twoPorts(t) ? w.port6 : null, motd: w.motd.trim(), jvm_args: adv() && rt === "java" ? w.jvm.split(/\s+/).filter(Boolean) : [],
      prepare: t === "arclight" ? w.loader : w.prepare };
    createBtn.disabled = true;
    try {
      w.job = (await api("POST", "/servers/create", body)).job;
    } catch (e) {
      const step = FIX_STEP[e.data && e.data.error];
      if (step) { w.step = step; draw(); }
      err.textContent = e.message;
      updateCreate();
      return;
    }
    follow(w.job, body.name);
  }

  // 作っているところ: 段階と進み具合(BuildTools のときは、段の流れと出力)
  async function follow(job, name) {
    stepsBar.replaceChildren();
    nav.replaceChildren();
    const bg = el("div", { class: "muted small" }, "この画面を閉じても、作成は PC で続きます(右下の作業の枠で見られます)。");
    const stage = el("h3", {}, "準備中…"), bar = el("i"), elapsed = el("div", { class: "muted small" });
    const stepsEl = el("div", { class: "fr small hidden" }), pre = el("pre", { class: "console hidden", "aria-label": "ビルドの出力" });
    const cancel = el("button", { type: "button", class: "dan needs-online", onclick: () => { cancel.disabled = true; stage.textContent = "取り消しています…"; api("POST", `/jobs/${job.id}/cancel`, {}).catch((e) => toast(e.message)); } }, "作成を取り消す");
    nav.append(cancel);
    put(body, card("", stage, el("div", { class: "bar" }, bar), elapsed, stepsEl, pre, bg));
    const t0 = Date.now();
    w.onJob = (d) => { // WebSocket で届く、ビルドの出力の増えた分
      if (!d.lines || !d.lines.length || !pre.isConnected) return;
      const end = pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 4;
      pre.textContent = (pre.textContent + d.lines.join("\n") + "\n").slice(-200000);
      if (end) pre.scrollTop = pre.scrollHeight;
    };
    const show = (x) => {
      stage.textContent = x.stage || "作成中";
      bar.style.width = (x.percent || 0) + "%";
      const s = Math.floor((Date.now() - t0) / 1000);
      elapsed.textContent = x.build ? `経過 ${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}` : "";
      stepsEl.classList.toggle("hidden", !x.build);
      pre.classList.toggle("hidden", !x.build);
      if (x.build) stepsEl.replaceChildren(...BUILD_STEPS.map((n, i) => el("span", { class: i === x.step ? "" : "muted" }, `${i < x.step ? "✓" : i === x.step ? "●" : "○"} ${n}`)));
    };
    show(job);
    const j = await watchJob(job.id, show, alive);
    w.onJob = null;
    if (j.state === "left") return;
    bg.remove();
    finish(j, name, stage, bar);
  }

  async function finish(j, name, stage, bar) {
    nav.replaceChildren();
    const msg = (t, tone) => { stage.textContent = t; stage.className = tone || ""; };
    if (j.state === "done") {
      bar.style.width = "100%";
      msg("作成しました!");
      if (w.icon) await api("POST", `/servers/${enc(name)}/icon`, { png_base64: w.icon }).catch((e) => toast(`アイコンは保存できませんでした: ${e.message}`));
      try { state.servers[name] = await api("GET", `/servers/${enc(name)}`); } catch (_) { /* 一覧が届いたら出る */ }
      nav.append(el("a", { class: "btn pri", href: routeHash({ page: "server", server: name, tab: "dash" }) }, "サーバーの画面を開く"));
      return;
    }
    if (j.state === "cancelled") msg("取り消しました。途中まで作ったファイルは片付けました。");
    else if (j.state === "unknown") msg("状態が分かりません。右下の作業の枠かサーバー一覧で確かめてください。");
    else if (j.code === "mirror_missing") msg("ミラーサイトにこのバージョンがありません");
    else msg("作成に失敗しました", "c-bad");
    if (j.message) err.textContent = j.message;
    nav.append(el("button", { type: "button", onclick: () => { w.step = 3; draw(); } }, "確認に戻る"));
    if (j.code === "mirror_missing") {
      nav.append(el("button", { type: "button", onclick: () => { w.step = 2; draw(); } }, "バージョンを選び直す"),
        el("button", { type: "button", class: "pri needs-online", onclick: () => { w.prepare = "build"; w.step = 3; draw(); create(); } }, "ビルドする(数分〜十数分)"));
    }
    applyOnline();
  }

  // ---------- 骨組み ----------
  function next() {
    // 段 0 では、バージョンはまだ決まらない(段 2 で選ぶ)ので、あとで決めるという印を渡す
    const r = nextStep(w.step, { type: EDITION[w.type] === w.ed ? w.type : "", version: w.step === 0 ? "latest" : w.version, name: w.name });
    if (r.error) { err.textContent = r.error; return; }
    if (w.step === 2 && !w.version) { err.textContent = "バージョンを選んでください(一覧の読み込みに失敗した場合は、少し待ってから選び直してください)。"; return; }
    w.step = r.step;
    draw();
  }
  function draw() {
    err.textContent = "";
    jv = null;
    createBtn = null;
    stepsBar.replaceChildren(...STEPS.map((t, i) => el("span", { class: "ws" + (i === w.step ? " on" : i < w.step ? " done" : ""), "aria-current": i === w.step ? "step" : null }, `${i + 1}. ${t}`)));
    [pickStep, serverStep, launchStep, confirmStep][w.step]();
    if (w.step === 3) {
      createBtn = el("button", { type: "button", class: "pri needs-online", onclick: create }, "作成");
      updateCreate();
    }
    put(nav, w.step ? el("button", { type: "button", onclick: () => { w.step--; draw(); } }, "戻る") : null, el("div", { class: "grow" }),
      createBtn || el("button", { type: "button", class: "pri", onclick: next }, "次へ"));
    updateCreate(); // ボタンを置いてから(置く前は何もしない)
    applyOnline();
  }
  draw();
  return { onJob: (d) => w.onJob && w.onJob(d) };
}
