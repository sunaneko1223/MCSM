/* 画面を触らない小さな決まりごと。node --test で確かめる(tests/web/)。 */

const PAGES = ["list", "account", "remote", "create"];

// #/list・#/account・#/remote・#/create・#/s/<名前>/<タブ>。ほかはサーバーの画面(どれかは呼ぶ側で決める)
export function parseRoute(hash) {
  const parts = String(hash || "").replace(/^#\/?/, "").split("/");
  if (parts.length === 1 && PAGES.includes(parts[0])) return { page: parts[0] };
  if (parts[0] === "s" && parts[1]) {
    try {
      return { page: "server", server: decodeURIComponent(parts[1]), tab: parts[2] || "dash" };
    } catch (_) { /* 壊れた %xx は、どのサーバーでもないとみなす */ }
  }
  return { page: "server" };
}

export function routeHash(r) {
  if (r.page !== "server") return "#/" + r.page;
  if (!r.server) return "#/";
  return "#/s/" + encodeURIComponent(r.server) + (r.tab ? "/" + r.tab : "");
}

// ログインのあとに戻る先。ほかのサイトへ飛ばされないように、この画面の中(#/…)だけにする
export function afterLogin(saved) {
  return typeof saved === "string" && saved.startsWith("#/") ? saved : "#/";
}

export function checkName(name) {
  return /^[A-Za-z0-9_]{3,16}$/.test(name || "") ? "" : "英数字と _ で 3〜16 文字にしてください";
}

export function checkPassword(pw, pw2) {
  if ((pw || "").length < 8) return { pw: "8 文字以上にしてください", pw2: "" };
  return { pw: "", pw2: pw === pw2 ? "" : "同じパスワードを入れてください" };
}

export function fmtCode(code) {
  return String(code || "").replace(/^(\d{3})(\d{3})$/, "$1 $2");
}

export function tabsAfterOpen(tabs, name) {
  return tabs.includes(name) ? tabs : [...tabs, name];
}

export function tabsAfterClose(tabs, name) {
  return tabs.filter((t) => t !== name);
}

// WebSocket をつなぎ直すまでの待ち(ミリ秒)。tries は 0 から
export function retryDelay(tries) {
  return tries < 4 ? 1000 * 2 ** tries : 10000;
}

// のこり秒 → "4:12"
export function fmtLeft(sec) {
  const s = Math.max(0, Math.floor(sec));
  return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
}

// つないでいるアドレス(host[:port])から、つなぎ方を言葉にする
export function whereFromHost(host) {
  const h = String(host || "").toLowerCase().replace(/:\d+$/, "").replace(/^\[|\]$/g, "");
  if (h.endsWith(".ts.net")) return "Tailscale";
  if (h === "localhost" || h === "::1") return "家の中(LAN)";
  const m = h.match(/^(\d{1,3})\.(\d{1,3})\.\d{1,3}\.\d{1,3}$/);
  if (!m) return "インターネット";
  const [a, b] = [+m[1], +m[2]];
  if (a === 100 && b >= 64 && b <= 127) return "Tailscale";
  if (a === 10 || a === 127 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168)) return "家の中(LAN)";
  return "インターネット";
}

// 役割でできること。need: "view" | "operate" | "admin" | "owner"(ボタンを隠すだけ。最後に止めるのは PC の RULES)
const LEVEL = { viewer: 0, operator: 1, admin: 2 };
export function can(me, need) {
  if (!me || !(me.role in LEVEL)) return false;
  if (need === "owner") return me.role === "admin" && !!me.owner;
  return LEVEL[me.role] >= ({ view: 0, operate: 1, admin: 2 }[need] ?? 9);
}

// コマンドの履歴に足す(最後と同じなら足さない。多ければ古いものを捨てる)。元の配列は変えない
export function historyPush(list, cmd, max = 50) {
  if (list[list.length - 1] === cmd) return list;
  return [...list, cmd].slice(-max);
}

// 稼働時間(Windows 版の fmt_uptime と同じ)。秒は UNIX 時刻
export function fmtUptime(startedAt, now = Date.now() / 1000) {
  if (!startedAt) return "—";
  const s = Math.max(0, Math.floor(now - startedAt));
  const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60;
  return h ? `${h}時間${m}分` : `${m}分${s % 60}秒`;
}

// 「2.8 / 6 GB」。1GB 未満は「350 MB / 4 GB」(Windows 版の mem_pair と同じ)
const gb = (mb) => (mb / 1024).toFixed(1).replace(/\.?0$/, "");
export function memPair(used, total) {
  if (!total) return used >= 1024 ? `${gb(used)} GB` : `${Math.round(used)} MB`;
  return used < 1024 ? `${Math.round(used)} MB / ${gb(total)} GB` : `${gb(used)} / ${gb(total)} GB`;
}

// PC の Web版のアドレス(http://IP:ポート の並び)から、家の中の IP を1つ
export function lanIp(addresses) {
  for (const a of addresses || []) {
    const m = String(a).match(/^https?:\/\/([^/:]+)/);
    if (m && !/^(127\.|localhost$)/.test(m[1]) && whereFromHost(m[1]) === "家の中(LAN)") return m[1];
  }
  return "";
}

// 画面を作り直すかどうかの印。ページ・サーバー・タブか、サーバーの名前の組が変わったときだけ変わる
export function viewKey(route, names) {
  // 作成の画面は、サーバーが増えても(自分が作ったものでも)作り直さない: 書きかけと進み具合が消えるため
  return JSON.stringify([route.page, route.server || "", route.tab || "", route.page === "create" ? [] : [...names].sort()]);
}

// サーバーの中のタブ(Windows 版の ServerDetailPage と同じ並び)。プロキシにはプレイヤーとワールドがない
const INNER = [["dash", "ダッシュボード"], ["console", "コンソール"], ["players", "プレイヤー"], ["worlds", "ワールド"],
  ["plugins", "プラグイン"], ["backups", "バックアップ"], ["schedules", "スケジュール"], ["settings", "設定"]];
export function innerTabs(s) {
  const k = (s && s.kind) || {};
  return INNER.filter(([key]) => {
    if (key === "players" || key === "worlds") return !k.proxy;
    if (key === "plugins") return k.addons || k.key === "bds";
    return true;
  }).map(([key, label]) => (key === "plugins" ? [key, k.key === "bds" ? "Addon" : k.addon_label || label] : [key, label]));
}

// 保存の送り方: 変えた項目と、その項目の元の値(PC が、ほかの人と重なっていないか見るため)
export function changedOnly(base, edited) {
  const changes = {}, was = {};
  for (const k of Object.keys(edited)) {
    if (JSON.stringify(base[k]) === JSON.stringify(edited[k])) continue;
    changes[k] = edited[k];
    was[k] = base[k];
  }
  return { changes, base: was };
}

// 大きさ(Windows 版の fmt_size と同じ)
export function fmtSize(n) {
  if (!n) return "—";
  for (const u of ["B", "KB", "MB", "GB"]) {
    if (n < 1024 || u === "GB") return u === "B" || u === "KB" ? `${n.toFixed(0)} ${u}` : `${n.toFixed(1)} ${u}`;
    n /= 1024;
  }
  return "—";
}

const p2 = (n) => String(n).padStart(2, "0");
// 「2026/12/17 09:05」。秒は UNIX 時刻
export function fmtTime(ts) {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  return `${d.getFullYear()}/${p2(d.getMonth() + 1)}/${p2(d.getDate())} ${p2(d.getHours())}:${p2(d.getMinutes())}`;
}

// 「12秒」「1分05秒」。記録がなければ「—」
export function fmtDuration(sec) {
  if (sec === null || sec === undefined) return "—";
  const s = Math.round(sec);
  if (s < 1) return "1秒未満";
  return s < 60 ? `${s}秒` : `${Math.floor(s / 60)}分${p2(s % 60)}秒`;
}

// 「今日 05:00」「明日 05:00」「12/08 05:00」(Windows 版の fmt_when)
export function fmtWhen(ts, now = new Date()) {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  const day0 = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((day0(d) - day0(now)) / 864e5);
  const day = { 0: "今日", 1: "明日", [-1]: "昨日" }[diff] || `${d.getMonth() + 1}/${p2(d.getDate())}`;
  return `${day} ${p2(d.getHours())}:${p2(d.getMinutes())}`;
}

// ファイル名(zip・.mcworld)から、ワールドの名前(フォルダ名)の初めの案
export function worldFileName(file) {
  return String(file).replace(/\.(zip|mcworld)$/i, "").replace(/[\\/:*?"<>|]/g, "_");
}

// 「たった今」「2 分前」「2 時間前」「2 日前」
export function ago(sec) {
  const s = Math.max(0, Math.floor(sec));
  if (s < 60) return "たった今";
  if (s < 3600) return `${Math.floor(s / 60)} 分前`;
  if (s < 86400) return `${Math.floor(s / 3600)} 時間前`;
  return `${Math.floor(s / 86400)} 日前`;
}

// 設定の「その他」で、この項目をまとめる親(Windows 版の _parent_of と同じ)。keys は Set
const CHILDREN = {
  "enable-rcon": ["broadcast-rcon-to-ops", "broadcast-console-to-ops"],
  "resource-pack": ["require-resource-pack", "resource-pack-prompt", "resource-pack-sha1", "resource-pack-id"],
};
export function parentOf(key, keys) {
  if (key.includes(".")) {
    const head = key.split(".")[0];
    for (const c of [`enable-${head}`, head]) if (keys.has(c) && c !== key) return c;
  }
  for (const [p, kids] of Object.entries(CHILDREN)) if (kids.includes(key) && keys.has(p)) return p;
  for (const c of keys) if (c !== key && key.startsWith(c + "-")) return c;
  return null;
}

// メモリの欄(Windows 版の MemInput): 512MB 単位なら GB で見せる
export const memSplit = (mb) => (mb >= 1024 && mb % 512 === 0 ? [mb / 1024, "GB"] : [mb, "MB"]);
export const memMb = (v, unit) => Math.round(unit === "GB" ? v * 1024 : v);

// JVM 引数のプリセット(Windows 版の jvm_presets_for と同じ)。[表示名, 引数, 説明, おすすめか]
const AIKAR = "-XX:+UseG1GC -XX:+ParallelRefProcEnabled -XX:MaxGCPauseMillis=200 -XX:+UnlockExperimentalVMOptions "
  + "-XX:+DisableExplicitGC -XX:+AlwaysPreTouch -XX:G1NewSizePercent=30 -XX:G1MaxNewSizePercent=40 "
  + "-XX:G1HeapRegionSize=8M -XX:G1ReservePercent=20 -XX:G1HeapWastePercent=5 -XX:G1MixedGCCountTarget=4 "
  + "-XX:InitiatingHeapOccupancyPercent=15 -XX:G1MixedGCLiveThresholdPercent=90 -XX:G1RSetUpdatingPauseTimePercent=5 "
  + "-XX:SurvivorRatio=32 -XX:+PerfDisableSharedMem -XX:MaxTenuringThreshold=1 "
  + "-Dusing.aikars.flags=https://mcflags.emc.gs -Daikars.new.flags=true";
const AIKAR_BIG = AIKAR.replace("G1NewSizePercent=30", "G1NewSizePercent=40").replace("G1MaxNewSizePercent=40", "G1MaxNewSizePercent=50")
  .replace("G1HeapRegionSize=8M", "G1HeapRegionSize=16M").replace("G1ReservePercent=20", "G1ReservePercent=15")
  .replace("InitiatingHeapOccupancyPercent=15", "InitiatingHeapOccupancyPercent=20");
// Windows 版の「IPv4を優先」(-Djava.net.preferIPv4Stack)は、Web版では通さない引数(web_jvm_args_ok)なので出さない
export const JVM_ADDONS = [["文字化け対策(UTF-8)", "-Dfile.encoding=UTF-8", "コンソールやログの日本語が化けるときに"]];
const verOf = (v) => String(v || "0").split(".").map((p) => +p.replace(/\D/g, "") || 0);
const verGe = (a, b) => { for (let i = 0; i < 3; i++) if ((a[i] || 0) !== b[i]) return (a[i] || 0) > b[i]; return true; };
export function jvmPresets(info, xmxMb) {
  const t = String(info.type || "").toLowerCase(), ver = verOf(info.version);
  const java = +info.java_major || (verGe(ver, [1, 20, 5]) ? 21 : verGe(ver, [1, 18, 0]) ? 17 : 8);
  const pm = !["", "vanilla"].includes(t);
  const out = [["なし", "", "Javaの初期設定のまま。分からなければこれ", !pm]];
  if (xmxMb >= 12 * 1024) out.push(["Aikar's flags(12GB以上向け)", AIKAR_BIG, "メモリを12GB以上にしているとき向け", pm], ["Aikar's flags", AIKAR, "Paperなどでよく使われる定番", false]);
  else out.push(["Aikar's flags", AIKAR, "Paperなどでよく使われる定番。動きのカクつきを減らす", pm]);
  out.push(["G1GC(軽め)", "-XX:+UseG1GC -XX:+ParallelRefProcEnabled -XX:MaxGCPauseMillis=200", "Aikar's より控えめな設定", false]);
  if (java >= 21) out.push(["ZGC", java < 23 ? "-XX:+UseZGC -XX:+ZGenerational" : "-XX:+UseZGC", `Java ${java}向け。メモリが多い(16GB以上)ときに止まりにくい`, false]);
  return out;
}

// ---------- サーバーの作成(Windows 版の create_wizard と同じ) ----------
// 次の段へ進めるか。段 0=種類とバージョン、段 1=名前(空でないことだけ。重なりなどは PC の言葉をそのまま出す)
export function nextStep(step, data) {
  if (step === 0 && !(data.type && data.version)) return { step, error: "サーバーの種類を選んでください" };
  if (step === 1 && !String(data.name || "").trim()) return { step, error: "名前を入れてください" };
  return { step: step + 1, error: "" };
}

// 人数と種類から、はじめのメモリ(MB)(create_wizard.suggest_memory と同じ)
export function suggestMemory(players, type) {
  if (type === "velocity" || type === "bungeecord") return 512;
  const base = players <= 5 ? 2048 : players <= 10 ? 3072 : players <= 20 ? 4096 : 6144;
  return base + (["fabric", "legacy_fabric", "forge", "neoforge", "quilt"].includes(type) ? 1024 : 0);
}

// ---------- アカウント(Windows 版の account_tab と同じ) ----------
export const deviceIcon = (label) => (String(label || "").startsWith("MCSMアプリ") ? "📱" : "🌐");
export const serversText = (s) => (s === "*" ? "すべて" : (s || []).join("・") || "なし");

// IP BAN のチェックを出すか(web_tab.is_internet_ip の目安。最後に決めるのは PC)
function isInternetIp(ip) {
  const v4 = /^(\d+)\.(\d+)\.(\d+)\.(\d+)$/.exec(ip);
  if (v4) {
    const [a, b] = [+v4[1], +v4[2]];
    return !(a === 10 || a === 127 || a === 0 || (a === 172 && b >= 16 && b < 32) || (a === 192 && b === 168)
      || (a === 169 && b === 254) || (a === 100 && b >= 64 && b < 128));
  }
  if (!ip.includes(":")) return false;
  const h = ip.toLowerCase();
  return !(h === "::1" || h === "::" || /^fe[89ab]/.test(h) || /^f[cd]/.test(h));
}
// 場所の表示(PC の web_tab.where_text と同じ): アドレスのあとに 家の中 / 家の外 / Tailscale / この PC
export function whereText(ip) {
  const s = String(ip || "");
  const v4 = /^(\d+)\.(\d+)\.\d+\.\d+$/.exec(s);
  const label = !v4 && !s.includes(":") || s === "0.0.0.0" || s === "::" ? ""
    : /^127\./.test(s) || s === "::1" ? "この PC"
      : v4 && +v4[1] === 100 && +v4[2] >= 64 && +v4[2] < 128 ? "Tailscale"
        : isInternetIp(s) ? "家の外" : "家の中";
  return label ? `${s}(${label})` : s;
}
export const internetIps =(devices) => [...new Set((devices || []).map((d) => String(d.ip || "")).filter(isInternetIp))].sort();

// Web から選べる役割(管理者にするのは PC の MCSM から)。[値, 名前, 説明]
export const WEB_ROLES = [["operator", "オペレーター", "起動・停止・コマンド・プレイヤー管理・バックアップ"],
  ["viewer", "見るだけ", "状態・コンソール・プレイヤー・モニターを見るだけ"]];
export const webRole = (role) => (WEB_ROLES.some((r) => r[0] === role) ? role : "viewer");

// サーバー一覧(Windows 版の ServerListPage と同じ言葉): 「3台 ・ 稼働中 1台」
export function listSummary(servers) {
  return `${servers.length}台 ・ 稼働中 ${servers.filter((s) => s.state === "RUNNING").length}台`;
}

// 種類・バージョン・ポート
export function listMeta(s, label = (k) => k) {
  const kind = [label((s.kind || {}).key || ""), (s.info || {}).version].filter(Boolean).join(" ");
  return (kind ? kind + " ・ " : "") + `ポート ${s.port || "—"}`;
}

// 状態の言葉。フォルダがないときはそう言う。遊んでいる人がいれば人数を足す
export function listState(s) {
  if (s.missing) return "フォルダなし";
  const n = (s.online || []).length;
  return (s.state_label || "") + (n ? ` ・ ${n}人` : "");
}

// 一覧の行のボタン: 起動か停止(できるときだけ)・削除(管理者が、止まっているときだけ)。最後に止めるのは PC の RULES
export function listButtons(s, me) {
  const a = s.allowed_actions || [];
  const run = !can(me, "operate") ? null : a.includes("start") ? "start" : a.includes("stop") ? "stop" : null;
  return { run, del: can(me, "admin") && !s.missing && ["STOPPED", "CRASHED"].includes(s.state) };
}
