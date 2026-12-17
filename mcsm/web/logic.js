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
  return JSON.stringify([route.page, route.server || "", route.tab || "", [...names].sort()]);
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
