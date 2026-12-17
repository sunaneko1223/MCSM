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
