# Web版の作り直し 実装計画

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Web版を Windows 版と同じ並び・同じ見た目で作り直し、ログイン周り・オーナーだけの操作・同時に使うときの守り(競合・誰の操作か)を足す。

**Architecture:** PC 側(`webauth.py`・`web_api.py`・`local_api.py`・`server_service.py`・`discord_bridge.py`)に仕組みを足してから、`mcsm/web/` を素の HTML/CSS/JS(ES モジュール、ビルドなし)で丸ごと書き直す。画面の中の「判断」(URL の読み取り・入力の確かめ・競合の見せ方)は DOM を触らない `logic.js` に集め、Node の `node --test` で確かめる。Windows 版は招待と許可のダイアログだけ変える。

**Tech Stack:** Python 3.11+ / FastAPI / PySide6 / pytest、素の JavaScript(ES2022 モジュール)/ CSS、Node 22+ の `node --test`(開発時の確かめだけ。配る物には入らない)

**Spec:** `docs/superpowers/specs/2026-12-17-web-ui-redesign-design.md`(モックアップ: `docs/superpowers/specs/2026-12-17-web-ui-mockups/`。`proto.html` が流れの基準、`login.html` が文言の基準、`index.html` が管理画面の形の基準)

## Global Constraints

- 作りは素の HTML / CSS / JavaScript。ビルドなし、新しいライブラリなし。
- 窓口 `/web/api/auth/*`・`/web/api/v1/*`・`/web/api/events`・`/web/api/upload/*`・`/web/api/export/*`・`/web/api/download/*` の形は変えない。足すのはよい。
- `RULES` とガードは緩めない。`grants_admin`(Web から管理者を増やせない)と `touches_owner` の守りは残す。
- `webauth` の JSON は古い形のまま読める。キーを足すだけ。
- 静的ファイルは `/static/<名前>` で、名前は `[a-z0-9_\-]+\.(js|css|svg|png)` だけ出る(`web_api.static`)。サブフォルダは作らない。
- CSP は今のまま(`default-src 'self'`、`style-src 'self' 'unsafe-inline'`、`connect-src 'self' ws: wss:`)。インラインの `<script>` と `onclick="..."` は使えない。イベントは `addEventListener`。
- 色は `theme.py` と同じ: BG `#0f1115`、PANEL `#15181e`、CARD `#1b1f27`、LINE `#262b35`、BORDER `#3a4150`、TEXT `#e6e8ec`、MUTED `#aab3c2`、ACCENT `#34d399`、WARN `#fbbf24`、DANGER `#f87171`、MCSM の文字 `#60a5fa`、INSET `#13161c`。
- 画面の幅: 1000px より広い=Windows 版と同じ、641〜1000px=左のメニューはアイコンだけ、640px 以下=≡・サーバーは選択欄。
- 文章はです・ます調で短く、Windows 版の言葉に合わせる。文言はモックアップのとおり。
- JS・CSS のファイルは 1 つ 800 行まで。
- ログインの回数と時間は今の値(`FAIL_LIMIT` 5、`FAIL_LOCK` 5 分、`PENDING_TTL` 5 分、`INVITE_TTL` 24 時間、`SESSION_IDLE` 60 日)。
- テスト: `.venv/Scripts/python -m pytest -q`、lint: `.venv/Scripts/python -m ruff check .`。JS は `node --test tests/web/`(`tests/test_web_logic.py` から呼ぶ。Node がなければ skip)。
- コミットは `git -c user.name=Claude -c user.email=noreply@anthropic.com commit`、短い日本語、最後に `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`。push はしない。

## Review Focus

- オーナーでない管理者が `/web/api/v1/web/overview` などを呼ぶ → 403 `forbidden`。アプリから呼んでも同じ。(Task 2 のテスト)
- Web から `X-MCSM-Actor: evil` を付けて操作する → コンソールに出る名前は、ログインしているアカウント名。(Task 3 のテスト)
- 2 人が同じ項目を別々の値に変える → あとの人に 409 `conflict`。違う項目なら両方残る。(Task 4 のテスト)
- 使用済み・期限切れの招待を開く → `ok: false` だけを返し、役割は返さない。(Task 1・Task 2 のテスト)
- 操作の途中でログインが切れる(401)→ ログイン画面に「ログインが切れました」、ログイン後に元の URL に戻る。外のサイトの URL には戻らない。(Task 6 の `afterLogin` テストと、Task 13 の手順)

---

### Task 1: 招待に役割を持たせる・自分のパスワードと端末(webauth)

**Files:**
- Modify: `mcsm/core/webauth.py`(`create_invite`・`invite_ok`・`signup`・`overview` の pending、新しいメソッド)
- Test: `tests/test_webauth.py`

**Interfaces:**
- Produces:
  - `WebAuth.create_invite(role: str = "viewer", servers: list[str] | str = (), hours: int = 24) -> str`。招待の dict に `role`・`servers` を足し、`expires` は `hours` から。`role` は `ROLES` のキーだけ、`hours` は 1〜168(ほかは `AuthError("invalid", ...)`)。
  - `WebAuth.invite_info(token: str, device_token: str | None = None, hw: str = "") -> dict` → 使える: `{"ok": True, "role": "operator", "role_label": "オペレーター", "expires": <unix>}`、使えない: `{"ok": False}`。BAN の端末は今の `invite_ok` と同じく `AuthError`。`invite_ok` は残し、`invite_info(...)["ok"]` を返す。
  - `signup` は招待の `role`・`servers` でアカウントを作る(古い招待で `role` がなければ今どおり `"viewer"`・`[]`)。
  - `overview()["pending"]` の各項目に `"role"`・`"servers"`(そのアカウントの今の値)を足す。
  - `WebAuth.change_own_password(account_id: str, current: str, new: str, keep_device_id: str) -> None`。今のパスワードが違えば `AuthError("bad_password", "今のパスワードが違います")`。新しいパスワードは `_check_pw`。変えたら、そのアカウントの `keep_device_id` 以外の端末を `session=False` にする。
  - `WebAuth.own_devices(account_id: str) -> list[dict]` → `{"id", "label", "last_seen", "ip", "session"}` の一覧(許可済みの端末だけ)。
  - `WebAuth.delete_own_device(account_id: str, device_id: str) -> None`。ほかのアカウントの端末なら `AuthError("not_found", "端末が見つかりません")`。

- [ ] **Step 1: 失敗するテストを書く**

```python
def test_invite_carries_role_and_servers(auth) -> None:
    tok = auth.create_invite("operator", ["survival"], hours=2)
    info = auth.invite_info(tok)
    assert info == {"ok": True, "role": "operator", "role_label": "オペレーター", "expires": info["expires"]}
    auth.signup(tok, "friend", "password1", "ua", "192.168.1.5")
    pend = auth.overview()["pending"][0]
    assert (pend["role"], pend["servers"]) == ("operator", ["survival"])

def test_invite_rejects_bad_role_and_hours(auth) -> None:
    with pytest.raises(AuthError):
        auth.create_invite("owner")
    with pytest.raises(AuthError):
        auth.create_invite("viewer", hours=0)

def test_used_invite_leaks_nothing(auth) -> None:
    tok = auth.create_invite("admin")
    auth.signup(tok, "friend", "password1", "ua", "192.168.1.5")
    assert auth.invite_info(tok) == {"ok": False}
    assert auth.invite_info("nope") == {"ok": False}

def test_old_invite_without_role_is_viewer(auth) -> None:
    tok = auth.create_invite()
    for i in auth.data["invites"]:
        i.pop("role", None)
        i.pop("servers", None)
    auth.signup(tok, "friend", "password1", "ua", "192.168.1.5")
    assert auth.overview()["pending"][0]["role"] == "viewer"

def test_change_own_password_logs_out_other_devices(auth) -> None:
    acc_id, keep, other = _account_with_two_devices(auth)
    with pytest.raises(AuthError):
        auth.change_own_password(acc_id, "wrong", "newpassword", keep)
    auth.change_own_password(acc_id, "password1", "newpassword", keep)
    assert {d["id"]: d["session"] for d in auth.own_devices(acc_id)} == {keep: True, other: False}

def test_delete_own_device_only_mine(auth) -> None:
    acc_id, keep, other = _account_with_two_devices(auth)
    someone_else = _other_account_device(auth)
    with pytest.raises(AuthError):
        auth.delete_own_device(acc_id, someone_else)
    auth.delete_own_device(acc_id, other)
    assert [d["id"] for d in auth.own_devices(acc_id)] == [keep]
```

(`_account_with_two_devices(auth) -> (account_id, device_id_1, device_id_2)` と `_other_account_device(auth) -> device_id` は、招待 → `signup` → `decide(approve=True)` → 別の端末で `login` → `decide` で作るテスト用ヘルパー。パスワードは `"password1"`。)

- [ ] **Step 2: 失敗を確かめる** — Run: `.venv/Scripts/python -m pytest -q tests/test_webauth.py -k "invite or own_"` / Expected: FAIL(`create_invite() got an unexpected keyword` など)

- [ ] **Step 3: Interfaces どおりに `webauth.py` を直す**

- [ ] **Step 4: 通ることを確かめる** — Run: `.venv/Scripts/python -m pytest -q tests/test_webauth.py` / Expected: PASS(前からあるテストも全部)

- [ ] **Step 5: コミット** — `招待に役割を持たせ、自分のパスワードと端末を変えられるようにする`

---

### Task 2: オーナーだけの操作・Web の窓口を足す(web_api / local_api)

**Files:**
- Modify: `mcsm/api/web_api.py`(`RULES`・`NEED`・`check`・`invite_check`・`login`・`set_cookie`、新しい窓口)
- Modify: `mcsm/api/local_api.py`(`POST /api/v1/web/invites` が本文を受ける)
- Create: `mcsm/web/icon-192.png`、`mcsm/web/icon-512.png`(`mcsm/ui/assets` のロゴから)
- Test: `tests/test_web_api.py`、`tests/test_e2e_web_flow.py`

**Interfaces:**
- Consumes: Task 1 の `create_invite`・`invite_info`・`change_own_password`・`own_devices`・`delete_own_device`
- Produces:
  - 段に `OWNER = "owner"` を足す。`check()` は `need == OWNER` のとき、`account.get("owner")` が真でなければ 403 `forbidden`「この操作はオーナーだけができます」。
  - `RULES` の Web 管理の行(`GET /web/overview`、`POST /web/invites`、`POST /web/pending/[^/]+`、`PUT`・`DELETE /web/accounts/[^/]+`、`DELETE /web/devices/[^/]+`)を `ADMIN` から `OWNER` にする。足す行(`OWNER`): `POST /web/accounts/[^/]+/ban`、`DELETE /web/bans/[^/]+`、`PUT /web/accounts/[^/]+/password`。
  - 足す行(`ADMIN`。Windows 版と同じことをするため): `POST S/icon`、`GET /system`、`POST /plan`。
  - `PUT /web/accounts/<id>/password` で相手がオーナー自身なら 403 `pc_only`(自分のは `/web/api/me/password`)。
  - `local_api` の `POST /api/v1/web/invites` は本文 `WebInviteBody {role: str = "viewer", servers: list[str] | str = [], hours: int = 24}`(本文なしも今どおり通る)を `create_invite` に渡す。返す形は今のまま。
  - `GET /web/api/auth/invite/{tok}` は `{"ok", "pc", "pc_id"}` に、`ok` が真のときだけ `"role"`・`"role_label"`・`"expires"` を足す。
  - `POST /web/api/auth/login` の本文に `"remember": bool`(省略時は真)。`set_cookie(resp, req, value, persistent: bool = True)`、偽なら `max_age` なし。
  - 新しい窓口(ログイン必須。なければ 401 `login`):
    - `POST /web/api/me/password` 本文 `{"current", "new"}` → `{"ok": true}`。今の端末は残す。`AuthError` は 400 でその `code`・`message`。
    - `GET /web/api/me/devices` → `{"devices": [...], "current": <今の端末の id>}`
    - `DELETE /web/api/me/devices/{did}` → `{"ok": true}`。今の端末なら 400 `invalid`「この端末は「ログアウト」から」。
  - `GET /manifest.json` → `{"name": "MCSM - <PC の名前>", "short_name": "<PC の名前>", "start_url": "/", "display": "standalone", "background_color": "#0f1115", "theme_color": "#0f1115", "icons": [{"src": "/static/icon-192.png", "sizes": "192x192", "type": "image/png"}, {"src": "/static/icon-512.png", "sizes": "512x512", "type": "image/png"}]}`、`media_type="application/manifest+json"`。PC の名前は `service.pc_name()`(なければ `"PC"`)。

- [ ] **Step 1: 失敗するテストを書く**

`tests/test_web_api.py`:

```python
@pytest.mark.parametrize("method,path", [
    ("GET", "/web/overview"), ("POST", "/web/invites"), ("POST", "/web/pending/x"),
    ("PUT", "/web/accounts/x"), ("DELETE", "/web/accounts/x"), ("DELETE", "/web/devices/x"),
    ("POST", "/web/accounts/x/ban"), ("DELETE", "/web/bans/x"), ("PUT", "/web/accounts/x/password"),
])
def test_web_management_is_owner_only(method, path) -> None:
    assert web_api.rule_for(method, path)[0] == web_api.OWNER

@pytest.mark.parametrize("method,path", [("POST", "/servers/a/icon"), ("GET", "/system"), ("POST", "/plan")])
def test_parity_routes_need_admin(method, path) -> None:
    assert web_api.rule_for(method, path)[0] == web_api.ADMIN
```

`tests/test_e2e_web_flow.py`(`_setup` を使い、手順は `test_invite_to_ban_flow` に合わせる):
- `test_admin_who_is_not_owner_gets_403` … オーナーを作り、別の管理者の端末から `GET /web/api/v1/web/overview` → 403、`error == "forbidden"`。オーナーの端末からは 200。
- `test_invite_page_shows_role_only_when_usable` … PC から `POST /api/v1/web/invites {"role": "operator"}` → `GET /web/api/auth/invite/<tok>` が `ok True`・`role "operator"`・`role_label "オペレーター"`。`signup` のあとは `ok False` で、`"role" not in` 返り値。
- `test_login_without_remember_sets_session_cookie` … 許可済みの端末で `{"remember": false}` → `set-cookie` に `Max-Age` がない。省略時はある。
- `test_me_password_and_devices` … 違う `current` → 400 `bad_password`、正しい → 200。`/me/devices` の `current` が今の端末。今の端末の `DELETE` → 400 `invalid`。
- `test_manifest_has_pc_name` … `GET /manifest.json` → 200、`content-type` に `manifest+json`、`short_name == service.pc_name()`。

- [ ] **Step 2: 失敗を確かめる** — Run: `.venv/Scripts/python -m pytest -q tests/test_web_api.py tests/test_e2e_web_flow.py` / Expected: FAIL(`OWNER` がない など)

- [ ] **Step 3: Interfaces どおりに直す**

- [ ] **Step 4: 通ることを確かめる** — Run: `.venv/Scripts/python -m pytest -q` / Expected: PASS(全体)

- [ ] **Step 5: コミット** — `Web の管理はオーナーだけにし、招待の役割・自分のアカウント・manifest の窓口を足す`

---

### Task 3: 誰の操作かをコンソールに残す

**Files:**
- Modify: `mcsm/services/server_service.py`(`note`)、`mcsm/api/local_api.py`(`actor` と各操作)、`mcsm/api/web_api.py`(`forward` のヘッダー)、`mcsm/api/discord_bridge.py`(操作のあと)
- Test: `tests/test_e2e_web_flow.py`、`tests/test_discord_bridge.py`

**Interfaces:**
- Produces:
  - `ServerService.note(name: str, text: str) -> None` … そのサーバーの `ServerManager._say(text)` を呼ぶ(`[MCSM] ` が付き、リングに残り、イベントでも流れる)。サーバーがなければ何もしない。
  - `local_api.actor(request) -> str` … ヘッダー `X-MCSM-Actor` の値(制御文字を除き、32 文字まで)。なければ `"PC"`。local API はトークン必須なので、このヘッダーを付けられるのは MCSM 自身だけ。
  - `web_api.forward` は内側への要求に `X-MCSM-Actor: <アカウント名>` を付ける。相手が送ってきた `X-MCSM-Actor` は内側へ渡さない(ヘッダーは `H | {...}` で作り直しているので、その形を守る)。
  - 文言(`<名>` は actor。操作が成功したあとだけ出す):
    - 起動 `<名> が起動しました`、停止 `<名> が停止しました`、再起動 `<名> が再起動しました`、強制終了 `<名> が強制終了しました`
    - コマンド `<名> がコマンドを実行: /<コマンド>`(先頭の / は 1 つだけ)
    - バックアップ `<名> がバックアップを作りました`、復元 `<名> がバックアップから戻しました`
    - ワールドの切り替え `<名> がワールドを「<ワールド名>」に切り替えました`
    - 設定 `<名> が設定を保存しました(<項目名を「、」でつなぐ。4 つ以上なら最初の 3 つ + 「ほか N 件」>)`(Task 4 で使う。ここでは関数 `settings_note(actor: str, keys: list[str]) -> str` を `server_service.py` に置いてテストする)
  - Discord の操作(起動・停止・再起動・コマンド)は actor `Discord: <Discord の表示名>`(32 文字で切る)。チャットの中継(`_chat_command`)は残さない。

- [ ] **Step 1: 失敗するテストを書く**
- `tests/test_e2e_web_flow.py::test_console_shows_who_ran_command` … 動いているふりのサーバーに、ログイン済みの端末から `POST /web/api/v1/servers/<名>/command {"text": "/time set day"}` を `X-MCSM-Actor: evil` 付きで送る → `service` のリングの最後が `"[MCSM] friend がコマンドを実行: /time set day"`。
- `tests/test_e2e_web_flow.py::test_pc_actor_when_no_header` … PC(`Bearer t`)から同じ → `"[MCSM] PC がコマンドを実行: /time set day"`。
- `tests/test_discord_bridge.py::test_discord_command_is_noted` … フェイクの service に `note` を足し、`"Discord: alice がコマンドを実行: /say hi"` で呼ばれる。
- `settings_note("a", ["x", "y", "z", "w", "v"]) == "a が設定を保存しました(x、y、z ほか 2 件)"`、`settings_note("a", ["x"]) == "a が設定を保存しました(x)"`。

(動いているふりのサーバーは、`send_command` が例外を出さないよう `ServerManager` の状態をテストの中で差し替える。既存のテストに同じやり方がなければ、`service.send_command` を monkeypatch で成功させ、`note` だけを本物で通す。)

- [ ] **Step 2: 失敗を確かめる** — Run: `.venv/Scripts/python -m pytest -q tests/test_e2e_web_flow.py tests/test_discord_bridge.py tests/test_web_api.py` / Expected: FAIL

- [ ] **Step 3: 実装する**

- [ ] **Step 4: 通ることを確かめる** — Run: `.venv/Scripts/python -m pytest -q` / Expected: PASS

- [ ] **Step 5: コミット** — `誰の操作かをコンソールに残す`

---

### Task 4: 項目ごとの競合を見る

**Files:**
- Create: `mcsm/core/conflict.py`
- Modify: `mcsm/services/server_service.py`(`save_properties`・`save_launch`・バックアップの設定・スケジュールの更新)、`mcsm/api/local_api.py`(本文に `base`・`force`、409)
- Test: `tests/test_conflict.py`、`tests/test_e2e_web_flow.py`

**Interfaces:**
- Consumes: Task 3 の `actor`・`settings_note`
- Produces:
  - `conflict.clashes(current: dict, base: dict, changes: dict) -> list[str]` … `changes` のキーのうち、`base` にあって `str(current.get(k)) != str(base[k])` かつ `str(current.get(k)) != str(changes[k])` のもの(並びは `changes` の順)。`base` にないキーは見ない。
  - `ServerService.last_change(name: str, section: str) -> dict | None` … `{"by": str, "at": float, "changes": {key: [old, new]}}`。メモリに、サーバー×まとまりごとに最後の 1 件だけ持つ。まとまりは `"properties"`・`"launch"`・`"backup"`・`"schedule:<id>"`。サーバー名を変えたら引き継ぐ。
  - 4 つの保存は本文に `base: dict | None = None` と `force: bool = False` を足す。`base` があり、`force` が偽で、`clashes` が空でなければ `ServiceError("conflict", "ほかの人が先に変えました", detail={"keys": [...], "last": last_change(...)})`(local_api では 409)。`base` がなければ今どおり(Windows 版・MCP は変えない)。
  - properties は今の `fingerprint` の確かめ(ファイルが外で書き換えられた)を残す。ただし `base` が来たときは `fingerprint` より `clashes` を使い、重ならなければ読み直した内容に `changes` だけを当てて保存する。
  - 保存できたら `last_change` を `actor` と `{key: [保存前の値, 新しい値]}` で更新し、`note(name, settings_note(actor, keys))` を出す。

- [ ] **Step 1: 失敗するテストを書く**

```python
from mcsm.core.conflict import clashes

def test_same_key_changed_by_both_is_a_clash() -> None:
    assert clashes({"max-players": "30"}, {"max-players": "20"}, {"max-players": "25"}) == ["max-players"]

def test_other_key_changed_is_not_a_clash() -> None:
    assert clashes({"max-players": "30", "motd": "a"}, {"max-players": "20", "motd": "a"}, {"motd": "b"}) == []

def test_both_set_same_value_is_not_a_clash() -> None:
    assert clashes({"pvp": "false"}, {"pvp": "true"}, {"pvp": "false"}) == []

def test_values_compared_as_text() -> None:
    assert clashes({"memory": 4096}, {"memory": "4096"}, {"memory": 8192}) == []
```

`tests/test_e2e_web_flow.py`:
- `test_properties_conflict_returns_409_with_last_change` … A(friend)が `base {"max-players": "20"}` で `30` に保存 → 200。B(オーナー)が同じ `base` で `25` → 409、`detail.keys == ["max-players"]`、`detail.last.by == "friend"`、`detail.last.changes == {"max-players": ["20", "30"]}`。B が `force: true` → 200、`server.properties` の `max-players` が `25`。
- `test_properties_different_keys_both_kept` … A が `motd` を、B(古い `base`)が `max-players` を変える → どちらも 200、両方の値が残る。

- [ ] **Step 2: 失敗を確かめる** — Run: `.venv/Scripts/python -m pytest -q tests/test_conflict.py tests/test_e2e_web_flow.py` / Expected: FAIL

- [ ] **Step 3: 実装する**

- [ ] **Step 4: 通ることを確かめる** — Run: `.venv/Scripts/python -m pytest -q` / Expected: PASS

- [ ] **Step 5: コミット** — `設定の保存で、項目ごとに競合を見る`

---

### Task 5: Windows 版の招待と許可

**Files:**
- Modify: `mcsm/ui/account_tab.py`(`+ アカウントを追加` → 招待のダイアログ、`_show_invite`)、`mcsm/ui/main_window.py`(`_after_approve`)
- Test: `tests/test_account_tab.py`

**Interfaces:**
- Consumes: Task 2 の `POST /web/invites {role, servers, hours}`、Task 1 の pending の `role`・`servers`、今の `ask_role`(`web_tab.py`)・`qr_label`
- Produces:
  - `account_tab.InviteDialog(parent, servers: list[str])` … 役割(管理者・オペレーター・見るだけ。最初はオペレーター)、サーバー(今の `RoleServersBox` と同じ選び方)、期限(1 時間・24 時間・7 日。最初は 24 時間 → `hours` 1・24・168)。`values() -> dict` は `{"role", "servers", "hours"}`。
  - 「作る」で `POST /web/invites` に `values()` を送り、`_show_invite` が QR とリンク、「リンクをコピー」「QR を保存」を出す。
  - `_after_approve(p)` は `ask_role(self, title, servers, p.get("role", "viewer"), p.get("servers", []))` で開く。

- [ ] **Step 1: 失敗するテストを書く**
- `test_invite_dialog_defaults` … `InviteDialog(None, ["survival", "creative"]).values() == {"role": "operator", "servers": [], "hours": 24}`
- `test_invite_posts_role` … 既存のフェイク `ctl` で、ダイアログを「見るだけ」「7 日」にして作る → `("POST", "/web/invites", {"role": "viewer", "servers": [], "hours": 168})` が呼ばれる

- [ ] **Step 2: 失敗を確かめる** — Run: `.venv/Scripts/python -m pytest -q tests/test_account_tab.py` / Expected: FAIL

- [ ] **Step 3: 実装する**

- [ ] **Step 4: 通ることを確かめる** — Run: `.venv/Scripts/python -m pytest -q` / Expected: PASS

- [ ] **Step 5: コミット** — `招待を作るときに役割と期限を選び、QR を出す`

---

### Task 6: Web版の土台とログイン周り

**Files:**
- Create: `mcsm/web/logic.js`、`mcsm/web/core.js`、`mcsm/web/auth.js`、`mcsm/web/main.js`
- Modify: `mcsm/web/index.html`、`mcsm/web/style.css`(作り直し)
- Create: `tests/web/logic.test.js`、`tests/test_web_logic.py`
- (`mcsm/web/app.js` は Task 13 で消す。ここで `index.html` は新しい入口に向ける)

**Interfaces:**
- Produces(`logic.js`。DOM を触らない ES モジュール):
  - `parseRoute(hash: string) -> {page: "list"|"account"|"remote"|"create"|"server", server?: string, tab?: string}` … `#/list`・`#/account`・`#/remote`・`#/create`・`#/s/<enc>/<tab>`。サーバー名は `decodeURIComponent`、タブがなければ `"dash"`。それ以外(`#/` を含む)は `{page: "server"}`(どのサーバーかは呼ぶ側で決める)。
  - `routeHash(r) -> string` … 逆。サーバー名は `encodeURIComponent`。
  - `afterLogin(saved: string | null) -> string` … `#/` で始まればそれ、ほかは `"#/"`。
  - `checkName(name) -> string`(よければ空文字)… `^[A-Za-z0-9_]{3,16}$`、文言「英数字と _ で 3〜16 文字にしてください」。
  - `checkPassword(pw, pw2) -> {pw: string, pw2: string}` … 8 文字未満「8 文字以上にしてください」、違えば `pw2` に「同じパスワードを入れてください」。
  - `fmtCode(code) -> string` … `"482913"` → `"482 913"`。
  - `tabsAfterOpen(tabs: string[], name) -> string[]`、`tabsAfterClose(tabs, name) -> string[]`(重ならない、開いた順)。
- Produces(`core.js`):
  - `el(tag, attrs, ...kids)`、`toast(text)`、`modal(title, body, buttons) -> Promise<string|null>`(今の `app.js` と同じ使い方。`attrs` の `on*` は `addEventListener` にする)
  - `api(method, path, body?)` → `/web/api/v1`、`auth(...)` → `/web/api/auth`、`me(...)` → `/web/api/me`。書き込みには `x-mcsm: 1`。401 なら `sessionStorage["mcsm.back"] = location.hash` を残して `onLoggedOut()` を呼ぶ。失敗は `Error(message)` に `.data`(本文)・`.status` を付けて投げる。
  - `events(onEvent)` … `/web/api/events` の WebSocket。切れたら 1・2・4・8 秒、以後 10 秒ごとに再接続。`state.online` を切り替え、`document.body.classList.toggle("offline", !online)`。
  - `state` … `{me, pc, device, servers, online}`。
- Produces(`auth.js`): `bootAuth() -> Promise<"ok"|"shown">`。`/auth/status` を見て、ログイン済みなら `"ok"`。ほかは次の画面を出して `"shown"`(文言・並びは `login.html`): ログイン(「この端末でログインしたままにする」は最初からチェック、`remember` で送る)、名前かパスワードが違う、まちがえすぎ(429 `locked` の文言をそのまま)、パスワードを忘れたとき、ログインが切れた(`sessionStorage["mcsm.back"]` があるとき)、許可を待つ(2 秒ごとに `/auth/status`)、許可されなかった、BAN(403 `banned`)、招待 ①②③(① は `/auth/invite/<tok>` の `role_label` と PC の名前)、招待が使えない、使えるようになりました。どの画面も上にロゴと `🖥 <PC の名前>`。`document.title = "MCSM - <PC の名前>"`。ログインできたら `location.hash = afterLogin(sessionStorage["mcsm.back"])` にして消す。
  - モックアップの「あと 3 回」「10 分」は使わない。止められたときは PC が返す文言をそのまま出す。
- `index.html` … `<link rel="manifest" href="/manifest.json">`、`<link rel="stylesheet" href="/static/style.css">`、`<script type="module" src="/static/main.js"></script>`。インラインのスクリプトなし。

- [ ] **Step 1: 失敗するテストを書く**

`tests/web/logic.test.js`:

```js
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
```

`tests/test_web_logic.py`:

```python
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent


@pytest.mark.skipif(shutil.which("node") is None, reason="Node がない")
def test_web_logic() -> None:
    r = subprocess.run(["node", "--test", "tests/web/"], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_web_files_are_small_and_flat() -> None:
    for p in (ROOT / "mcsm" / "web").iterdir():
        assert p.is_file(), f"{p.name}: サブフォルダは出せない"
        if p.suffix in (".js", ".css"):
            assert len(p.read_text(encoding="utf-8").splitlines()) <= 800, p.name
```

- [ ] **Step 2: 失敗を確かめる** — Run: `.venv/Scripts/python -m pytest -q tests/test_web_logic.py` / Expected: FAIL(`logic.js` がない)

- [ ] **Step 3: `logic.js` を書いてテストを通し、`core.js`・`auth.js`・`main.js`・`index.html`・`style.css` を書く**(`main.js` はこの段階では、ログイン後に「ログインしました」を出すだけでよい。Task 7 で骨組みに替える)

- [ ] **Step 4: 確かめる** — Run: `.venv/Scripts/python -m pytest -q` / Expected: PASS。本物で: 一時フォルダを `MCSM_HOME` にしてコアを動かし、PC の画面でオーナーと招待を作ってから、ブラウザで ログイン → 許可待ち → PC で許可 → 進む、パスワードをまちがえる、招待 ①〜③ を通す

- [ ] **Step 5: コミット** — `Web版の土台とログイン周りを作り直す`

---

### Task 7: 骨組み(左のメニュー・サーバーのタブ・幅・接続切れ・作業の枠)

**Files:**
- Create: `mcsm/web/shell.js`
- Modify: `mcsm/web/main.js`、`mcsm/web/style.css`、`mcsm/web/logic.js`

**Interfaces:**
- Consumes: Task 6 の `logic.js`・`core.js`
- Produces:
  - `renderShell(route, content: (main: HTMLElement) => void)`。形は `index.html`(モックアップ)のとおり:
    - 左: ロゴ、「つないでいる PC」(PC の名前・つなぎ方・「ほかの PC は?」)、ダッシュボード / サーバー一覧 / アカウント / (オーナーだけ)API & Remote、下に名前・役割・ログアウト。
    - 上: サーバーのタブ(`localStorage["mcsm.tabs"]`、状態の点、×)と「＋」(サーバー一覧へ)。640px 以下は ≡ と選択欄。
    - 上の帯: `body.offline` のとき「PC の MCSM とつながっていません。つなぎ直しています…」。`.needs-online` の付いたボタンと入力は、`body.offline` の間 `disabled`。
    - 右下の作業の枠: `/jobs` を 2 秒ごとに見て、動いている作業だけ出す。「このタブを閉じても PC では続きます」。
  - 「ほかの PC は?」の中身は `proto.html` のとおり。「この PC をホーム画面に追加」は `beforeinstallprompt` が来ていればそれを使い、来ていなければ「ブラウザのメニューの『ホーム画面に追加』から」と出す。
  - `logic.whereFromHost(host: string) -> string` … `100.64.0.0/10` の IP か `.ts.net` で終われば「Tailscale」、私用の IP(10/8・172.16/12・192.168/16・127/8)か `localhost` なら「家の中(LAN)」、ほかは「インターネット」。ポートは無視。

- [ ] **Step 1: テストを足す**

```js
test("whereFromHost", () => {
  assert.equal(L.whereFromHost("192.168.1.20:8080"), "家の中(LAN)");
  assert.equal(L.whereFromHost("100.101.7.3:8080"), "Tailscale");
  assert.equal(L.whereFromHost("pc.tail1234.ts.net"), "Tailscale");
  assert.equal(L.whereFromHost("mcsm.example.com"), "インターネット");
});
```

- [ ] **Step 2: 失敗を確かめる** — Run: `node --test tests/web/` / Expected: FAIL

- [ ] **Step 3: 実装する**

- [ ] **Step 4: 確かめる** — pytest 全体 PASS。ブラウザで 1280・800・375 の幅を見る。コアを止めると帯が出てボタンが押せなくなり、動かすと戻ること

- [ ] **Step 5: コミット** — `Web版の骨組みを Windows 版と同じ並びにする`

---

### Task 8: サーバーの画面 1(ダッシュボード・コンソール・プレイヤー)

**Files:**
- Create: `mcsm/web/server.js`(見出し・中のタブ・状態のボタン)、`mcsm/web/tab_live.js`(ダッシュボード・コンソール・プレイヤー)
- Modify: `mcsm/web/main.js`、`mcsm/web/logic.js`

**Interfaces:**
- Consumes: Task 7 の `renderShell`
- Produces:
  - 中のタブ: ダッシュボード / コンソール / プレイヤー / ワールド / プラグイン(統合版は Addon) / バックアップ / スケジュール / 設定。キーは `dash`・`console`・`players`・`worlds`・`plugins`・`backups`・`schedules`・`settings`。
  - ダッシュボードは Windows 版の `ServerDetailPage._build_overview` と同じ項目。今の Web版の「グラフ」はここ(Windows 版と同じ位置)。
  - 見出しの右のボタン: 停止中「起動」、動いている「再起動」「停止」、起動中は押せない「起動中…」。
  - コンソールは `[MCSM]` の行を `#60a5fa`。↑↓で前のコマンド(その端末の中だけ、50 件)。
  - ボタンは役割で出し分ける。`logic.can(me, need: "view"|"operate"|"admin"|"owner") -> boolean`。`historyPush(list, cmd, max = 50) -> string[]`(最後と同じなら足さない、多ければ古いものを捨てる)。

- [ ] **Step 1: テストを足す**

```js
test("can", () => {
  assert.equal(L.can({ role: "operator" }, "operate"), true);
  assert.equal(L.can({ role: "viewer" }, "operate"), false);
  assert.equal(L.can({ role: "admin", owner: false }, "owner"), false);
  assert.equal(L.can({ role: "admin", owner: true }, "owner"), true);
});
test("historyPush keeps newest and no repeats", () => {
  assert.deepEqual(L.historyPush(["a", "b"], "b"), ["a", "b"]);
  assert.deepEqual(L.historyPush(["a"], "c", 2), ["a", "c"]);
  assert.deepEqual(L.historyPush(["a", "c"], "d", 2), ["c", "d"]);
});
```

- [ ] **Step 2: 失敗を確かめる** — Run: `node --test tests/web/` / Expected: FAIL

- [ ] **Step 3: 実装する**

- [ ] **Step 4: 確かめる** — pytest 全体 PASS。ブラウザで、オペレーターと見るだけで出るボタンが違う。別のブラウザから起動すると両方の画面が変わる。コンソールに `[MCSM] <名前> が起動しました` が出る

- [ ] **Step 5: コミット** — `サーバーのダッシュボード・コンソール・プレイヤーを作り直す`

---

### Task 9: サーバーの画面 2(ワールド・プラグイン/Addon・バックアップ・スケジュール)

**Files:**
- Create: `mcsm/web/tab_files.js`(ワールド・プラグイン・Addon・アップロード)、`mcsm/web/tab_backup.js`(バックアップ・スケジュール)
- Modify: `mcsm/web/server.js`、`mcsm/web/logic.js`

**Interfaces:**
- Consumes: Task 8 の `server.js`、今の窓口(`/web/api/upload/{server}/{kind}`、`/web/api/export/{server}/world`、`/web/api/download/{tok}`)
- Produces:
  - 中身と並びは Windows 版の `worlds_tab.py`・`plugins_tab.py`・`addon_tab.py`・`backups_tab.py`・`schedule_tab.py` と同じ。PC の中の場所を選ぶボタンは「アップロード」「ダウンロード」に置き換える。
  - ワールドとプラグインの画面に、ファイルを落とすと入る場所(`dragover`/`drop`)。
  - アップロードは送った量で進み具合を作業の枠に出す(`XMLHttpRequest.upload.onprogress`)。`/jobs` に乗るものはそのまま。
  - `logic.changedOnly(base: object, edited: object) -> {changes, base}` … 変えた項目だけと、その項目の元の値。スケジュールの編集の保存はこれで `{..., base}` を送り、409 は Task 10 の `showConflict` を使う(Task 9 では 409 をトーストで出しておき、Task 10 で差し替える)。

- [ ] **Step 1: テストを足す**

```js
test("changedOnly", () => {
  assert.deepEqual(L.changedOnly({ a: "1", b: "2" }, { a: "1", b: "3" }), { changes: { b: "3" }, base: { b: "2" } });
  assert.deepEqual(L.changedOnly({ a: "1" }, { a: "1" }), { changes: {}, base: {} });
});
```

- [ ] **Step 2: 失敗を確かめる** — Run: `node --test tests/web/` / Expected: FAIL

- [ ] **Step 3: 実装する**

- [ ] **Step 4: 確かめる** — pytest 全体 PASS。ブラウザで、プラグインを落として入る、ワールドを書き出してダウンロードできる、バックアップを作って戻せる、統合版のサーバーでは Addon になる

- [ ] **Step 5: コミット** — `ワールド・プラグイン・バックアップ・スケジュールを作り直す`

---

### Task 10: 設定タブと競合の画面

**Files:**
- Create: `mcsm/web/tab_settings.js`
- Modify: `mcsm/web/server.js`、`mcsm/web/tab_backup.js`(409 を `showConflict` に)、`mcsm/web/logic.js`

**Interfaces:**
- Consumes: Task 4 の 409 `conflict`(`data.detail.keys`・`data.detail.last`)、Task 9 の `changedOnly`
- Produces:
  - 中身と並びは Windows 版の `settings_tab.py` と同じ(サーバーの設定・起動の設定・ポート・アイコンなど)。今の Web版の「ポート」はここ。管理者でない人には今どおり `clean_settings` の内容だけ。アイコンは PNG を選ぶと `POST /servers/<名>/icon {png_base64}`。
  - 保存は `changedOnly` で `{changes, base}` を送る(起動の設定・バックアップの設定も同じ形で、それぞれの窓口の本文に `base` を足す)。
  - `showConflict(err, mine: object) -> Promise<"theirs"|"overwrite">` … `modal` で「ほかの人が先に変えました」。本文は項目ごとに `<last.by> が <ago> に「<項目名>」を <old> → <new> に変えています。あなたは <自分の値> にしようとしています。`。ボタンは「相手の内容を見る」(読み直して、自分の入力は捨てる)と「上書きする」(`force: true` で送り直す)。
  - `logic.ago(seconds) -> string` … 60 秒未満「たった今」、1 時間未満「N 分前」、1 日未満「N 時間前」、それ以上「N 日前」。

- [ ] **Step 1: テストを足す**

```js
test("ago", () => {
  assert.equal(L.ago(30), "たった今");
  assert.equal(L.ago(120), "2 分前");
  assert.equal(L.ago(7200), "2 時間前");
  assert.equal(L.ago(172800), "2 日前");
});
```

- [ ] **Step 2: 失敗を確かめる** — Run: `node --test tests/web/` / Expected: FAIL

- [ ] **Step 3: 実装する**

- [ ] **Step 4: 確かめる** — pytest 全体 PASS。ブラウザを 2 つ開き、同じ項目を変えると競合の画面が出る、違う項目なら両方残る、「上書きする」で自分の値になる

- [ ] **Step 5: コミット** — `設定タブを作り直し、競合の画面を足す`

---

### Task 11: サーバーの作成(Windows 版のウィザードと同じ 4 段)

**Files:**
- Create: `mcsm/web/create.js`
- Modify: `mcsm/web/main.js`、`mcsm/web/logic.js`

**Interfaces:**
- Consumes: 今の窓口(`/catalog/*`・`/create/defaults`・`/java*`・`/arclight/*`・`/pocketmine/*`・`/servers/create`・`/jobs`)と、Task 2 で通した `/system`・`/plan`
- Produces:
  - 4 段は `create_wizard.py` の `STEPS = ("サーバーを選択", "サーバー設定", "起動の設定", "確認")` と同じ名前・同じ項目。置き場所は選ばせない(`web_api` が `dir`・`servers_root` を消す)。JVM 引数は Web で通るものだけ(通らなければ `web_api` の文言を出す)。
  - 作り始めたら、`BuildView` と同じく段階と進み具合を出す。タブを閉じても続き、作業の枠からも見られる。
  - 管理者だけ。サーバー一覧の「+ サーバーを作成」とこの画面は、管理者でなければ出さない。
  - `logic.nextStep(step: number, data: object) -> {step: number, error: string}` … 段 0: `type` と `version` がなければ「サーバーの種類を選んでください」。段 1: `name` が空白だけなら「名前を入れてください」(PC 側の決まりも「空でない」だけ。重なりなどは PC の `bad_name`・`dup_name` の文言をそのまま出す)。進めるときは `{step: step + 1, error: ""}`。

- [ ] **Step 1: テストを足す**

```js
test("nextStep needs type and name", () => {
  assert.equal(L.nextStep(0, {}).error, "サーバーの種類を選んでください");
  assert.equal(L.nextStep(1, { type: "paper", version: "1.21.4", name: "" }).error, "名前を入れてください");
  assert.equal(L.nextStep(1, { type: "paper", version: "1.21.4", name: "  " }).error, "名前を入れてください");
  assert.deepEqual(L.nextStep(1, { type: "paper", version: "1.21.4", name: "survival" }), { step: 2, error: "" });
});
```

- [ ] **Step 2: 失敗を確かめる** — Run: `node --test tests/web/` / Expected: FAIL

- [ ] **Step 3: 実装する**

- [ ] **Step 4: 確かめる** — pytest 全体 PASS。ブラウザで Paper と統合版を 1 つずつ作り、最後まで進む。オペレーターには入口が出ない

- [ ] **Step 5: コミット** — `サーバーの作成を Windows 版と同じ 4 段にする`

---

### Task 12: アカウントの画面と、オーナーの API & Remote

**Files:**
- Create: `mcsm/web/account.js`(自分のアカウント)、`mcsm/web/remote.js`(オーナーだけ)
- Modify: `mcsm/web/main.js`、`mcsm/api/web_api.py`(`grants_admin`)
- Test: `tests/test_e2e_web_flow.py`、`tests/test_web_api.py`

**Interfaces:**
- Consumes: Task 2 の `/web/api/me/password`・`/web/api/me/devices`、今の `/web/api/me/discord`、`OWNER` の窓口
- Produces:
  - `#/account`: 自分(名前・役割)、「パスワードを変える」(今・新しい・もう一度。`checkPassword` を使う。変えたら「ほかの端末はログアウトしました」)、ログインしている端末(📱/🌐・名前・最後に使った日・今の端末の印・ほかの端末の「ログアウト」)、Discord(今の画面の中身を移す)。
  - `#/remote`(`can(me, "owner")` のときだけメニューに出る): Windows 版の `account_tab.py` と同じ中身。アカウント(役割の変更・削除・BAN・パスワードの作り直し)、許可待ち(番号・許可・拒否。許可の役割は pending の `role` を最初から選ぶ)、招待を作る(役割・サーバー・期限、リンクとコピー)、BAN の一覧と解除。
  - Web からは管理者にできない(`grants_admin`)。役割の選択肢に管理者を出さず、「管理者にするのは PC の MCSM から」と書く。
  - `grants_admin` に `POST /web/invites` で `role == "admin"` を足す(招待で管理者を作れると守りを抜けるため)。
  - 公開の設定・Discord・AI 連携・Android 版タブは出さない。

- [ ] **Step 1: 失敗するテストを書く**
- `tests/test_web_api.py` の `test_admin_grants_need_pc` の parametrize に `("POST", "/web/invites", {"role": "admin"}, True)` と `("POST", "/web/invites", {"role": "viewer"}, False)` を足す。
- `tests/test_e2e_web_flow.py::test_owner_can_manage_from_web` … オーナーの端末から `GET /web/api/v1/web/overview` が 200、`POST /web/api/v1/web/invites {"role": "viewer"}` が 200、`{"role": "admin"}` が 403 `pc_only`。

- [ ] **Step 2: 失敗を確かめる** — Run: `.venv/Scripts/python -m pytest -q tests/test_web_api.py tests/test_e2e_web_flow.py` / Expected: FAIL

- [ ] **Step 3: `grants_admin` を直し、画面を実装する**

- [ ] **Step 4: 確かめる** — pytest 全体 PASS。ブラウザで、オーナーには API & Remote が出て、管理者・オペレーターには出ない。パスワードを変えると、別のブラウザのログインが切れる

- [ ] **Step 5: コミット** — `アカウントの画面と、オーナーの API & Remote を作る`

---

### Task 13: 古い画面を消して、全体を通す

**Files:**
- Delete: `mcsm/web/app.js`
- Modify: `CHANGELOG.md`(いちばん上に「## 未リリース」を作り、Web版の作り直しを書く。バージョンは上げない)

- [ ] **Step 1: `app.js` を消し、参照が残っていないか見る** — Run: `git grep -n "app\.js" mcsm tests` / Expected: 何も出ない

- [ ] **Step 2: 全体のテストと lint** — Run: `.venv/Scripts/python -m pytest -q` と `.venv/Scripts/python -m ruff check .` / Expected: PASS・指摘なし

- [ ] **Step 3: 本物で通す** — 一時フォルダを `MCSM_HOME` にしてコアを動かし、`proto.html` の「ためすこと」のうちブラウザと PC の 1〜7 を本物で通す。加えて: 操作の途中でクッキーを消す → 「ログインが切れました」→ ログインし直すと元の URL に戻る。375px の幅で ≡・選択欄・作業の枠を見る

- [ ] **Step 4: コミット** — `古い Web版を消す`

---

## 設計書との対応と、計画で決めたこと

- 設計書の節と Task: 5.1・5.2 → T7/T8、5.3 → T2/T8/T12、5.4 → T3/T4/T10、5.5 → T6/T7、5.6 → T7/T9/T11、5.7 → T9、5.8 → T2(manifest)/T6/T7、5.9 → Android の作り直しで(この計画ではやらない)、5.10・5.11 → T1/T2/T6、5.12 → T5、5.13 → T2/T9/T10/T11、5.14 → T1/T2/T12、5.15 → このブランチ・T13。
- 設計書の「版」(5.4)は、保存前の値(`base`)を送って項目ごとに比べる形にする(Task 4)。版の番号は持たない。同じことができて、窓口が増えない。最後の変更は設計書どおり 1 件だけ持つ。
- 設計書では Web のオーナーは「Windows 版のアカウントタブと同じ中身」だが、`grants_admin` の守りを残すので、Web からは管理者にできない(Task 12)。「守りは緩めない」を優先した。
- Android アプリの管理者向けの画面は、Task 2 でオーナーだけになったあと動かなくなる。Android の作り直しで合わせる(この計画ではやらない)。
