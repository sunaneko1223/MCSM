import test from "node:test";
import assert from "node:assert/strict";
import * as L from "../../mcsm/web/logic.js";

test("route round trip with japanese name", () => {
  const h = L.routeHash({ page: "server", server: "サバイバル 1", tab: "console" });
  assert.equal(h, "#/s/" + encodeURIComponent("サバイバル 1") + "/console");
  assert.deepEqual(L.parseRoute(h), { page: "server", server: "サバイバル 1", tab: "console" });
});
test("server route without tab is dash", () => {
  assert.deepEqual(L.parseRoute("#/s/survival"), { page: "server", server: "survival", tab: "dash" });
});
test("afterLogin keeps only in-app hashes", () => {
  assert.equal(L.afterLogin("#/s/survival/console"), "#/s/survival/console");
  assert.equal(L.afterLogin("https://evil.example/"), "#/");
  assert.equal(L.afterLogin(null), "#/");
});
test("name and password checks", () => {
  assert.equal(L.checkName("ab"), "英数字と _ で 3〜16 文字にしてください");
  assert.equal(L.checkName("player_1"), "");
  assert.deepEqual(L.checkPassword("short", "short"), { pw: "8 文字以上にしてください", pw2: "" });
  assert.deepEqual(L.checkPassword("password1", "password2"), { pw: "", pw2: "同じパスワードを入れてください" });
});
test("code and tabs", () => {
  assert.equal(L.fmtCode("482913"), "482 913");
  assert.deepEqual(L.tabsAfterOpen(["a"], "a"), ["a"]);
  assert.deepEqual(L.tabsAfterOpen(["a"], "b"), ["a", "b"]);
  assert.deepEqual(L.tabsAfterClose(["a", "b"], "a"), ["b"]);
});
test("fixed pages and unknown hashes", () => {
  assert.deepEqual(L.parseRoute("#/list"), { page: "list" });
  assert.equal(L.routeHash({ page: "account" }), "#/account");
  assert.deepEqual(L.parseRoute("#/"), { page: "server" });
  assert.deepEqual(L.parseRoute("#/s/%E0%A4%A"), { page: "server" });
  assert.equal(L.afterLogin("//evil.example/#/"), "#/");
});
test("reconnect waits 1 2 4 8 then 10 seconds", () => {
  assert.deepEqual([0, 1, 2, 3, 4, 9].map(L.retryDelay), [1000, 2000, 4000, 8000, 10000, 10000]);
});
test("time left", () => {
  assert.equal(L.fmtLeft(252), "4:12");
  assert.equal(L.fmtLeft(-5), "0:00");
});
test("whereFromHost", () => {
  assert.equal(L.whereFromHost("192.168.1.20:8080"), "家の中(LAN)");
  assert.equal(L.whereFromHost("100.101.7.3:8080"), "Tailscale");
  assert.equal(L.whereFromHost("pc.tail1234.ts.net"), "Tailscale");
  assert.equal(L.whereFromHost("mcsm.example.com"), "インターネット");
});
test("whereFromHost edges", () => {
  assert.equal(L.whereFromHost("localhost:8080"), "家の中(LAN)");
  assert.equal(L.whereFromHost("127.0.0.1"), "家の中(LAN)");
  assert.equal(L.whereFromHost("10.0.0.5"), "家の中(LAN)");
  assert.equal(L.whereFromHost("172.16.0.1"), "家の中(LAN)");
  assert.equal(L.whereFromHost("172.32.0.1"), "インターネット");
  assert.equal(L.whereFromHost("100.63.0.1"), "インターネット");
  assert.equal(L.whereFromHost("100.128.0.1"), "インターネット");
  assert.equal(L.whereFromHost("PC.TS.NET:443"), "Tailscale");
  assert.equal(L.whereFromHost("[::1]:8080"), "家の中(LAN)");
});
test("can", () => {
  assert.equal(L.can({ role: "operator" }, "operate"), true);
  assert.equal(L.can({ role: "viewer" }, "operate"), false);
  assert.equal(L.can({ role: "admin", owner: false }, "owner"), false);
  assert.equal(L.can({ role: "admin", owner: true }, "owner"), true);
  assert.equal(L.can({ role: "viewer" }, "view"), true);
  assert.equal(L.can(null, "view"), false);
});
test("historyPush keeps newest and no repeats", () => {
  assert.deepEqual(L.historyPush(["a", "b"], "b"), ["a", "b"]);
  assert.deepEqual(L.historyPush(["a"], "c", 2), ["a", "c"]);
  assert.deepEqual(L.historyPush(["a", "c"], "d", 2), ["c", "d"]);
  const list = ["x"];
  L.historyPush(list, "y");
  assert.deepEqual(list, ["x"]);
});
test("fmtUptime like the Windows app", () => {
  assert.equal(L.fmtUptime(null, 1000), "—");
  assert.equal(L.fmtUptime(1000, 1000 + 3 * 3600 + 12 * 60 + 5), "3時間12分");
  assert.equal(L.fmtUptime(1000, 1000 + 5 * 60 + 3), "5分3秒");
});
test("memPair like the Windows app", () => {
  assert.equal(L.memPair(2867, 6144), "2.8 / 6 GB");
  assert.equal(L.memPair(350, 4096), "350 MB / 4 GB");
  assert.equal(L.memPair(2048, null), "2 GB");
  assert.equal(L.memPair(350, null), "350 MB");
});
test("lanIp picks the first home address", () => {
  assert.equal(L.lanIp(["https://mc.example.com", "http://192.168.1.20:8080", "http://10.0.0.2:8080"]), "192.168.1.20");
  assert.equal(L.lanIp(["https://pc.tail1.ts.net"]), "");
  assert.equal(L.lanIp(undefined), "");
});
test("viewKey changes only with the route or the server names", () => {
  const a = L.viewKey({ page: "server", server: "s1", tab: "dash" }, ["s1", "s2"]);
  assert.equal(a, L.viewKey({ page: "server", server: "s1", tab: "dash" }, ["s2", "s1"]));
  assert.notEqual(a, L.viewKey({ page: "server", server: "s1", tab: "console" }, ["s1", "s2"]));
  assert.notEqual(a, L.viewKey({ page: "server", server: "s1", tab: "dash" }, ["s1"]));
});
test("innerTabs follow the server kind", () => {
  const keys = (s) => L.innerTabs(s).map((t) => t[0]).join(",");
  assert.equal(keys({ kind: { key: "paper", addons: true, addon_label: "プラグイン" } }),
    "dash,console,players,worlds,plugins,backups,schedules,settings");
  assert.equal(keys({ kind: { key: "vanilla", addons: false } }), "dash,console,players,worlds,backups,schedules,settings");
  assert.equal(keys({ kind: { key: "velocity", proxy: true, addons: true } }), "dash,console,plugins,backups,schedules,settings");
  assert.deepEqual(L.innerTabs({ kind: { key: "bds", addons: false } })[4], ["plugins", "Addon"]);
  assert.deepEqual(L.innerTabs({ kind: { key: "fabric", addons: true, addon_label: "Mod" } })[4], ["plugins", "Mod"]);
});
test("changedOnly keeps only changed fields and their old values", () => {
  assert.deepEqual(L.changedOnly({ a: "1", b: "2" }, { a: "1", b: "3" }), { changes: { b: "3" }, base: { b: "2" } });
  assert.deepEqual(L.changedOnly({ a: "1" }, { a: "1" }), { changes: {}, base: {} });
  assert.deepEqual(L.changedOnly({ days: [0, 1] }, { days: [0, 1, 2] }), { changes: { days: [0, 1, 2] }, base: { days: [0, 1] } });
});
test("sizes, times, durations", () => {
  assert.equal(L.fmtSize(0), "—");
  assert.equal(L.fmtSize(512), "512 B");
  assert.equal(L.fmtSize(1536), "2 KB");
  assert.equal(L.fmtSize(5 * 1024 ** 2), "5.0 MB");
  assert.equal(L.fmtSize(3 * 1024 ** 3), "3.0 GB");
  assert.equal(L.fmtTime(new Date(2026, 11, 17, 9, 5).getTime() / 1000), "2026/12/17 09:05");
  assert.equal(L.fmtTime(null), "—");
  assert.deepEqual([null, 0.2, 12.3, 65].map(L.fmtDuration), ["—", "1秒未満", "12秒", "1分05秒"]);
});
test("fmtWhen says today, tomorrow, yesterday or the date", () => {
  const now = new Date(2026, 11, 17, 12, 0);
  const at = (d, h, m) => new Date(2026, 11, d, h, m).getTime() / 1000;
  assert.equal(L.fmtWhen(at(17, 5, 0), now), "今日 05:00");
  assert.equal(L.fmtWhen(at(18, 5, 0), now), "明日 05:00");
  assert.equal(L.fmtWhen(at(16, 23, 30), now), "昨日 23:30");
  assert.equal(L.fmtWhen(at(8, 5, 0), now), "12/08 05:00");
  assert.equal(L.fmtWhen(null, now), "—");
});
test("worldFileName strips extension and bad characters", () => {
  assert.equal(L.worldFileName("My World.zip"), "My World");
  assert.equal(L.worldFileName("a:b.mcworld"), "a_b");
});
test("ago", () => {
  assert.equal(L.ago(30), "たった今");
  assert.equal(L.ago(120), "2 分前");
  assert.equal(L.ago(7200), "2 時間前");
  assert.equal(L.ago(172800), "2 日前");
});
test("parentOf groups related extra keys under their parent", () => {
  const keys = new Set(["enable-rcon", "rcon.port", "broadcast-rcon-to-ops", "resource-pack", "resource-pack-prompt", "motd"]);
  assert.equal(L.parentOf("rcon.port", keys), "enable-rcon");
  assert.equal(L.parentOf("broadcast-rcon-to-ops", keys), "enable-rcon");
  assert.equal(L.parentOf("resource-pack-prompt", keys), "resource-pack");
  assert.equal(L.parentOf("motd", keys), null);
  assert.equal(L.parentOf("enable-rcon", keys), null);
});
test("memory shows GB only for whole half-GB steps", () => {
  assert.deepEqual(L.memSplit(2048), [2, "GB"]);
  assert.deepEqual(L.memSplit(1536), [1.5, "GB"]);
  assert.deepEqual(L.memSplit(1000), [1000, "MB"]);
  assert.deepEqual(L.memSplit(512), [512, "MB"]);
  assert.equal(L.memMb(1.5, "GB"), 1536);
  assert.equal(L.memMb(700, "MB"), 700);
});
test("jvmPresets fit the server type, version and memory", () => {
  const v = L.jvmPresets({ type: "vanilla", version: "1.20.1" }, 2048);
  assert.deepEqual(v.map((p) => [p[0], p[3]]), [["なし", true], ["Aikar's flags", false], ["G1GC(軽め)", false]]);
  const big = L.jvmPresets({ type: "paper", version: "1.21.4" }, 12288);
  assert.equal(big[1][0], "Aikar's flags(12GB以上向け)");
  assert.ok(big[1][1].includes("G1HeapRegionSize=16M") && big[1][3]);
  assert.equal(big.at(-1)[1], "-XX:+UseZGC -XX:+ZGenerational");
  assert.equal(L.jvmPresets({ type: "paper", java_major: 23 }, 2048).at(-1)[1], "-XX:+UseZGC");
});

test("nextStep needs type and name", () => {
  assert.equal(L.nextStep(0, {}).error, "サーバーの種類を選んでください");
  assert.equal(L.nextStep(0, { type: "paper" }).error, "サーバーの種類を選んでください");
  assert.deepEqual(L.nextStep(0, { type: "paper", version: "1.21.4" }), { step: 1, error: "" });
  assert.equal(L.nextStep(1, { type: "paper", version: "1.21.4", name: "" }).error, "名前を入れてください");
  assert.equal(L.nextStep(1, { type: "paper", version: "1.21.4", name: "  " }).error, "名前を入れてください");
  assert.deepEqual(L.nextStep(1, { type: "paper", version: "1.21.4", name: "survival" }), { step: 2, error: "" });
});

test("suggestMemory follows players and type", () => {
  assert.equal(L.suggestMemory(5, "paper"), 2048);
  assert.equal(L.suggestMemory(10, "paper"), 3072);
  assert.equal(L.suggestMemory(20, "paper"), 4096);
  assert.equal(L.suggestMemory(21, "paper"), 6144);
  assert.equal(L.suggestMemory(5, "fabric"), 3072);
  assert.equal(L.suggestMemory(50, "velocity"), 512);
});

test("viewKey ignores server names on the create page (a new server must not reset the wizard)", () => {
  const c = { page: "create" };
  assert.equal(L.viewKey(c, ["s1"]), L.viewKey(c, ["s1", "web1"]));
});
test("device icon: app or browser", () => {
  assert.equal(L.deviceIcon("MCSMアプリ (Pixel 8)"), "📱");
  assert.equal(L.deviceIcon("Chrome (Windows)"), "🌐");
  assert.equal(L.deviceIcon(""), "🌐");
});
test("servers text like account_tab", () => {
  assert.equal(L.serversText("*"), "すべて");
  assert.equal(L.serversText(["a", "b"]), "a・b");
  assert.equal(L.serversText([]), "なし");
});
test("internet ips for IP ban: no LAN, loopback, tailnet, dupes", () => {
  const devs = ["8.8.4.4", "192.168.1.5", "10.0.0.2", "172.16.3.1", "127.0.0.1", "100.70.1.2", "169.254.1.1", "8.8.4.4", "1.1.1.1", "::1", "fe80::1", "fd00::1", "2400:4050::1", "bad"]
    .map((ip) => ({ ip }));
  assert.deepEqual(L.internetIps(devs), ["1.1.1.1", "2400:4050::1", "8.8.4.4"]);
  assert.deepEqual(L.internetIps(undefined), []);
});
test("web invite roles never include admin", () => {
  assert.deepEqual(L.WEB_ROLES.map((r) => r[0]), ["operator", "viewer"]);
  assert.equal(L.webRole("admin"), "viewer");
  assert.equal(L.webRole("operator"), "operator");
});

test("server list summary and meta line", () => {
  const a = { state: "RUNNING" }, b = { state: "STOPPED" };
  assert.equal(L.listSummary([a, b, b]), "3台 ・ 稼働中 1台");
  assert.equal(L.listSummary([]), "0台 ・ 稼働中 0台");
  assert.equal(L.listMeta({ kind: { key: "paper" }, info: { version: "1.21.4" }, port: 25565 }), "paper 1.21.4 ・ ポート 25565");
  assert.equal(L.listMeta({}), "ポート —");
});
test("server list state label shows missing folder", () => {
  assert.equal(L.listState({ state: "STOPPED", state_label: "停止中", missing: true }), "フォルダなし");
  assert.equal(L.listState({ state: "RUNNING", state_label: "稼働中", online: ["a", "b"] }), "稼働中 ・ 2人");
  assert.equal(L.listState({ state: "STOPPED", state_label: "停止中", online: [] }), "停止中");
});

test("list meta uses a kind label when given", () => {
  const s = { kind: { key: "paper" }, info: { version: "1.21" }, port: 1 };
  assert.equal(L.listMeta(s, (k) => k.toUpperCase()), "PAPER 1.21 ・ ポート 1");
});
test("list buttons follow role and state", () => {
  const op = { role: "operator" }, ad = { role: "admin" }, vw = { role: "viewer" };
  const stopped = { state: "STOPPED", allowed_actions: ["start"] }, running = { state: "RUNNING", allowed_actions: ["stop", "restart"] };
  assert.deepEqual(L.listButtons(stopped, op), { run: "start", del: false });
  assert.deepEqual(L.listButtons(stopped, ad), { run: "start", del: true });
  assert.deepEqual(L.listButtons(running, ad), { run: "stop", del: false });
  assert.deepEqual(L.listButtons(stopped, vw), { run: null, del: false });
  assert.deepEqual(L.listButtons({ state: "CRASHED", allowed_actions: ["start"], missing: true }, ad), { run: "start", del: false });
});

test("whereText matches the PC's where_text", () => {
  assert.equal(L.whereText("192.168.1.5"), "192.168.1.5(家の中)");
  assert.equal(L.whereText("8.8.4.4"), "8.8.4.4(家の外)");
  assert.equal(L.whereText("100.101.7.3"), "100.101.7.3(Tailscale)");
  assert.equal(L.whereText("127.0.0.1"), "127.0.0.1(この PC)");
  assert.equal(L.whereText("::1"), "::1(この PC)");
  assert.equal(L.whereText("fe80::1"), "fe80::1(家の中)");
  assert.equal(L.whereText("0.0.0.0"), "0.0.0.0");
  assert.equal(L.whereText(""), "");
});
