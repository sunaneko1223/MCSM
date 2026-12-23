# MCSM

Windows で Minecraft のサーバーを立てて、動かして、面倒を見るためのアプリです。画面はぜんぶ日本語で、無料のオープンソース(MIT)です。

## できること

サーバーは Java版と統合版のどちらも作れます。Java版は Vanilla・Paper・Purpur・Spigot・Fabric・Forge・NeoForge・Quilt・Velocity・BungeeCord など、統合版は Bedrock 公式・PocketMine-MP・PowerNukkitX・WaterdogPE に対応しています。必要な Java は MCSM が勝手に用意します。

起動・停止・再起動・コンソールはもちろん、クラッシュしたら気づけます。MCSM の画面を閉じても、サーバーは動いたままです。

ふだんの管理もここでできます。

- プレイヤー(OP・ホワイトリスト・BAN)、ワールド、server.properties
- プラグイン・Mod(Modrinth・Hangar・Poggit から探して入れる)と統合版のアドオン
- バックアップ、スケジュール、CPU・メモリ・TPS のモニター
- 統合版(BDS)の新しいバージョンのお知らせと入れ替え(ボタンひとつ、自動にもできます)

友達に入ってもらうための設定や、外から操作するための機能もあります。

- ポート開放: UPnP(IPv4 の転送・IPv6 の穴あけ)と Windows ファイアウォールの設定
- Tailscale: ポートを開けられない環境でも、Tailscale 経由でマイクラに入ったり Web版を使ったりできます(Funnel を使えばだれでも開けます)
- Web版: スマホや別の PC のブラウザから操作できます。招待リンクから Web でアカウントを作ってもらい、PC で許可する流れです。役割(管理者・オペレーター・見るだけ)とサーバーごとの許可を決められます
- インターネットから使う: HTTPS にも対応しています(Let's Encrypt の IP アドレス証明書・自分のドメイン・自分で用意した証明書)。外部サービスのアカウントはいりません
- Discord: 自分で作った Bot をつなぐと、通知・チャットの橋渡し・/mcsm コマンド・コンソールのチャンネルが使えます(ロールやアカウントで権限を分けられます)。Webhook だけなら通知とチャットです
- AI: ローカルの MCP サーバーとして、Claude Desktop などから操作できます。AI に何をさせるかは画面で細かく決められます

Android アプリは [MCSM-Android](https://github.com/sunaneko1223/MCSM-Android) にあります。

## 入れ方

1. [Releases](https://github.com/sunaneko1223/MCSM/releases/latest) から **`MCSM-Setup-<バージョン>.exe`** をダウンロードして開きます
   - 「Windows によって PC が保護されました」と出たら、**「詳細情報」→「実行」** で進んでください。MCSM はコード署名をしていないので、この画面が出ます。インストーラーはこのリポジトリのコードから GitHub Actions で作っています
   - 最初に「自分だけ」か「すべてのユーザー」かを聞かれます。ふつうは「自分だけ」で大丈夫です(管理者の確認がいりません)
2. スタートメニューかデスクトップの **MCSM** から起動します
3. 新しいバージョンが出ると MCSM が知らせます。**アプリ設定 › MCSMについて › アップデート** から入れ替えられます

### Python で動かす(MCSM.bat)

1. Python 3.11 以上を入れます(python.org から。インストールのときに「Add python.exe to PATH」にチェックを入れてください)
2. このリポジトリをダウンロードして、**`MCSM.bat` をダブルクリック**します
   - 初回は自動でセットアップするので、数分かかります。2回目からはすぐ起動します
   - 更新で必要な部品が増えたときも、起動時に自動で入れます

データは `%APPDATA%\MCSM\` に設定とログ、`C:\MCSM\servers` にサーバー、`C:\MCSM\java` に Java を置きます(サーバーの場所は変えられます)。

## 開発

```
py -3.11 -m venv .venv
.venv\Scripts\activate
pip install -e .[gui,dev]
python -m mcsm.app          # コアがなければ裏で起動して接続します
ruff check .
pytest tests
```

- コア(FastAPI。127.0.0.1 だけで待ち受けて、トークンで認証)と画面(PySide6)は別のプロセスです
- インストーラーは `pyinstaller packaging/MCSM.spec` → `iscc /DMyVersion=x.y.z packaging\MCSM.iss` で作ります。main に push すると `.github/workflows/windows.yml` が同じことをして、新しいバージョンなら Releases に出します

## ライセンス

MIT License です(`LICENSE` を見てください)。使っている部品のライセンスは、アプリ設定 › アプリについて から見られます。Minecraft は Mojang Studios / Microsoft の商標で、MCSM は公式のものではありません。
