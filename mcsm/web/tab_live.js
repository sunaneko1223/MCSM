/* サーバーの中のタブ: ダッシュボード・コンソール・プレイヤー(Windows 版と同じ項目・並び)。
   どのタブも tab(body, name) で中身を作り、{ onEvent?(d), refresh?() } を返す。 */
import { api, auth, el, modal, state, toast } from "./core.js";
import { can, fmtUptime, historyPush, lanIp, memPair } from "./logic.js";
import { applyOnline } from "./shell.js";

const enc = encodeURIComponent;
const srv = (name) => state.servers[name] || {};
const alive = (body) => body.isConnected; // 画面を移ったら止める

// 操作を送る。失敗はトーストで知らせる(成功の言葉があれば出す)
export async function run(promise, okMsg) {
  try {
    const r = await promise;
    if (okMsg) toast(okMsg);
    return r;
  } catch (e) {
    toast(e.message);
    return null;
  }
}

// http(LAN)では navigator.clipboard が使えないので、選んでコピーする方法も使う
export async function copyText(text, msg) {
  try {
    await navigator.clipboard.writeText(text);
  } catch (_) {
    const t = el("textarea", { value: text, readonly: true, class: "offscreen" });
    document.body.append(t);
    t.select();
    const ok = document.execCommand("copy");
    t.remove();
    if (!ok) { toast("コピーできませんでした"); return; }
  }
  toast(msg);
}

// 1 行の文字を聞く(キャンセルは null)
export function ask(title, labelText, placeholder, value) {
  const inp = el("input", { placeholder: placeholder || "", "aria-label": labelText, autocapitalize: "off", value: value || "" });
  setTimeout(() => inp.focus(), 0);
  return modal(title, el("label", { class: "f" }, labelText, inp), [{ text: "OK", value: () => inp.value.trim() }]);
}

// ================= ダッシュボード =================
const STATS_EVERY = 5000;
const MON_EVERY = 10000;
const MON_KINDS = ["メモリ", "CPU", "プレイヤー", "TPS"];
const MON_RANGES = [["600", "10分"], ["3600", "1時間"], ["86400", "24時間"], ["start", "起動してから"]];
const RANGE_WORDS = { 600: "この10分", 3600: "この1時間", 86400: "この24時間", start: "起動してから" };
const mon = { kind: 0, range: "3600" }; // 選んだものは画面を移っても覚えておく
let lanCache = null;
let redrawMon = null; // 窓の大きさが変わったら、今のダッシュボードのグラフを描き直す
addEventListener("resize", () => redrawMon && redrawMon());

export async function lanAddress() {
  if (lanCache === null) lanCache = auth("GET", "/status").then((st) => lanIp(st.addresses), () => ""); // 同時に呼ばれても 1 回だけ取る
  return lanCache;
}

function statCell(title) {
  const value = el("b", { class: "stat-v" }, "—");
  const sub = el("span", { class: "muted small" });
  return { node: el("div", { class: "stat" }, el("span", { class: "muted" }, title), value, sub),
    set: (v, s) => { value.textContent = v; sub.textContent = s || ""; } };
}

function seg(items, onPick) {
  const box = el("div", { class: "seg", role: "group" });
  const btns = items.map(([k, label]) => el("button", { type: "button", onclick: () => { pick(k); onPick(k); } }, label));
  const pick = (k) => btns.forEach((b, i) => b.setAttribute("aria-pressed", String(items[i][0] === k)));
  box.append(...btns);
  return { node: box, pick };
}

export function dashTab(body, name) {
  const cpu = statCell("CPU"), mem = statCell("メモリ"), up = statCell("稼働時間");
  const tips = { LAN: "同じネットワーク(家のWi-Fiなど)の人向け",
    IPv4: "外のネットワークの人向け。ポートが開いているとき(設定 → ポート)だけ出ます",
    IPv6: "外のネットワークの人向け(IPv6が使える回線同士)。ポートが開いているとき(設定 → ポート)だけ出ます" };
  const addr = {};
  const ipRows = ["LAN", "IPv4", "IPv6"].map((k) => {
    addr[k] = el("b", { class: "mono", title: tips[k] }, "—");
    return el("div", { class: "iprow" }, el("span", { class: "muted ipk", title: tips[k] }, k), addr[k],
      el("button", { class: "sm", onclick: () => addr[k].textContent !== "—" && copyText(addr[k].textContent, `${k} のアドレスをコピーしました`) }, "コピー"));
  });
  const ip = el("div", { class: "stat ip" }, el("span", { class: "muted" }, "参加方法(IP)"), ...ipRows);
  body.append(el("div", { class: "card strip" }, cpu.node, mem.node, up.node, ip));

  const now = el("b", { class: "mon-now" }, "—");
  const sub = el("span", { class: "muted" });
  const canvas = el("canvas", { class: "chart", role: "img", "aria-label": "モニターのグラフ" });
  const kinds = seg(MON_KINDS.map((t, i) => [i, t]), (k) => { mon.kind = k; drawMon(); });
  const ranges = seg(MON_RANGES, (k) => { mon.range = k; fetchMon(); });
  kinds.pick(mon.kind);
  ranges.pick(mon.range);
  body.append(el("div", { class: "card" },
    el("div", { class: "mon-head" }, el("h3", {}, "モニター"), kinds.node, el("span", { class: "grow" }), ranges.node),
    el("div", { class: "mon-cur" }, now, sub), canvas));

  let sys = null, data = null;
  const drawStats = async () => {
    const s = srv(name);
    cpu.set(s.cpu == null ? "—" : `${Math.round(s.cpu)}%`, sys ? `PC全体 ${Math.round(sys.cpu)}%` : "");
    mem.set(s.mem_mb == null ? "—" : memPair(s.mem_mb, s.xmx_mb), sys ? `PC全体 ${memPair(sys.mem_used_mb, sys.mem_total_mb)}` : "");
    up.set(fmtUptime(s.started_at));
    const lan = await lanAddress();
    const pub = s.public || {};
    addr.LAN.textContent = lan ? `${lan}:${s.port || 25565}` : "—";
    addr.IPv4.textContent = pub.v4 || "—";
    addr.IPv6.textContent = pub.v6 || "—";
  };
  const fetchStats = async () => {
    try { state.servers[name] = await api("GET", "/servers/" + enc(name)); } catch (_) { /* 前の値のまま */ }
    if (can(state.me, "admin")) sys = await api("GET", "/system").catch(() => null); // PC全体は管理者だけ見られる
    if (alive(body)) drawStats();
  };
  const drawMon = () => {
    if (!data) return;
    const r = monView(data, mon.kind, mon.range);
    now.textContent = r.now;
    sub.textContent = r.sub;
    drawChart(canvas, r.chart);
  };
  const fetchMon = async () => {
    const rng = mon.range;
    const d = await api("GET", `/servers/${enc(name)}/metrics?range=${rng}`).catch(() => null);
    if (d && rng === mon.range && alive(body)) { data = d; drawMon(); }
  };
  const tick = (fn, every) => {
    const loop = async () => {
      if (!alive(body)) return;
      try {
        if (!document.hidden && state.online) await fn();
      } finally {
        setTimeout(loop, every); // 失敗しても止めない
      }
    };
    loop();
  };
  tick(fetchStats, STATS_EVERY); // すぐ 1 回取って描く
  tick(fetchMon, MON_EVERY);
  redrawMon = () => alive(body) && drawMon();
  return { onEvent: (d) => { if (d.type === "server" || d.type === "state") drawStats(); }, refresh: () => { fetchStats(); fetchMon(); } };
}

// メトリクス → 今の値・説明・グラフの形(Windows 版の _mon_draw と同じ言葉)
function monView(d, k, range) {
  const pts = d.points || [];
  const col = [2, 1, 3, 4][k];
  let series = pts.map((p) => [p[0], p[col]]);
  const vals = series.map((p) => p[1]).filter((v) => v != null);
  const sm = (d.summary || {})[["mem_mb", "cpu", "players", "tps"][k]];
  const words = RANGE_WORDS[range];
  let empty = range === "start" && !d.running ? "サーバーが止まっています" : "まだ記録がありません";
  const base = { t0: d.t0, t1: d.t1, empty };
  if (k === 0) {
    const xmx = d.xmx_mb || 0;
    const need = Math.max(xmx, ...vals) / 1024;
    const mb = (v) => memPair(Math.round(v), null);
    return { now: sm ? mb(sm.now) : "—",
      sub: sm ? `/ 最大 ${mb(xmx)} ・ 平均 ${mb(sm.avg)} ・ いちばん多い ${mb(sm.max)}(${words})` : "",
      chart: { ...base, series, top: Math.max(4, 4 * Math.ceil(need / 4)) * 1024, limit: xmx || null,
        limitLabel: `最大 ${memPair(xmx, null)}(-Xmx)`, color: "#34d399", fmt: (v) => memPair(v, null) } };
  }
  if (k === 1) {
    return { now: sm ? `${Math.round(sm.now)}%` : "—",
      sub: sm ? `PC全体に対して ・ 平均 ${Math.round(sm.avg)}% ・ いちばん高い ${Math.round(sm.max)}%(${words})` : "",
      chart: { ...base, series, top: 100, color: "#f59e0b", fmt: (v) => `${Math.round(v)}%` } };
  }
  if (k === 2) {
    return { now: sm ? `${Math.round(sm.now)}人` : "—",
      sub: sm ? `平均 ${sm.avg.toFixed(1)}人 ・ いちばん多い ${Math.round(sm.max)}人(${words})` : "",
      chart: { ...base, series, top: 4 * Math.ceil(Math.max(5, ...vals) / 4), color: "#a78bfa", fmt: (v) => `${Math.round(v)}人` } };
  }
  if (!d.tps_supported) {
    empty = "このサーバーでは TPS を取れません(プロキシ、1.20.2 以前の Vanilla・Fabric など)";
    series = [];
  }
  const has = sm && series.length;
  return { now: has ? sm.now.toFixed(1) : "—",
    sub: has ? `TPS ・ 平均 ${sm.avg.toFixed(1)} ・ いちばん低い ${sm.min.toFixed(1)}(${words}) ・ 20 が正常` : "",
    chart: { ...base, empty, series, top: 20, limit: 20, limitLabel: "20(正常)", color: "#60a5fa", fmt: (v) => v.toFixed(0) } };
}

function drawChart(c, o) {
  const dpr = devicePixelRatio || 1;
  const w = (c.width = c.clientWidth * dpr), h = (c.height = c.clientHeight * dpr);
  const g = c.getContext("2d");
  const left = 56 * dpr, pad = 8 * dpr, ph = h - pad * 2, pw = w - left - pad;
  const y = (v) => pad + ph - (v / o.top) * ph;
  g.font = `${11 * dpr}px sans-serif`;
  g.lineWidth = 1;
  for (let i = 0; i <= 4; i++) { // 目盛り
    const v = (o.top * i) / 4;
    g.strokeStyle = "#262b35";
    g.beginPath(); g.moveTo(left, y(v)); g.lineTo(w - pad, y(v)); g.stroke();
    g.fillStyle = "#aab3c2";
    g.fillText(o.fmt(v), 4 * dpr, y(v) + 4 * dpr);
  }
  if (o.limit) { // 点線: メモリの最大・TPS 20
    g.setLineDash([4 * dpr, 4 * dpr]);
    g.strokeStyle = "#aab3c2";
    g.beginPath(); g.moveTo(left, y(o.limit)); g.lineTo(w - pad, y(o.limit)); g.stroke();
    g.setLineDash([]);
    g.fillText(o.limitLabel, left + 6 * dpr, y(o.limit) - 4 * dpr);
  }
  const pts = o.series.filter((p) => p[1] != null);
  if (!pts.length) {
    g.fillStyle = "#aab3c2";
    g.fillText(o.empty, left + 12 * dpr, pad + 24 * dpr);
    return;
  }
  g.strokeStyle = o.color;
  g.lineWidth = 2 * dpr;
  g.beginPath();
  let first = true;
  for (const [t, v] of o.series) {
    if (v == null) { first = true; continue; } // 止まっていた間は線をつながない
    const x = left + ((t - o.t0) / (o.t1 - o.t0 || 1)) * pw;
    if (first) g.moveTo(x, y(v)); else g.lineTo(x, y(v));
    first = false;
  }
  g.stroke();
}

// ================= コンソール =================
const MAX_LINES = 3000;
const HIST_KEY = "mcsm.cmds"; // コマンドの履歴(この端末の中だけ、50 件)
const FILTERS = [["ALL", "すべて"], ["INFO", "情報"], ["WARN", "警告"], ["ERROR", "エラー"]];
const readHist = () => {
  try {
    const h = JSON.parse(localStorage.getItem(HIST_KEY));
    return Array.isArray(h) ? h.filter((x) => typeof x === "string") : [];
  } catch (_) { return []; }
};

function levelOf(text, level) {
  if (text.startsWith("[MCSM] ")) return "MCSM";
  if (level === "WARN" || level === "ERROR") return level;
  if (level === "FATAL") return "ERROR";
  if (/\b(WARN|WARNING)\b/.test(text)) return "WARN";
  if (/\b(ERROR|SEVERE|FATAL)\b/.test(text)) return "ERROR";
  return "INFO";
}

export function consoleTab(body, name) {
  let lines = []; // { t, lv }
  let level = "ALL", query = "";
  const view = el("div", { class: "console", role: "log", "aria-live": "off", tabindex: "0" });
  const banner = el("div", { class: "prev hidden" });
  const auto = el("input", { type: "checkbox", checked: true });
  const shows = (l) => (level === "ALL" || l.lv === level || (level === "INFO" && l.lv === "MCSM"))
    && (!query || l.t.toLowerCase().includes(query));
  const lineEl = (l) => el("div", { class: l.lv === "INFO" ? null : l.lv }, l.t);
  const toBottom = () => { if (auto.checked) view.scrollTop = view.scrollHeight; };
  const redraw = () => { view.replaceChildren(...lines.filter(shows).map(lineEl)); toBottom(); };
  const add = (t, lv) => {
    const l = { t, lv: levelOf(t, lv) };
    lines.push(l);
    if (lines.length > MAX_LINES + 500) lines = lines.slice(-MAX_LINES); // 毎行ではなく、まとめて捨てる
    if (!shows(l)) return;
    view.append(lineEl(l));
    while (view.childNodes.length > MAX_LINES) view.firstChild.remove();
    toBottom();
  };
  view.addEventListener("scroll", () => { // 上に戻したら止め、いちばん下まで来たら戻す(Windows 版と同じ)
    auto.checked = view.scrollTop + view.clientHeight >= view.scrollHeight - 30;
  });
  auto.addEventListener("change", toBottom);

  const search = el("input", { type: "search", placeholder: "ログを検索", "aria-label": "ログを検索",
    oninput: (e) => { query = e.target.value.toLowerCase(); redraw(); } });
  const filter = el("select", { "aria-label": "表示するログの種類", onchange: (e) => { level = e.target.value; redraw(); } },
    ...FILTERS.map(([k, t]) => el("option", { value: k }, "表示: " + t)));
  const shown = () => lines.filter(shows).map((l) => l.t).join("\n");
  body.append(el("div", { class: "cbar" }, search, filter,
    el("button", { class: "sm", onclick: () => copyText(shown(), "コピーしました") }, "コピー"),
    el("button", { class: "sm", onclick: () => { lines = []; redraw(); } }, "クリア")),
  banner, view, el("label", { class: "autos small muted" }, auto, "オートスクロール"));

  // コマンド欄(オペレーターから)。動いていないときは押せない
  let input = null, send = null;
  if (can(state.me, "operate")) {
    let hist = readHist(), pos = hist.length, draft = "";
    input = el("input", { placeholder: "コマンドを入力(Enterで送信・↑↓で履歴)  例: say こんにちは", "aria-label": "コマンド",
      autocapitalize: "off", autocomplete: "off", class: "needs-online" });
    const go = async () => {
      const t = input.value.trim();
      if (!t) return;
      hist = historyPush(readHist(), t);
      try { localStorage.setItem(HIST_KEY, JSON.stringify(hist)); } catch (_) { /* 覚えられなくても送れる */ }
      pos = hist.length;
      input.value = "";
      await run(api("POST", `/servers/${enc(name)}/command`, { text: t }));
    };
    input.addEventListener("keydown", (e) => {
      if (e.isComposing) return;
      if (e.key === "Enter") { e.preventDefault(); go(); return; }
      if (e.key !== "ArrowUp" && e.key !== "ArrowDown") return;
      e.preventDefault();
      if (pos === hist.length) draft = input.value;
      pos = Math.max(0, Math.min(hist.length, pos + (e.key === "ArrowUp" ? -1 : 1)));
      input.value = pos === hist.length ? draft : hist[pos];
    });
    send = el("button", { class: "pri needs-online", onclick: go }, "送信");
    body.append(el("div", { class: "cmd" }, input, send));
  }
  const syncInput = () => {
    if (!input) return;
    const on = (srv(name).allowed_actions || []).includes("send_command");
    for (const e of [input, send]) {
      if (e.dataset.off) continue; // つながっていない間は applyOnline に任せる
      e.disabled = !on;
    }
    input.placeholder = on ? "コマンドを入力(Enterで送信・↑↓で履歴)  例: say こんにちは" : "サーバーが動いているときに送れます";
  };

  const load = async () => {
    const d = await api("GET", `/servers/${enc(name)}/console?lines=500`).catch((e) => { toast(e.message); return null; });
    if (!d || !alive(body)) return;
    lines = d.lines.slice(-MAX_LINES).map((t) => ({ t, lv: levelOf(t, "") }));
    const when = d.stopped_at ? new Date(d.stopped_at * 1000).toLocaleString("ja-JP", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }) : "";
    banner.textContent = "■ 停止中 ・ 下は前回の起動のログです" + (when ? `(停止: ${when})` : "");
    banner.classList.toggle("hidden", !d.previous);
    redraw();
  };
  syncInput();
  load();
  return {
    onEvent: (d) => {
      if (d.type === "log") add(d.text, d.level);
      else if (d.type === "state" && d.new === "STARTING") banner.classList.add("hidden");
      else if (d.type === "server") syncInput();
    },
    refresh: () => { syncInput(); load(); }, // つながり直したら、切れていた間の行を取り直す
  };
}

// ================= プレイヤー =================
// Windows 版の右クリックメニューの代わりに、行ごとにボタンを出す
let playersPanel = 0;

export function playersTab(body, name) {
  const op = can(state.me, "operate");
  const bar = el("div", { class: "seg lists", role: "tablist" });
  const hint = el("div", { class: "muted small hint" });
  const list = el("div", { class: "card plist" });
  const addInput = el("input", { autocapitalize: "off", autocomplete: "off", "aria-label": "プレイヤー名" });
  const addBtn = el("button", { class: "pri needs-online" }, "追加");
  body.append(bar, hint, list);
  if (op) body.append(el("div", { class: "cmd" }, addInput, addBtn));
  let d = null;

  const be = () => d && (d.style === "bds" || d.style === "txt");
  const bds = () => d && d.style === "bds";
  const nameHint = () => (be() ? "Xbox のゲーマータグ(英数字・_・空白、16文字まで)" : "プレイヤー名(英数字と _ 、16文字まで)");
  const act = async (action, target, reason = "") => {
    const r = await run(api("POST", `/servers/${enc(name)}/players`, { action, target, reason }),
      d.running ? "サーバーに送りました" : "保存しました");
    if (r) setTimeout(() => alive(body) && load(), d.running ? 800 : 0); // 稼働中はサーバーがファイルを書くのを待つ
  };
  const reason = (title) => ask(title, "理由(空でもOK)");
  const kick = async (n) => { const r = await reason(`${n} をキック`); if (r !== null) act("kick", n, r); };
  const ban = async (n) => {
    const r = await reason(`${n} をBAN`);
    if (r === null) return;
    const ok = await modal("BANの確認", el("p", {}, `「${n}」をBANします。解除するまでこのサーバーに入れなくなります。よろしいですか?`),
      [{ text: "BANする", cls: "dan", value: () => true }]);
    if (ok) act("ban", n, r);
  };
  const banIp = async () => {
    const ip = await ask("IPでBAN", "IPアドレス");
    if (!ip) return;
    const r = await reason("IPでBAN");
    if (r !== null) act("ban_ip", ip, r);
  };
  const btn = (text, onclick, cls) => el("button", { class: "sm needs-online" + (cls ? " " + cls : ""), onclick }, text);

  // [タイトル, 説明, 行, 追加の操作]
  const panels = () => {
    const isOp = (n) => d.ops.some((o) => o.name.toLowerCase() === n.toLowerCase());
    const online = d.online.map((n) => [n, op ? [isOp(n) ? btn("OPを外す", () => act("deop", n)) : btn("OPにする", () => act("op", n)),
      btn("キック…", () => kick(n)), bds() ? null : btn("BAN…", () => ban(n), "dan")] : []]);
    const rm = (items, action, text) => items.map((i) => [i.name, op ? [btn(text, () => act(action, i.name))] : []]);
    const bans = [...d.bans.map((i) => [i.name + (i.reason ? ` ・ ${i.reason}` : ""), op ? [btn("BANを解除", () => act("pardon", i.name))] : []]),
      ...(d.ipbans || []).map((i) => [`IP ${i.ip}` + (i.reason ? ` ・ ${i.reason}` : ""), op ? [btn("BANを解除", () => act("pardon_ip", i.ip))] : []])];
    return [
      [d.online.length ? `Onlinelist (${d.online.length})` : "Onlinelist", "今入っている人", online, null],
      ["OPlist", bds() ? "OP(オペレーター)。統合版公式は、一度入ったことがある人だけOPにできます" : "OP(コマンドが使える人)",
        rm(d.ops, "deop", "OPから外す"), "op"],
      [bds() ? "Allowlist" : "Whitelist", bds() ? "許可リストがオンのとき、入れる人(名前だけで追加できます)" : "ホワイトリストがオンのとき、入れる人",
        rm(d.whitelist, "whitelist_remove", bds() ? "許可リストから外す" : "ホワイトリストから外す"), "whitelist_add"],
      bds() ? null : ["Blacklist", "BANした人(IPでのBANも)", bans, "ban"],
    ];
  };

  const draw = () => {
    if (!d) return;
    const ps = panels();
    if (!ps[playersPanel]) playersPanel = 0;
    bar.replaceChildren(...ps.map((p, i) => p && el("button", { type: "button", role: "tab", "aria-selected": String(i === playersPanel),
      onclick: () => { playersPanel = i; draw(); } }, p[0])).filter(Boolean));
    const [, desc, rows, addAct] = ps[playersPanel];
    hint.textContent = desc;
    const empty = playersPanel === 0 ? (d.running ? "いま参加している人はいません" : "サーバーが止まっています") : "まだいません";
    list.replaceChildren(...(rows.length ? rows.map(([label, acts]) => el("div", { class: "prow" },
      el("div", { class: "av", "aria-hidden": "true" }, label[0] ? label[0].toUpperCase() : "?"), el("span", { class: "grow" }, label), ...acts))
      : [el("div", { class: "muted" }, empty)]),
    ...(op && playersPanel === 3 ? [el("div", { class: "prow" }, el("span", { class: "grow" }), btn("IPでBAN…", banIp))] : []));
    if (op) {
      addInput.disabled = addBtn.disabled = !addAct;
      addInput.placeholder = addAct ? nameHint() : "Onlinelist には追加できません(OPlist などに切り替えてください)";
      addInput.title = d.running ? "稼働中なので、サーバーにコマンドとして送ります"
        : be() ? "停止中なので、ファイルに直接書き込みます" : "停止中なので、ファイルに直接書き込みます(名前はネットで確認します)";
      addBtn.title = addAct ? { op: "OPにする", whitelist_add: "ホワイトリストに追加", ban: "BANする" }[addAct] : "";
    }
    applyOnline();
  };
  const add = async () => {
    const addAct = panels()[playersPanel][3];
    const n = addInput.value.trim();
    if (!addAct || !n) return;
    let r = "";
    if (addAct === "ban") { r = await reason("BANする"); if (r === null) return; }
    addInput.value = "";
    act(addAct, n, r);
  };
  addBtn.addEventListener("click", add);
  addInput.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) add(); });

  const load = async () => {
    const r = await api("GET", `/servers/${enc(name)}/players`).catch((e) => { toast(e.message); return null; });
    if (r && alive(body)) { d = r; draw(); }
  };
  load();
  return {
    onEvent: (e) => {
      if (e.type === "players" && d) { d.online = e.online; draw(); }
      else if (e.type === "state" && (e.new === "RUNNING" || e.new === "STOPPED" || e.new === "CRASHED")) load();
    },
    refresh: load,
  };
}
