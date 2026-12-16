# API & Remote とログインの作り直し 実装計画

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** API & Remote の画面を開け閉めできるパネルで作り直し、アカウントタブ(オーナー・BAN)と Discord のメンバー機能を足す。

**Architecture:** 仕組みは PC 側(`mcsm/core/webauth.py`・`mcsm/api/web_api.py`・`mcsm/api/local_api.py`・`mcsm/api/discord_bridge.py`)に足し、画面(`mcsm/ui/`)はその API を呼ぶだけにする。Android アプリは User-Agent と端末の印を送るだけ変える。保存データはキーを足すだけで、古い形のまま読める。

**Tech Stack:** Python 3.11+ / FastAPI / PySide6 / pytest / discord.py、Kotlin / OkHttp(Android)

**Spec:** `docs/superpowers/specs/2026-12-16-api-remote-redesign-design.md`

## Global Constraints

- 窓口 `/web/api/auth`・`/web/api/v1`・`/web/api/events` の形は変えない。
- `accounts.json`・Discord の設定・Web 版の設定は、キーを足すだけ。古いファイルはそのまま読める。
- LAN とインターネットの入口は別のまま。ポートを1つにしない。
- BAN・解除・IP BAN・オーナーの操作は PC(ローカル API)だけ。`web_api.py` の `RULES` に足さない(足さなければ DENY)。
- オーナーは1人。削除・BAN・役割の変更は `webauth` で断る(画面で隠すだけにしない)。
- IP BAN はインターネットの IP だけ(`is_lan(ip)` が偽)。LAN・Tailscale の IP は保存も判定もしない。
- 画面の文は、今の画面と同じ口調(です・ます、短く、AI っぽくしない)。
- コミット: `git -c user.name=Claude -c user.email=noreply@anthropic.com commit`、本文の最後に `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`。メッセージは短い日本語。
- テスト: `.venv/Scripts/python -m pytest -q`、`.venv/Scripts/python -m ruff check .`。Android は ASCII のパスのコピーで `./gradlew --no-daemon -q testDebugUnitTest assembleDebug assembleRelease`。

## Review Focus

1. 古い `accounts.json`(`owner`・`bans`・`pc_id` がない)で起動しても、今のアカウントと端末がそのまま使える → Task 2 の `test_old_file_loads_without_new_keys`。
2. Web 版の管理者が、オーナーのアカウントを `/web/api/v1/web/accounts/<id>` で消す・変える → 断られる → Task 2 の `test_owner_cannot_be_deleted_or_changed`。
3. LAN・Tailscale の IP が IP BAN に入る/効いてしまう → 入らず、効かない → Task 3 の `test_ip_ban_ignores_lan_and_tailnet`。
4. BAN された Android アプリが、別の PC(別グループ)につなぐ → 止まらない → Task 3 の `test_hw_ban_is_per_pc`。
5. 許可のあと権限の画面を閉じる → 「見るだけ」・サーバー 0 台 → Task 2 の `test_approve_without_role_is_viewer_no_servers`。

---

## Part A: PC 側の仕組み

### Task 1: 端末の名前で MCSM アプリを見分ける

**Files:**
- Modify: `mcsm/core/webauth.py`(`device_label`)
- Test: `tests/test_webauth.py`

**Interfaces:**
- Produces: `device_label(ua: str) -> str`。アプリなら `"MCSMアプリ"` か `"MCSMアプリ(Pixel 8)"`。ブラウザは今のまま(`"Android・Chrome"` など)。

- [ ] **Step 1: 失敗するテストを書く**

```python
def test_device_label_app_and_browser() -> None:
    assert webauth.device_label("MCSM-Android") == "MCSMアプリ"
    assert webauth.device_label("MCSM-Android/0.3.3 (Pixel 8)") == "MCSMアプリ(Pixel 8)"
    assert webauth.device_label("Mozilla/5.0 (Linux; Android 14) Chrome/120") == "Android・Chrome"
```

- [ ] **Step 2: `pytest tests/test_webauth.py::test_device_label_app_and_browser -q` → FAIL**
- [ ] **Step 3: `device_label` の先頭で `ua.startswith("MCSM-Android")` を見て、括弧の中(機種名、40字まで)があれば付ける**
- [ ] **Step 4: 同じテスト → PASS、`pytest -q` 全部 PASS**
- [ ] **Step 5: コミット「端末の一覧で MCSM アプリを見分ける」**

### Task 2: オーナーのアカウントと、許可のあとの権限

**Files:**
- Modify: `mcsm/core/webauth.py`、`mcsm/api/local_api.py`(1270-1300 付近の `/api/v1/web/*`)
- Test: `tests/test_webauth.py`

**Interfaces:**
- Produces(`WebAuth`):
  - `create_owner(name: str, password: str) -> dict` … 招待・許可なしで作る。`role="admin"`、`servers="*"`、`approved=True`、`owner=True`。オーナーがもういれば `AuthError("owner_exists", "オーナーのアカウントはもうあります")`。名前・パスワードの決まりは `signup` と同じ。
  - `make_owner(account_id: str) -> None` … 今ある管理者をオーナーにする。オーナーがいれば `owner_exists`、管理者でなければ `AuthError("not_admin", "オーナーにできるのは管理者のアカウントだけです")`。
  - `set_password(account_id: str, password: str) -> None` … `MIN_PASSWORD`・`MAX_PASSWORD` を守る。
  - `owner_id() -> str | None`
  - `update_account`・`delete_account` は、相手がオーナーなら `AuthError("owner", "オーナーのアカウントは変えられません")`。
  - `public_account(a)` に `"owner": bool(a.get("owner"))` を足す。`public_pending(p)` に `"account"`(アカウント id)を足す。`overview()` の各アカウントに、その人の端末の一覧 `"device_list": [{id, label, ip, last_seen, session}]` を足す(今の `"devices"` 件数と上の `devices` は残す)。
- Produces(ローカル API、`dependencies=[r]`):
  - `POST /api/v1/web/owner` body `{name, password}` → `create_owner`
  - `POST /api/v1/web/owner/{aid}` → `make_owner`
  - `PUT /api/v1/web/accounts/{aid}/password` body `{password}` → `set_password`
  - `AuthError` は今のルートと同じ形のエラーで返す。

- [ ] **Step 1: 失敗するテストを書く**

```python
def test_create_owner_and_protect(tmp_path) -> None:
    a = WebAuth(tmp_path)
    o = a.create_owner("owner1", "correct-horse")
    assert o["owner"] and o["role"] == "admin" and o["servers"] == "*"
    with pytest.raises(AuthError) as e:
        a.create_owner("owner2", "correct-horse")
    assert e.value.code == "owner_exists"

def test_owner_cannot_be_deleted_or_changed(tmp_path) -> None:
    a = WebAuth(tmp_path)
    oid = a.create_owner("owner1", "correct-horse")["id"]
    for call in (lambda: a.delete_account(oid), lambda: a.update_account(oid, "viewer", [])):
        with pytest.raises(AuthError) as e:
            call()
        assert e.value.code == "owner"

def test_make_owner_only_admin(auth) -> None:   # fixture の "admin" は管理者
    a, _ = auth
    aid = a.overview()["accounts"][0]["id"]
    a.make_owner(aid)
    assert a.owner_id() == aid

def test_approve_without_role_is_viewer_no_servers(tmp_path) -> None:
    a = WebAuth(tmp_path)
    _, p = a.signup(a.create_invite(), "friend", "correct-horse", "ua", "192.168.1.3")
    assert p["account"]
    a.decide(p["id"], True)
    acc = a.overview()["accounts"][0]
    assert acc["role"] == "viewer" and acc["servers"] == []

def test_old_file_loads_without_new_keys(tmp_path) -> None:
    (tmp_path / "accounts.json").write_text('{"config": {}, "accounts": [], "devices": [], "invites": [], "pending": []}', encoding="utf-8")
    a = WebAuth(tmp_path)
    assert a.owner_id() is None and a.overview()["accounts"] == []
```

- [ ] **Step 2: `pytest tests/test_webauth.py -q` → 新しい5つが FAIL**
- [ ] **Step 3: `webauth.py` に上のメソッドを足す。`_load` は `bans` を `setdefault`(Task 3 で使う)。**
- [ ] **Step 4: `local_api.py` に3つのルートを足す(本体は1行ずつ `webauth` を呼ぶ)。`web_api.py` の `RULES` には足さない。**
- [ ] **Step 5: `pytest -q`・`ruff check .` → PASS**
- [ ] **Step 6: コミット「オーナーのアカウントを作れるようにする」**

### Task 3: BAN(端末・IP・Discord)と PC ごとの印

**Files:**
- Modify: `mcsm/core/webauth.py`
- Test: `tests/test_webauth.py`

**Interfaces:**
- Consumes: Task 2 の `owner_id()`、`data["bans"]`。
- Produces(`WebAuth`):
  - `pc_id() -> str` … `config["pc_id"]` になければ `secrets.token_hex(16)` を作って保存。アプリが端末の印を混ぜるのに使う。
  - `_new_device(account_id, ua, ip, hw: str = "")` … 端末に `"hw"`(アプリの端末の印、64字まで)を持たせる。
  - `signup(invite, name, password, ua, ip, device_token: str | None = None, hw: str = "")`、`invite_ok(token, device_token: str | None = None, hw: str = "") -> bool`、`login(name, password, device_token, ua, ip, hw: str = "")` … `signup`・`invite_ok` は、BAN された端末なら `AuthError("banned", "この端末は BAN されています")`。`login` は BAN を見ない(アカウントごと消えているので、ほかの人のアカウントは共用の端末でも使える)。
  - `ban_account(account_id: str, ip_ban: bool, discord_ids: list[str]) -> dict` … オーナーなら `AuthError("owner", ...)`。アカウントを消し(`delete_account` と同じ)、BAN の記録 `{"id", "name", "devices": [端末のトークンのハッシュ], "hw": [...], "ips": [...], "discord": [...], "at"}` を `data["bans"]` に足して返す。`ips` は `ip_ban=True` のときだけ、その人の端末の IP のうち `is_internet(ip)` が真のものだけ。
  - `unban(ban_id: str) -> None`、`bans() -> list[dict]`(画面用。ハッシュは出さず、`id`・`name`・端末の件数・`ips`・`discord`・`at`)
  - `is_banned_device(device_token: str | None, hw: str) -> bool`、`is_banned_ip(ip: str) -> bool`、`is_banned_discord(discord_id: str) -> bool`
  - `overview()` に `"bans": self.bans()` を足す。
  - モジュール関数 `is_internet(ip: str) -> bool` … 今の `web_api.is_lan` の逆。`web_api.is_lan` は `not is_internet(ip)` を返す形にして、判定を1か所にする。

- [ ] **Step 1: 失敗するテストを書く**

```python
def _friend(a, ip="203.0.113.7", hw=""):
    tok, p = a.signup(a.create_invite(), "friend", "correct-horse", "MCSM-Android", ip, None, hw)
    a.decide(p["id"], True, "operator", [])
    return tok, p["account"]

def test_ban_blocks_device_and_signup(tmp_path) -> None:
    a = WebAuth(tmp_path)
    tok, aid = _friend(a, hw="hw1")
    a.ban_account(aid, ip_ban=False, discord_ids=["42"])
    inv = a.create_invite()
    for call in (lambda: a.invite_ok(inv, tok, ""), lambda: a.invite_ok(inv, None, "hw1"),
                 lambda: a.signup(inv, "again", "correct-horse", "ua", "198.51.100.1", tok, "")):
        with pytest.raises(AuthError) as e:
            call()
        assert e.value.code == "banned"
    assert a.is_banned_discord("42")
    assert a.invite_ok(inv, None, "")  # 印のない端末は止まらない(ブラウザのデータを消された場合)

def test_ip_ban_ignores_lan_and_tailnet(tmp_path) -> None:
    a = WebAuth(tmp_path)
    _, aid = _friend(a, ip="192.168.1.50")
    b = a.ban_account(aid, ip_ban=True, discord_ids=[])
    assert b["ips"] == [] and not a.is_banned_ip("192.168.1.50") and not a.is_banned_ip("100.64.0.5")

def test_ip_ban_internet(tmp_path) -> None:
    a = WebAuth(tmp_path)
    _, aid = _friend(a, ip="203.0.113.7")
    b = a.ban_account(aid, ip_ban=True, discord_ids=[])
    assert a.is_banned_ip("203.0.113.7")
    a.unban(b["id"])
    assert not a.is_banned_ip("203.0.113.7") and a.bans() == []

def test_hw_ban_is_per_pc(tmp_path) -> None:
    pc_a, pc_b = WebAuth(tmp_path / "a"), WebAuth(tmp_path / "b")
    assert pc_a.pc_id() != pc_b.pc_id()
    _, aid = _friend(pc_a, hw="hashA")
    pc_a.ban_account(aid, ip_ban=False, discord_ids=[])
    assert pc_b.invite_ok(pc_b.create_invite(), None, "hashA")  # 別の PC は BAN を知らない

def test_owner_cannot_be_banned(tmp_path) -> None:
    a = WebAuth(tmp_path)
    oid = a.create_owner("owner1", "correct-horse")["id"]
    with pytest.raises(AuthError):
        a.ban_account(oid, ip_ban=True, discord_ids=[])
```

- [ ] **Step 2: `pytest tests/test_webauth.py -q` → 新しいテストが FAIL**
- [ ] **Step 3: 上のメソッドを実装する。今の `signup`・`invite_ok`・`login` の呼び出し元は、足した引数を省略しても今までどおり動くこと。**
- [ ] **Step 4: `pytest -q` → PASS**
- [ ] **Step 5: コミット「BAN の仕組みを足す」**

### Task 4: Web の入口と PC の画面への道

**Files:**
- Modify: `mcsm/api/web_api.py`(ログイン 228-310、`create_web_app`)、`mcsm/api/local_api.py`
- Test: `tests/test_web_api.py`

**Interfaces:**
- Consumes: Task 3 の `WebAuth` のメソッド、Task 5 の `bridge.forget_users`(Task 5 の前に作るなら、このルートは Task 5 で仕上げる)。
- Produces:
  - 端末の印のヘッダー名 `HW_HEADER = "x-mcsm-device"`(`web_api.py` の定数)。`invite_check`・`signup`・`login` で、クッキー `COOKIE` と `request.headers.get(HW_HEADER, "")[:64]` を `webauth` に渡す。`banned` は 403 で返す。
  - `invite_check` の返事に `"pc_id": auth.pc_id()` を足す(アプリが印を作るのに使う)。
  - `create_web_app` に、HTTP のミドルウェアと WebSocket の最初で `auth.is_banned_ip(client_ip(...))` を見て、真なら `err("banned", "この接続は BAN されています", 403)`(WebSocket は close 4403)。全部の入口(LAN・インターネット・Funnel)で効く。
  - ローカル API: `POST /api/v1/web/accounts/{aid}/ban` body `{ip: bool}` → Discord の設定の `links` からこのアカウントの `discord_id` を集め、`webauth.ban_account(aid, ip, ids)`、続けて `bridge.forget_users(ids)`。`DELETE /api/v1/web/bans/{bid}` → `unban`。

- [ ] **Step 1: 失敗するテストを書く**(`tests/test_web_api.py` の今の作り方に合わせて `TestClient` で。相手の IP は `TestClient(app, client=("203.0.113.7", 1234))`)

```python
def test_banned_ip_is_refused_everywhere(...) -> None:
    # auth に 203.0.113.7 の BAN を入れておく
    assert client.get("/web/api/auth/status").status_code == 403

def test_invite_check_returns_pc_id_and_refuses_banned_device(...) -> None:
    r = client.get(f"/web/api/auth/invite/{tok}")
    assert r.json()["pc_id"] == auth.pc_id()
    r = client.get(f"/web/api/auth/invite/{tok}", headers={"x-mcsm-device": "hw1"})  # hw1 は BAN 済み
    assert r.status_code == 403 and r.json()["code"] == "banned"
```

- [ ] **Step 2: FAIL を確かめる**
- [ ] **Step 3: 実装する。`RULES` に BAN・オーナーの道は足さない。**
- [ ] **Step 4: `pytest -q`・`ruff check .` → PASS**
- [ ] **Step 5: コミット「Web の入口で BAN を止める」**

## Part B: Discord

### Task 5: Discord のメンバーと BAN

**Files:**
- Modify: `mcsm/api/discord_bridge.py`(`default_cfg` 49 行、`set_config` 190-245、`rename_server`、`perms` 439)、`mcsm/api/discord_bot.py`、`mcsm/api/local_api.py`(`DiscordBody` 249、`/api/v1/discord*` 1114-1155)
- Test: `tests/test_discord_bridge.py`

**Interfaces:**
- Produces:
  - 設定に `"members": []` を足す(古い設定は `setdefault`)。1件は `{"id": str, "name": str, "view": bool, "power": bool, "cmd": bool, "servers": "*" | list[str]}`(ロールと同じ形)。
  - `set_config(..., members: list | None = None)`、`DiscordBody.members: list | None = None`、`info()` が `members` を返す。
  - `perms(user, server)` は、メンバーの id が `user["id"]` と同じならロールと同じように足す。`getattr(self.webauth, "is_banned_discord", None)` があって真なら、何があっても空の集合。
  - `forget_users(discord_ids: list[str]) -> None` … メンバーとアカウントのつながり(`links`)から消す。
  - `rename_server` はメンバーの `servers` も直す。
  - `GET /api/v1/discord/guild-members` … Bot がつながっていれば、入っている Discord サーバーの人を HTTP で取りに行く(`guild.fetch_members(limit=1000)`)。Gateway の Intents は変えない(変えると、開発者ページで設定していない人の Bot が切れる)。取れないとき(権限なし・Bot なし)は `{"members": [], "error": "一覧を取れませんでした。Discord の開発者ページで「Server Members Intent」をオンにするか、ユーザー ID を貼ってください"}`。取れたら `{"members": [{"id", "name"}]}`。

- [ ] **Step 1: 失敗するテストを書く**

```python
def test_member_gets_perms_without_account(bridge) -> None:
    bridge.set_config(members=[{"id": "7", "name": "taro", "power": True, "servers": ["a"]}])
    assert bridge.perms({"id": "7", "roles": []}, "a") == {"view", "power"}
    assert bridge.perms({"id": "7", "roles": []}, "b") == set()

def test_banned_discord_user_has_no_perms(tmp_path) -> None:
    class BannedAuth(FakeAuth):
        def is_banned_discord(self, i): return i == "7"
    b = db.DiscordBridge(service=None, webauth=BannedAuth(), folder=tmp_path, clock=Clock())
    b.set_config(members=[{"id": "7", "name": "taro", "power": True, "servers": "*"}])
    assert b.perms({"id": "7", "roles": []}, "a") == set()

def test_forget_users_removes_member(bridge) -> None:
    bridge.set_config(members=[{"id": "7", "name": "taro", "servers": "*"}])
    bridge.forget_users(["7"])
    assert bridge.info()["members"] == []
```

- [ ] **Step 2: FAIL を確かめる**
- [ ] **Step 3: 実装する**
- [ ] **Step 4: `pytest -q`・`ruff check .` → PASS**
- [ ] **Step 5: コミット「Discord のメンバーを足す」**

## Part C: Windows 版の画面

画面のタスクは、テストの代わりに確認用のスクリプトで画面を撮って目で見る。スクリプトは今あるものを使う: `C:/Users/sakac/AppData/Local/Temp/claude/s/803397117140/scratchpad/shots.py`(仮のコアを動かし、`MainWindow` を画面なしで開いて PNG を保存する。`QT_QPA_FONTDIR=C:/Windows/Fonts`、`appearance.apply` 済み)。消えていたら同じものを作り直す。各タスクの最後に、該当タブを開いて保存した PNG を見る。

### Task 6: 開け閉めできるパネル

**Files:**
- Modify: `mcsm/ui/widgets.py`、`mcsm/ui/theme.py`
- Test: `tests/test_fold.py`(新規。`QT_QPA_PLATFORM=offscreen` で `QApplication` を作る fixture `qapp`)

**Interfaces:**
- Produces: `class Fold(QFrame)`、`Fold(title: str, key: str, default_open: bool = False, right: QWidget | None = None)`
  - `body: QVBoxLayout` … 中身を入れる場所
  - `opened: Signal(bool)` … 開いた・閉じたとき
  - `is_open() -> bool`、`set_open(on: bool) -> None`
  - 開いているかは `QSettings("MCSM", "MCSM")` の `fold/<key>` に保存し、次に作ったときに読む。
  - 見出しの右に `right` を置く(ボタン・スイッチ)。見出しの文字を押すと開け閉め。
  - 見た目は今の `SetPanel` の色・角丸に合わせる(`theme.py` の QSS に `#Fold` を足す)。

- [ ] **Step 1: テストを書く**

```python
def test_fold_remembers_state(qapp) -> None:
    QSettings("MCSM", "MCSM").remove("fold/test/x")
    f = Fold("設定", "test/x", default_open=False)
    assert not f.is_open()
    f.set_open(True)
    assert Fold("設定", "test/x").is_open()
    QSettings("MCSM", "MCSM").remove("fold/test/x")
```

- [ ] **Step 2: FAIL → Step 3: 実装 → Step 4: PASS**
- [ ] **Step 5: コミット「開け閉めできるパネルを作る」**

### Task 7: AI連携タブと、タブの並び

**Files:**
- Modify: `mcsm/ui/remote_page.py`(`TABS` 44、`RemotePage.__init__` 138-179、`show_tab`、`_build_ai` 198-233、`refresh_clients` 276、`_build_log` 375)

**Interfaces:**
- Consumes: Task 6 の `Fold`。
- Produces: `TABS = ("AI連携", "Web版", "Android版", "Discord", "アカウント")`。`show_tab` のインデックスはこの並び。5つ目には Task 10 の `AccountTab` を入れる(Task 10 までは空の `QWidget` を置いておく)。

- [ ] **Step 1: `_build_ai` を3つの `Fold` にする**
  - `Fold("AIと連携", "ai/clients", default_open=True, right=[+ AIを追加])` … `refresh_clients` は追加済みの AI だけのカードを並べる。0件なら「まだありません。[+ AIを追加] から足せます」。Claude Desktop の「拡張機能ファイル」ボタンは残す。今の右上の追加ボタンは消す。
  - `Fold("設定", "ai/perms")` … 今の「AIにできること」をそのまま移す。
  - `Fold("操作ログ", "ai/log")` … 今の `_build_log` の表を移す。開いたとき(`opened`)と、開いている状態でタブを出したときだけ `load_log()`。
- [ ] **Step 2: 「記録」タブを消し、`show_tab` の分岐を新しい並びに合わせる。`add_entry` は操作ログの表に足す(閉じていても足してよい)。**
- [ ] **Step 3: `pytest -q`、確認用スクリプトで AI連携タブを撮って見る**
- [ ] **Step 4: コミット「AI連携タブを整理する」**

### Task 8: Web版タブ

**Files:**
- Modify: `mcsm/ui/web_tab.py`(`WebTab` 181-)、`mcsm/ui/web_external_ui.py`、`mcsm/ui/tailscale_ui.py`

**Interfaces:**
- Consumes: Task 6 の `Fold`。今の API(`/web/config`・`/web/external`・`/web/tailscale`・`/web/firewall`)はそのまま使う。
- Produces: `WebTab` からアカウントと端末の部分(229-245 の見出しまわり、招待リンク、`編集`・`削除`・`外す`)を取り除く。`WebApproveDialog`・`RoleServersBox`・招待のダイアログは Task 10 が使うので、同じファイルに名前を変えずに残す。

- [ ] **Step 1: 作る前に確かめる: `/web/config` がオフ(LAN オフ)のとき、`/web/external` と `/web/tailscale` をオンにできて、つながるか。できなければ、LAN がオフの間はその2つのスイッチを押せなくする。結果をコミットのメッセージに書く。**
- [ ] **Step 2: `Fold("基本設定", "web/basic", default_open=True)` に、LAN(今の「Web版を使う」)・インターネット・Tailscale の3つのスイッチを並べる。それぞれ今の API を呼ぶ。**
- [ ] **Step 3: `Fold("LAN", "web/lan", default_open=True)` … ポート・ファイアウォール・アドレス(コピー・ブラウザで開く)・QR。LAN がオンのときだけ見せる。ファイアウォールが未許可なら、パネルの上に注意と [許可する]。許可済みなら小さく「許可し直す」。**
- [ ] **Step 4: `Fold("インターネット", "web/internet")` … 今の `web_external_ui` の中身(スイッチ以外)を入れる。インターネットがオンのときだけ見せる。**
- [ ] **Step 5: `Fold("Tailscale", "web/tailscale")` … Tailscale の中から・だれでも(Funnel)のスイッチと [ダウンロード]。Tailscale がオンのときだけ見せる。基本設定の Tailscale のスイッチは「どちらかがオン」を表し、オンにすると「Tailscale の中から」をオン、オフにすると両方オフにする。**
- [ ] **Step 6: `pytest -q`、撮って見る(オン・オフの組み合わせを2つ以上)**
- [ ] **Step 7: コミット「Web版タブを整理する」**

### Task 9: Android版タブ

**Files:**
- Modify: `mcsm/ui/android_tab.py`、`mcsm/ui/remote_page.py`(作る所)

**Interfaces:**
- Produces: `AndroidTab(ctl: MainWindow)`(今は引数なし。Web 版の状態を見るので `ctl` を受け取る)、`load() -> None` … 最新版の名前を取りに行く。

- [ ] **Step 1: 3つの `Fold`(全部 `default_open=True`)**
  - 「Android アプリを入手」… QR とボタンのリンク先は `https://github.com/sunaneko1223/MCSM-Android/releases/latest`。ファイル名は `https://api.github.com/repos/sunaneko1223/MCSM-Android/releases/latest` の `assets[].name` のうち `.apk` で終わるもの。取りに行くのは画面を止めない別のスレッドで、取れなければ「最新版」。
  - 「つなぎ方」… 設計書 7.3 の3行。Web 版の入口が全部オフなら、上に注意と [Web版の設定へ](`RemotePage.show_tab(1)`)。
  - 「Android版でできること」… 設計書 7.3 の内容を箇条書きで。
- [ ] **Step 2: 撮って見る → コミット「Android版タブを作り直す」**

### Task 10: アカウントタブと、許可→権限の流れ

**Files:**
- Create: `mcsm/ui/account_tab.py`
- Modify: `mcsm/ui/main_window.py`(`_web_pending` 562-585)、`mcsm/ui/web_tab.py`(`WebApproveDialog`)、`mcsm/ui/remote_page.py`

**Interfaces:**
- Consumes: Task 2・3・4 のローカル API(`/web/overview` の `accounts[].owner`・`device_list`・`bans`、`/web/owner`、`/web/owner/{aid}`、`/web/accounts/{aid}/password`、`/web/accounts/{aid}/ban`、`/web/bans/{bid}`、今の `/web/invites`・`/web/accounts/{aid}`・`/web/devices/{did}`)、`/discord` の `links` と `/discord/links`(つなぐ・外す)。Task 6 の `Fold`。`web_tab.py` の `RoleServersBox`・招待のダイアログ。
- Produces: `class AccountTab(QScrollArea)`、`AccountTab(ctl: MainWindow)`、`load() -> None`。

- [ ] **Step 1: `_web_pending` を2段にする: `WebApproveDialog` は許可・拒否だけにする(役割の欄を出さない)。許可なら `POST /web/pending/{id}` を `{"approve": true}` で送り(役割なし＝見るだけ・0台)、成功したら `kind == "account"` のときだけ、続けて権限のダイアログ(`RoleServersBox` を入れたもの、タイトル「<名前> の権限」)を開く。保存なら `PUT /web/accounts/{p["account"]}`。閉じたら何もしない。**
- [ ] **Step 2: `AccountTab` を作る**
  - `Fold("アカウント", "acc/list", default_open=True, right=[+ アカウントを追加])` … オーナーがいなければボタンは「自分のアカウントを作る」(名前・パスワード・パスワードの確認の小さなダイアログ → `POST /web/owner`)。いれば招待のダイアログ。
  - アカウントごとのカード: 名前、`[オーナー]` か役割、端末(ラベルが `MCSMアプリ` で始まれば 📱、それ以外は 🌐。ラベル・いつ・IP・[ログアウト])、Discord(`links` の `account` が一致すれば `@名前 [外す]`、なければ `未接続 [つなぐ]`)。
  - オーナーのカード: [パスワードを変える] だけ。オーナー以外: [編集][削除][BAN]。オーナーがまだいなくて、管理者のカードなら [オーナーにする] も。
  - BAN のダイアログ: 設計書 7.5 の文。IP のチェックは、その人の端末の IP にインターネットのものがあるときだけ出す(画面では `ipaddress` で目安を決める。最後に決めるのはコア)。
  - `Fold("BAN リスト", "acc/bans")` … `bans` を並べて [解除]。0件なら「ありません」。
- [ ] **Step 3: `remote_page.py` の5つ目のタブに入れ、`show_tab(4)` で `load()`。許可・BAN のあとはアカウントタブを読み直す(`main_window.py` の `self.remote_page.web_tab.load()` を `self.remote_page.account_tab.load()` に)。**
- [ ] **Step 4: `pytest -q`、撮って見る(オーナーあり・なし、BAN リストあり)**
- [ ] **Step 5: コミット「アカウントタブを作る」**

### Task 11: Discord タブ

**Files:**
- Modify: `mcsm/ui/discord_tab.py`(`DiscordTab` 159-)

**Interfaces:**
- Consumes: Task 5 の `members`・`/discord/guild-members`、今の `/discord`・`/discord/check`・`/discord/catalog`・`/discord/test`。Task 6 の `Fold`。

- [ ] **Step 1: 4つの `Fold` にする**
  - 「1. 基本設定」(開く): 接続方法 [Bot | Webhook](今のラジオ)と状態の1行(✅ つながっています(名前) / ❌ つながっていません(理由))。
  - 「2. Bot」(開く。Webhook なら隠す): トークン・[保存して確かめる]・[Bot の作り方]・[Discord サーバーに招待]。「Bot の作り方」の文(42 行付近)に Server Members Intent をオンにする手順を1行足す。
  - 「3. サーバーごとの設定」(開く): サーバーごとのカード。通知・チャット・コンソール(Bot だけ)の行。Bot ならチャンネルの選択、Webhook なら URL の欄。通知する内容はカードの中にチェックで並べる(`EventsDialog` はやめる)。統合版の注意は統合版のカードにだけ。[テスト]。Bot がつながるまで押せない。
  - 「4. Discord で操作できる人」(Bot だけ): メンバー([+ メンバーを追加] → `/discord/guild-members` の一覧から選ぶ。`error` があれば文を出して ID を貼る欄)と、ロール(今の `RoleDialog`)。メンバーの編集は `RoleDialog` と同じ見た目のダイアログ。
  - 今の「Web版のアカウントとつなぐ」(`_render_links`・`_link`)は消す(アカウントタブへ)。
- [ ] **Step 2: `pytest -q`、撮って見る(Bot・Webhook の両方)**
- [ ] **Step 3: コミット「Discord タブを整理する」**

## Part D: Android アプリ(`repos/MCSM-Android`、ブランチは別に切る)

### Task 12: アプリの名乗りと端末の印

**Files:**
- Create: `app/src/main/java/io/github/sunaneko1223/mcsm/data/DeviceId.kt`
- Modify: `app/src/main/java/io/github/sunaneko1223/mcsm/data/Api.kt`(52 行の `User-Agent`、ログイン・アカウント作成・招待の確認)、`data/Store.kt`(`Pc`)、`ui/AuthScreens.kt`(招待の確認 85-130)
- Test: `app/src/test/java/io/github/sunaneko1223/mcsm/DeviceIdTest.kt`(新規)

**Interfaces:**
- Consumes: Task 4 の `pc_id`(招待の確認の返事)と、ヘッダー名 `X-MCSM-Device`。
- Produces:
  - `object DeviceId { fun forPc(androidId: String, pcId: String): String }` … `sha256("$androidId:$pcId")` の16進(64字)。`pcId` が空なら空文字。
  - User-Agent: `"MCSM-Android/${BuildConfig.VERSION_NAME} (${Build.MODEL.take(40)})"`。Updater の User-Agent は今のまま。
  - `Pc` に `pcId: String = ""` を足す(既定値があるので古い保存も読める)。招待の確認で受け取ったら保存する。ログイン・アカウント作成・招待の確認で `X-MCSM-Device` を付ける(`pcId` がまだないときは付けない)。
  - `ANDROID_ID` は `Settings.Secure.getString(contentResolver, Settings.Secure.ANDROID_ID)`。

- [ ] **Step 1: テストを書く**

```kotlin
@Test fun differentPcGivesDifferentId() {
    assertNotEquals(DeviceId.forPc("abc", "pc1"), DeviceId.forPc("abc", "pc2"))
    assertEquals(64, DeviceId.forPc("abc", "pc1").length)
    assertEquals("", DeviceId.forPc("abc", ""))
}
```

- [ ] **Step 2: FAIL → Step 3: 実装 → Step 4: ASCII のコピーで `testDebugUnitTest assembleDebug assembleRelease` が通る**
- [ ] **Step 5: `code == "banned"` のとき、招待の画面に「この端末は BAN されています」と出る。今のエラーの出し方で出るなら足さない。出なければ足す。**
- [ ] **Step 6: コミット「アプリの名乗りと端末の印を送る」**

## 最後に

### Task 13: 通しの確認

- [ ] `pytest -q`・`ruff check .`(Windows)、Android のビルドとテスト
- [ ] 確認用スクリプトで5つのタブを全部撮り、設計書の図と見比べる
- [ ] 仮のコアで、招待 → アカウント作成 → 許可 → 権限 → BAN → 同じ端末(同じクッキー)で招待を開くと 403、までを `httpx` で通す
- [ ] ECC のレビュー(`ecc:python-reviewer`・`ecc:kotlin-reviewer`、BAN・オーナーまわりは `ecc:security-reviewer`)を通して、指摘を直す
- [ ] push・PR・マージ・版の更新はオーナーに聞いてから
