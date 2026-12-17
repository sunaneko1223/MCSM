/* サーバーの中のタブ: バックアップ・スケジュール(Windows 版の backups_tab / schedule_tab と同じ項目・並び)。
   「保存先を開く」は PC の中の場所を開く操作なので作らない。
   どのタブも tab(body, name) で中身を作り、{ onEvent?(d), refresh?() } を返す。 */
import { api, el, modal, state, toast } from "./core.js";
import { can, fmtDuration, fmtSize, fmtTime, fmtWhen } from "./logic.js";
import { applyOnline } from "./shell.js";
import { progressBox, sendToTrash } from "./tab_files.js";
import { ask } from "./tab_live.js";
import { saveEdit } from "./tab_settings.js";

const enc = encodeURIComponent;
const alive = (body) => body.isConnected; // 画面を移ったら止める
const DAYS = "月火水木金土日";
const ALL_DAYS = [0, 1, 2, 3, 4, 5, 6];
const para = (t) => el("p", {}, t);

// 競合の画面に出す項目の名前
const BACKUP_LABELS = { enabled: "自動バックアップ", mode: "間隔", hours: "間隔(時間)", time: "時間", days: "曜日", skip_stopped: "止まっているときはやらない",
  keep: "自動バックアップを残す数", max_days: "古すぎるものを消す日数" };
const TASK_LABELS = { enabled: "有効", kind: "やること", time: "時間", days: "曜日", command: "内容", notify_min: "チャット通知", only_empty: "プレイヤーがいないときに実行" };

// 設定の 1 行: 左に名前と説明、右に操作
const setRow = (title, desc, control) => el("div", { class: "srow" },
  el("div", {}, el("b", {}, title), desc ? el("div", { class: "muted small" }, desc) : null), control);

// 月〜日を 1 つずつ選ぶ
function daysPicker(days) {
  const on = new Set(days);
  const btns = [...DAYS].map((c, i) => el("button", { type: "button", "aria-pressed": String(on.has(i)),
    onclick: (e) => { on.has(i) ? on.delete(i) : on.add(i); e.currentTarget.setAttribute("aria-pressed", String(on.has(i))); } }, c));
  return { node: el("div", { class: "seg days", role: "group", "aria-label": "曜日" }, btns), get: () => [...on].sort() };
}

// ================= バックアップ =================
const INTERVALS = [1, 3, 6, 12].map((h) => [`interval:${h}`, `${h}時間ごと`]).concat([["daily:0", "毎日決まった時間"]]);

// 自動バックアップの設定。保存したら true。曜日が空のまま「毎日決まった時間」は開き直す
async function backupSettings(name) {
  let b;
  try { b = await api("GET", `/servers/${enc(name)}/backup-settings`); } catch (e) { toast(e.message); return false; }
  let init = b;
  for (;;) {
    const enabled = el("input", { type: "checkbox", role: "switch", checked: !!init.enabled, "aria-label": "自動バックアップ" });
    const freq = el("select", { "aria-label": "間隔" }, INTERVALS.map(([v, t]) => el("option", { value: v }, t)));
    freq.value = init.mode === "daily" ? "daily:0" : `interval:${init.hours || 6}`;
    const time = el("input", { type: "time", value: init.time || "03:00", "aria-label": "時間" });
    const days = daysPicker(init.days || ALL_DAYS);
    const skip = el("input", { type: "checkbox", role: "switch", checked: init.skip_stopped !== false, "aria-label": "止まっているときはやらない" });
    const keep = el("input", { type: "number", min: 1, max: 999, value: init.keep ?? 10, "aria-label": "自動バックアップを残す数" });
    const maxDays = el("input", { type: "number", min: 0, max: 3650, value: init.max_days ?? 0, "aria-label": "古すぎるものを消す日数" });
    const daily = [setRow("時間", "", time), setRow("曜日", "", days.node)];
    const sync = () => daily.forEach((r) => r.classList.toggle("hidden", freq.value !== "daily:0"));
    freq.addEventListener("change", sync);
    sync();
    const r = await modal("バックアップの設定", el("div", {},
      setRow("自動バックアップ", "決めた間隔で、サーバーを止めずにバックアップを作ります。", enabled),
      setRow("間隔", "「毎日決まった時間」なら、時間と曜日も選べます。", freq), ...daily,
      setRow("止まっているときはやらない", "サーバーが止まっている間は、中身が変わらないので作りません。", skip),
      setRow("自動バックアップを残す数(個)", "こえたら古い順にごみ箱へ。手動で作ったものは消しません。", keep),
      setRow("古すぎるものを消す(日・0 で決めない)", "この日数より古い自動バックアップを消します。", maxDays)),
    [{ text: "保存", value: () => {
      const [mode, h] = freq.value.split(":");
      const picked = days.get();
      return { enabled: enabled.checked, mode, hours: mode === "interval" ? +h : b.hours, time: time.value || "03:00",
        days: mode === "daily" ? picked : b.days, skip_stopped: skip.checked, keep: +keep.value || 10, max_days: +maxDays.value || 0, _noDays: !picked.length };
    } }]);
    if (!r) return false;
    const { _noDays, ...edited } = r;
    if (edited.mode === "daily" && _noDays) { toast("曜日を1つ以上選んでください"); init = { ...edited, days: [] }; continue; }
    const saved = await saveEdit("POST", `/servers/${enc(name)}/backup-settings`, b, edited, { labels: BACKUP_LABELS });
    if (saved === "theirs") return backupSettings(name); // 読み直して開き直す(自分の入力は捨てる)
    if (saved) { toast("バックアップの設定を保存しました"); return true; }
    return false;
  }
}

export function backupsTab(body, name) {
  const adm = can(state.me, "admin"), op = can(state.me, "operate");
  const up = progressBox();
  const bar = el("div", { class: "fr end" });
  const wrap = el("div", { class: "card tw" });
  const empty = el("div", { class: "muted" }, "まだバックアップはありません。");
  const tip = el("div", { class: "muted small" });
  let items = null;
  body.append(up.node, bar, wrap, empty, tip);
  const post = (path, b) => api("POST", `/servers/${enc(name)}/${path}`, b);
  const isStopped = () => ["STOPPED", "CRASHED"].includes((state.servers[name] || {}).state);
  // 仕事を始めて、終わるまで見守る(右下の作業の枠にも出る)
  const job = async (start, text) => {
    try {
      const r = await start();
      const ok = await up.follow(r.job, text);
      if (ok) toast(text + "が終わりました");
    } catch (e) { toast(e.message); }
    if (alive(body)) load();
  };

  const create = async () => {
    const note = await ask("今すぐバックアップ", "メモ(空でもOK)");
    if (note !== null) job(() => post("backups", { note }), "バックアップ");
  };
  const restore = async (b) => {
    const ok = await modal("バックアップから復元", para(`${fmtTime(b.created_at)} の状態に戻します。今の状態は「復元前」として自動でバックアップするので、あとから戻せます。復元しますか?`),
      [{ text: "復元する", cls: "dan", value: () => true }]);
    if (ok) job(() => post("backups/restore", { backup_id: b.id, confirm_name: name }), "復元");
  };
  const editNote = async (b) => {
    const note = await ask("メモ", "メモ", "", b.note || "");
    if (note === null) return;
    try { await post(`backups/${enc(b.id)}/note`, { note }); } catch (e) { toast(e.message); }
    if (alive(body)) load();
  };
  const del = async (b) => {
    const ok = await modal("バックアップを削除", para(`${fmtTime(b.created_at)} のバックアップを削除します(ごみ箱へ)。`), [{ text: "削除する", cls: "dan", value: () => true }]);
    if (ok && await sendToTrash((x) => post(`backups/${enc(b.id)}/delete`, x), "ごみ箱に移せませんでした。完全に削除しますか?(元に戻せません)") && alive(body)) load();
  };

  const draw = () => {
    if (!items) return;
    const stopped = isStopped();
    bar.replaceChildren(
      op ? el("button", { class: "pri needs-online", onclick: create }, "+ バックアップを作成") : "",
      adm ? el("button", { class: "needs-online", onclick: () => backupSettings(name) }, "設定") : "");
    empty.classList.toggle("hidden", !!items.length);
    wrap.classList.toggle("hidden", !items.length);
    wrap.replaceChildren(el("table", { class: "tbl" },
      el("thead", {}, el("tr", {}, ["日時", "種類", "大きさ", "かかった時間", "メモ", ""].map((h) => el("th", {}, h)))),
      el("tbody", {}, items.map((b) => el("tr", {}, el("td", {}, fmtTime(b.created_at)), el("td", {}, b.kind_label || ""), el("td", {}, fmtSize(b.size)),
        el("td", {}, fmtDuration(b.duration_s)), el("td", {}, b.note || ""),
        el("td", { class: "acts" }, adm ? [
          el("button", { class: "sm needs-online", disabled: !stopped, title: stopped ? "" : "サーバーを停止してから", onclick: () => restore(b) }, "復元…"),
          el("button", { class: "sm needs-online", onclick: () => editNote(b) }, "メモを書く…"),
          el("button", { class: "sm dan needs-online", onclick: () => del(b) }, "削除…")] : []))))));
    tip.textContent = "ワールド・設定・プラグインを丸ごと保存します(server.jar やログは入れません)。"
      + ((state.servers[name] || {}).state === "RUNNING" ? "稼働中は保存を一時停止してから取ります。" : "");
    applyOnline();
  };
  const load = async () => {
    const r = await api("GET", `/servers/${enc(name)}/backups`).catch((e) => { toast(e.message); return null; });
    if (r && alive(body)) { items = r.backups; draw(); }
  };
  load();
  return { onEvent: (e) => { if (e.type === "state") draw(); }, refresh: load };
}

// ================= スケジュール =================
const KINDS = [["start", "起動"], ["stop", "停止"], ["restart", "再起動"], ["command", "コマンド"]];
const NOTIFY = [[0, "しない"], [1, "1分前から"], [5, "5分前から"], [10, "10分前から"], [30, "30分前から"]];
const NEW_TASK = { kind: "restart", time: "05:00", days: ALL_DAYS, notify_min: 5, only_empty: false, command: "", enabled: true };

// 予定を 1 つ編集する。保存を押したら入れた値、やめたら null
function editTask(t, isNew) {
  let kind = t.kind;
  const time = el("input", { type: "time", value: t.time, "aria-label": "時間" });
  const days = daysPicker(t.days);
  const cmd = el("input", { value: t.command || "", placeholder: "送るコマンド(先頭の / はいりません)", "aria-label": "内容", autocapitalize: "off" });
  const notify = el("select", { "aria-label": "チャット通知" }, NOTIFY.map(([v, l]) => el("option", { value: v }, l)));
  notify.value = String(t.notify_min || 0);
  const only = el("input", { type: "checkbox", role: "switch", checked: !!t.only_empty, "aria-label": "プレイヤーがいないときに実行" });
  const cmdRow = setRow("内容", "", cmd);
  const notifyDesc = el("div", { class: "muted small" });
  const opts = el("div", {}, el("h3", {}, "オプション"),
    el("div", { class: "srow" }, el("div", {}, el("b", {}, "チャット通知"), notifyDesc), notify),
    setRow("プレイヤーがいないときに実行", "誰か参加しているときは、今回は実行しません。", only));
  const kinds = el("div", { class: "seg", role: "group", "aria-label": "やること" });
  const sync = () => {
    [...kinds.children].forEach((b, i) => b.setAttribute("aria-pressed", String(KINDS[i][0] === kind)));
    cmdRow.classList.toggle("hidden", kind !== "command");
    opts.classList.toggle("hidden", kind !== "stop" && kind !== "restart");
    notifyDesc.textContent = `${KINDS.find(([k]) => k === kind)[1]}する前に、チャットで知らせます(例: 5分前・1分前・10秒前)。`;
  };
  kinds.append(...KINDS.map(([k, l]) => el("button", { type: "button", onclick: () => { kind = k; sync(); } }, l)));
  sync();
  const form = el("div", {}, setRow("やること", "", kinds), setRow("時間", "", time), setRow("曜日", "", days.node), cmdRow, opts);
  const out = () => ({ kind, time: time.value, days: days.get(), enabled: t.enabled !== false,
    command: kind === "command" ? cmd.value.trim().replace(/^\/+/, "") : t.command || "",
    notify_min: kind === "stop" || kind === "restart" ? +notify.value : t.notify_min || 0,
    only_empty: kind === "stop" || kind === "restart" ? only.checked : !!t.only_empty });
  return modal(isNew ? "スケジュールを追加" : "スケジュールを編集", form, [{ text: "保存", value: out }]);
}

export function schedulesTab(body, name) {
  const adm = can(state.me, "admin"), op = can(state.me, "operate");
  const bar = el("div", { class: "fr" });
  const wrap = el("div", { class: "card tw" });
  const empty = el("div", { class: "muted" }, "まだスケジュールはありません。「+ スケジュールを追加」から作れます。");
  let tasks = null;
  const path = (id = "") => `/servers/${enc(name)}/schedules${id ? "/" + enc(id) : ""}`;

  // 入れた値を確かめて、だめなら理由を出して開き直す
  const edit = async (task) => {
    let init = task || NEW_TASK;
    for (;;) {
      const r = await editTask(init, !task);
      if (!r) return;
      const bad = !r.days.length ? "曜日を1つ以上選んでください" : r.kind === "command" && !r.command ? "コマンドの内容を入れてください" : "";
      if (bad) { toast(bad); init = r; continue; }
      try {
        if (task) { if (await saveEdit("PUT", path(task.id), task, r, { labels: TASK_LABELS }) === null) return; } else await api("POST", path(), r);
      } catch (e) { toast(e.message); return; }
      if (alive(body)) load();
      return;
    }
  };
  const toggle = async (t, on) => { await saveEdit("PUT", path(t.id), t, { ...t, enabled: on }, { labels: TASK_LABELS }); if (alive(body)) load(); };
  const runNow = async (t) => {
    const ok = await modal("今すぐ実行", para(`「${t.kind_label}」を今すぐ実行しますか?(チャット通知は待たずに実行します)`), [{ text: "実行する", value: () => true }]);
    if (!ok) return;
    try { toast((await api("POST", path(t.id) + "/run")).message || "実行しました"); } catch (e) { toast(e.message); }
    if (alive(body)) load();
  };
  const del = async (t) => {
    const ok = await modal("削除", para(`このスケジュールを削除しますか?\n${t.kind_label} ・ ${t.when}`), [{ text: "削除する", cls: "dan", value: () => true }]);
    if (!ok) return;
    try { await api("DELETE", path(t.id)); } catch (e) { toast(e.message); }
    if (alive(body)) load();
  };

  const draw = () => {
    if (!tasks) return;
    bar.replaceChildren(el("div", { class: "grow" }, el("h3", {}, "スケジュール"),
      el("div", { class: "muted small" }, "決めた時間に、起動・停止・再起動・コマンドを自動で行います。MCSMの画面を閉じていても動きます。")),
    adm ? el("button", { class: "pri needs-online", onclick: () => edit(null) }, "+ スケジュールを追加") : "");
    empty.classList.toggle("hidden", !!tasks.length);
    wrap.classList.toggle("hidden", !tasks.length);
    wrap.replaceChildren(el("table", { class: "tbl" },
      el("thead", {}, el("tr", {}, ["有効", "やること", "内容・オプション", "いつ", "次回", "前回", ""].map((h) => el("th", {}, h)))),
      el("tbody", {}, tasks.map((t) => el("tr", {},
        el("td", {}, el("input", { type: "checkbox", role: "switch", checked: !!t.enabled, disabled: !adm, "aria-label": `${t.kind_label} ${t.when} を有効にする`,
          onchange: (e) => toggle(t, e.target.checked) })),
        el("td", {}, t.kind_label), el("td", {}, t.summary || ""), el("td", {}, t.when),
        el("td", {}, t.enabled ? fmtWhen(t.next_run) : "(無効)"),
        el("td", { title: t.last_result || "" }, t.last_run ? fmtWhen(t.last_run) + (t.last_ok ? " ✓" : " ✕") : "—"),
        el("td", { class: "acts" }, [
          adm ? el("button", { class: "sm needs-online", onclick: () => edit(t) }, "編集…") : null,
          op ? el("button", { class: "sm needs-online", onclick: () => runNow(t) }, "今すぐ実行") : null,
          adm ? el("button", { class: "sm dan needs-online", onclick: () => del(t) }, "削除…") : null]))))));
    applyOnline();
  };
  const load = async () => {
    const r = await api("GET", path()).catch((e) => { toast(e.message); return null; });
    if (r && alive(body)) { tasks = r.tasks; draw(); }
  };
  body.append(bar, wrap, empty);
  load();
  return { onEvent: (e) => { if (e.type === "schedules") load(); }, refresh: load };
}
