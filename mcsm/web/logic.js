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
