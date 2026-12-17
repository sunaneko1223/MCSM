/* API & Remote(オーナーだけ)。Windows 版の「アカウント」タブと同じ中身: 許可待ち・アカウント・招待・BAN。
   公開の設定・Discord・AI 連携・Android 版は PC だけ。管理者にする・管理者を変えるのも PC だけ(PC 側でも断る)。 */
import { api, el, modal, state, toast } from "./core.js";
import { WEB_ROLES, ago, checkPassword, deviceIcon, fmtCode, internetIps, serversText, webRole, whereText } from "./logic.js";
import { copyText } from "./tab_live.js";

const enc = encodeURIComponent;
const now = () => Date.now() / 1000;
const HOURS = [[1, "1時間"], [24, "24時間"], [168, "7日"]];
const ADMIN_NOTE = "管理者にするのは PC の MCSM から";
const yes = (title, text, ok, cls = "dan") => modal(title, el("p", {}, text), [{ text: ok, cls, value: () => true }]);

// 役割(ラジオ)とサーバー(すべて / 選んだもの)。Windows 版の RoleServersBox から管理者を除いたもの
let pickerSeq = 0;
function rolePicker(role, chosen) {
  const id = "rp" + ++pickerSeq;
  const roles = WEB_ROLES.map(([k, label, desc]) => el("label", { class: "chk" },
    el("input", { type: "radio", name: id + "r", value: k, checked: k === webRole(role) }), ` ${label} — ${desc}`));
  const all = el("input", { type: "radio", name: id + "s", checked: chosen === "*" });
  const pick = el("input", { type: "radio", name: id + "s", checked: chosen !== "*" });
  const boxes = Object.keys(state.servers).map((s) => el("input", { type: "checkbox", value: s, checked: Array.isArray(chosen) && chosen.includes(s) }));
  const sync = () => boxes.forEach((b) => { b.disabled = !pick.checked; });
  all.addEventListener("change", sync);
  pick.addEventListener("change", sync);
  sync();
  const node = el("div", {},
    el("div", { class: "muted small" }, "役割"), ...roles, el("div", { class: "muted small" }, ADMIN_NOTE + "。"),
    el("div", { class: "muted small", style: "margin-top:10px" }, "サーバー"),
    el("label", { class: "chk" }, all, " すべてのサーバー(あとで作ったものも)"), el("label", { class: "chk" }, pick, " 選んだサーバーだけ"),
    el("div", { class: "picks" }, boxes.length ? boxes.map((b) => el("label", { class: "chk" }, b, " " + b.value)) : el("span", { class: "muted small" }, "サーバーがありません")));
  const value = () => ({ role: node.querySelector(`input[name=${id}r]:checked`).value, servers: all.checked ? "*" : boxes.filter((b) => b.checked).map((b) => b.value) });
  return { node, value };
}

// ---------- 招待 ----------
async function invite(reload) {
  const rp = rolePicker("operator", []);
  const hours = el("select", { "aria-label": "期限" }, HOURS.map(([h, t]) => el("option", { value: h }, t)));
  hours.value = "24";
  const body = await modal("招待を作る", el("div", {}, rp.node, el("label", { class: "f" }, "期限", hours)),
    [{ text: "作る", value: () => ({ ...rp.value(), hours: +hours.value }) }]);
  if (!body) return;
  let d;
  try { d = await api("POST", "/web/invites", body); } catch (e) { toast(e.message); return; }
  reload();
  const url = (d.urls || [""])[0];
  const period = HOURS.find((x) => x[0] === body.hours)[1];
  const where = d.internet ? "・家の外からも開けます(インターネット用のアドレス)"
    : "・同じ Wi-Fi の中からだけ開けます(スマホのモバイルデータ・ゲスト用 Wi-Fi ではつながりません)";
  modal("招待リンク", el("div", {},
    el("input", { value: url, readonly: true, "aria-label": "招待リンク", onfocus: (e) => e.target.select() }),
    el("p", { class: "muted small" }, "相手に送ってください(ブラウザでもアプリでも開けます)。名前とパスワードを決めたあと、許可すると使えるようになります。"),
    el("div", { class: "muted small" }, `・${period}・1人だけ使えます`), el("div", { class: "muted small" }, where),
    el("div", { class: "muted small" }, "・QR は PC の MCSM の招待で出せます"),
    el("button", { class: "pri", style: "margin-top:10px", onclick: () => copyText(url, "コピーしました") }, "リンクをコピー")), [], "閉じる");
}

// ---------- 許可待ち ----------
function pendingRow(p, reload) {
  const isAcc = p.kind === "account";
  const mine = p.account === state.me.id; // オーナーの端末は PC からだけ
  const admin = p.role === "admin"; // 管理者の許可も PC からだけ(拒否はできる)
  const rp = isAcc && !admin ? rolePicker(p.role, p.servers) : null;
  const decide = async (approve) => {
    const body = approve && rp ? { approve, ...rp.value() } : { approve };
    try { await api("POST", "/web/pending/" + enc(p.id), body); toast(approve ? "許可しました" : "拒否しました"); } catch (e) { toast(e.message); }
    reload();
  };
  return el("div", { class: "card inset" },
    el("b", {}, isAcc ? "新しいアカウント" : "新しい端末からのログイン"),
    el("div", { class: "kv", style: "margin:8px 0" }, el("span", { class: "muted" }, isAcc ? "名前" : "アカウント"), el("span", {}, p.name),
      el("span", { class: "muted" }, "端末"), el("span", {}, p.label), el("span", { class: "muted" }, "場所"), el("span", {}, whereText(p.ip)),
      el("span", { class: "muted" }, "確認コード"), el("b", { class: "mono", style: "font-size:20px;letter-spacing:3px" }, fmtCode(p.code))),
    el("div", { class: "muted small" }, "相手の画面にも同じ確認コードが出ています。同じなら許可してください。心当たりがなければ拒否してください。"),
    mine ? el("div", { class: "note top left" }, "オーナーの端末は PC の MCSM から許可してください。")
      : el("div", {}, rp ? rp.node : null, admin ? el("div", { class: "note top left" }, (isAcc ? "管理者の招待" : "管理者の端末") + "は PC の MCSM から許可してください。") : null,
        el("div", { class: "modal-btns" }, el("button", { class: "needs-online", onclick: () => decide(false) }, "拒否"),
          admin ? null : el("button", { class: "pri needs-online", onclick: () => decide(true) }, "許可"))));
}

// ---------- アカウント ----------
async function edit(a, reload) {
  const rp = rolePicker(a.role, a.servers);
  const v = await modal(`${a.name} を編集`, rp.node, [{ text: "保存", value: rp.value }]);
  if (!v) return;
  try { await api("PUT", "/web/accounts/" + enc(a.id), v); toast("保存しました"); } catch (e) { toast(e.message); }
  reload();
}

async function resetPassword(a) {
  let vals = ["", ""], msg = "";
  for (;;) {
    const pw = el("input", { type: "password", autocomplete: "new-password", "aria-label": "パスワード", value: vals[0] });
    const pw2 = el("input", { type: "password", autocomplete: "new-password", "aria-label": "もう一度", value: vals[1] });
    const got = await modal(`${a.name} のパスワードを作り直す`, el("div", {},
      el("label", { class: "f" }, "パスワード(8 文字以上)", pw), el("label", { class: "f" }, "もう一度", pw2), el("div", { class: "err", role: "alert" }, msg),
      el("div", { class: "muted small" }, "作り直すと、この人のすべての端末がログアウトします。新しいパスワードは本人に伝えてください。")),
    [{ text: "保存", value: () => [pw.value, pw2.value] }]);
    if (!got) return;
    vals = got;
    const c = checkPassword(got[0], got[1]);
    msg = c.pw || c.pw2;
    if (msg) continue;
    try { await api("PUT", `/web/accounts/${enc(a.id)}/password`, { password: got[0] }); toast("パスワードを変えました。すべての端末でログインし直してもらってください"); return; }
    catch (e) { msg = e.message; }
  }
}

async function ban(a, reload) {
  const ips = internetIps(a.device_list);
  const ck = ips.length ? el("input", { type: "checkbox" }) : null;
  const ok = await modal(`${a.name} を BAN します`, el("div", {},
    el("ul", { class: "pop-list muted small" }, el("li", {}, "アカウントを消し、すべての端末からログアウトさせます"),
      el("li", {}, "解除するまで、この人の端末では招待リンクもアカウント作りも使えません"),
      el("li", {}, "Discord でつないでいれば、Discord での操作もできなくなります"), el("li", {}, "ほかの人の PC につないでいる分には関係しません")),
    ck ? el("label", { class: "chk", title: "MCSM の Web版とアプリだけ止めます。マインクラフトには入れます。" }, ck, ` IP も BAN する(${ips.join("・")})`) : null),
  [{ text: "BAN する", cls: "dan", value: () => true }]);
  if (!ok) return;
  try { await api("POST", `/web/accounts/${enc(a.id)}/ban`, { ip: !!(ck && ck.checked) }); toast(`${a.name} を BAN しました`); } catch (e) { toast(e.message); }
  reload();
}

async function remove(a, reload) {
  if (!(await yes("アカウントを削除", `${a.name} を削除します。この人のすべての端末からも入れなくなります(また招待すれば作り直せます)。`, "削除"))) return;
  try { await api("DELETE", "/web/accounts/" + enc(a.id)); toast("削除しました"); } catch (e) { toast(e.message); }
  reload();
}

async function removeDevice(dv, reload) {
  if (!(await yes("ログアウト", `${dv.label} を外します。この端末はもう一度ログインと許可が必要になります。`, "ログアウト"))) return;
  try { await api("DELETE", "/web/devices/" + enc(dv.id)); toast("ログアウトしました"); } catch (e) { toast(e.message); }
  reload();
}

function accountCard(a, reload) {
  const owner = a.owner, admin = a.role === "admin";
  const devs = (a.device_list || []).map((dv) => el("div", { class: "srow" },
    el("span", { class: "muted small grow" }, `${deviceIcon(dv.label)} ${dv.label} ・ ${dv.session === false ? "ログアウト中 ・ " : ""}${ago(now() - dv.last_seen)} ・ ${whereText(dv.ip)}`),
    owner ? null : el("button", { class: "sm needs-online", title: "この端末を外します。次に使うときは、ログインと PC の許可がもう一度要ります。", "aria-label": `${dv.label} をログアウト`, onclick: () => removeDevice(dv, reload) }, "ログアウト")));
  const btns = owner ? [el("span", { class: "muted small" }, "自分の端末とパスワードは「アカウント」から")]
    : admin ? [el("span", { class: "muted small" }, "管理者のアカウントは PC の MCSM からだけ変えられます")]
      : [el("button", { class: "sm needs-online", onclick: () => edit(a, reload) }, "編集"), el("button", { class: "sm needs-online", onclick: () => resetPassword(a) }, "パスワードを作り直す"),
        el("button", { class: "sm dan needs-online", onclick: () => ban(a, reload) }, "BAN"), el("button", { class: "sm dan needs-online", onclick: () => remove(a, reload) }, "削除")];
  return el("div", { class: "card inset" },
    el("div", { class: "head", style: "margin-bottom:4px" }, el("span", { class: "badge r-" + a.role, "aria-hidden": "true" }, owner ? "👑" : a.name.slice(0, 1).toUpperCase()),
      el("b", {}, a.name), el("span", { class: "pill" }, owner ? "オーナー" : a.role_label)),
    el("div", { class: "muted small" }, "サーバー: " + serversText(a.servers)), ...devs,
    el("div", { class: "cbar wrap", style: "margin:8px 0 0" }, btns));
}

function banRow(b, reload) {
  const extra = [`端末 ${b.device_count || 0}台`, ...(b.ips && b.ips.length ? ["IP: " + b.ips.join("・")] : []), ...(b.discord && b.discord.length ? [`Discord ${b.discord.length}人`] : [])];
  const un = async () => {
    if (!(await yes("BAN を解除", `${b.name} の BAN を解除します。アカウントは戻りません。`, "解除", "pri"))) return;
    try { await api("DELETE", "/web/bans/" + enc(b.id)); toast("解除しました"); } catch (e) { toast(e.message); }
    reload();
  };
  return el("div", { class: "srow" }, el("span", { class: "grow" }, `${b.name}  (${new Date((b.at || 0) * 1000).toLocaleDateString("ja-JP")}) ・ ${extra.join(" ・ ")}`),
    el("button", { class: "sm needs-online", onclick: un }, "解除"));
}

export function renderRemote(main) {
  const pend = el("div"), accs = el("div"), bans = el("div");
  const pendRows = new Map(); // 許可待ちの id → 行。作り直すと選びかけの役割・サーバーが消えるので、使い回す
  let seq = 0;
  const load = async () => {
    const my = ++seq;
    let d;
    try { d = await api("GET", "/web/overview"); } catch (e) { if (my === seq) accs.replaceChildren(el("div", { class: "err" }, e.message)); return; }
    if (my !== seq || !main.isConnected) return;
    const ids = new Set(d.pending.map((p) => p.id));
    for (const id of [...pendRows.keys()]) if (!ids.has(id)) pendRows.delete(id);
    for (const p of d.pending) if (!pendRows.has(p.id)) pendRows.set(p.id, pendingRow(p, load));
    pend.replaceChildren(...(d.pending.length ? [el("h3", {}, `許可待ち(${d.pending.length})`), ...d.pending.map((p) => pendRows.get(p.id))] : []));
    const list = [...d.accounts].sort((x, y) => Number(y.owner) - Number(x.owner));
    accs.replaceChildren(...(list.length ? list.map((a) => accountCard(a, load)) : [el("div", { class: "muted" }, "まだアカウントがありません。")]));
    bans.replaceChildren(...(d.bans.length ? d.bans.map((b) => banRow(b, load)) : [el("div", { class: "muted small" }, "ありません。")]));
  };
  main.append(el("div", { class: "head" }, el("h2", {}, "API & Remote")),
    el("div", { class: "col-narrow" },
      pend,
      el("div", { class: "card" },
        el("div", { class: "head" }, el("h3", { style: "margin:0" }, "アカウント"), el("button", { class: "pri needs-online", style: "margin-left:auto", onclick: () => invite(load) }, "+ 招待を作る")),
        el("div", { class: "muted small", style: "margin-bottom:10px" }, "Web版と Android アプリは同じアカウントで使えます。新しい端末でログインすると、ここと PC に許可の画面が出ます。" + ADMIN_NOTE + "。"),
        accs),
      el("div", { class: "card" }, el("h3", {}, "BAN リスト"),
        el("div", { class: "muted small", style: "margin-bottom:6px" }, "BAN した人はこの PC につなげません(ほかの人の PC には関係しません)。解除しても、アカウントは戻りません。"),
        bans)));
  load();
  return { refresh: load, onEvent: (d) => { if (d.type === "web_pending") load(); } };
}
