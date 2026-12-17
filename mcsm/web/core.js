/* 画面の小物と PC とのやりとり。文字は必ず textContent で入れる(HTML として読まない)。 */
import { retryDelay } from "./logic.js";

export const state = { me: null, pc: "", device: "", servers: {}, online: true };

export function el(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "value") e.value = v;
    else if (k === "checked") e.checked = !!v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const c of kids.flat()) {
    if (c !== null && c !== undefined && c !== false) e.append(c instanceof Node ? c : String(c));
  }
  return e;
}

export function toast(text) {
  const d = el("div", { class: "toast", role: "status" }, text);
  document.body.append(d);
  setTimeout(() => d.remove(), 3500);
}

// buttons: [{text, cls?, value: () => 返す値}]。キャンセル(閉じる)か外を押すと null
export function modal(title, body, buttons, cancelText = "キャンセル") {
  return new Promise((res) => {
    const bg = el("div", { class: "modal-bg" });
    const close = (v) => { bg.remove(); res(v); };
    const row = el("div", { class: "modal-btns" },
      el("button", { onclick: () => close(null) }, cancelText),
      ...(buttons || []).map((b) => el("button", { class: b.cls || "pri", onclick: () => close(b.value()) }, b.text)));
    bg.append(el("div", { class: "modal", role: "dialog", "aria-modal": "true" }, el("h3", {}, title), body, row));
    bg.addEventListener("click", (e) => { if (e.target === bg) close(null); });
    document.body.append(bg);
  });
}

// ログインが切れたとき。今の画面を覚えて読み直すと、ログイン画面(「ログインが切れました」)になる
export function onLoggedOut() {
  sessionStorage.setItem("mcsm.back", location.hash || "#/");
  location.reload();
}

async function request(base, method, path, body, watch401) {
  let r;
  try {
    r = await fetch(base + path, {
      method,
      credentials: "same-origin",
      headers: method === "GET" ? {} : { "Content-Type": "application/json", "x-mcsm": "1" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (_) {
    throw Object.assign(new Error("PC の MCSM とつながりません"), { status: 0, data: {} });
  }
  const d = await r.json().catch(() => ({}));
  if (r.status === 401 && watch401) onLoggedOut();
  if (!r.ok) throw Object.assign(new Error(d.message || "エラーになりました"), { status: r.status, data: d });
  return d;
}

export const api = (method, path, body) => request("/web/api/v1", method, path, body, true);
export const auth = (method, path, body) => request("/web/api/auth", method, path, body, false);
export const webApi = (method, path, body) => request("/web/api", method, path, body, true); // upload・export など /v1 の外
export const me = (method, path, body) => request("/web/api/me", method, path, body, true);

function setOnline(online, onEvent) {
  if (state.online === online) return;
  state.online = online;
  document.body.classList.toggle("offline", !online);
  onEvent({ type: "online", online }); // つながり直したら、呼ぶ側が画面を取り直す
}

// /web/api/events の WebSocket。切れたら 1・2・4・8 秒、そのあとは 10 秒ごとにつなぎ直す
export function events(onEvent) {
  let tries = 0;
  const connect = () => {
    const ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/web/api/events");
    ws.onopen = () => { tries = 0; setOnline(true, onEvent); };
    ws.onmessage = (m) => {
      let d;
      try { d = JSON.parse(m.data); } catch (_) { return; }
      onEvent(d);
    };
    ws.onclose = (e) => {
      if (e.code === 4401) { onLoggedOut(); return; }
      setOnline(false, onEvent);
      setTimeout(connect, retryDelay(tries));
      tries++;
    };
  };
  connect();
}
