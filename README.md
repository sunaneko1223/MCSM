# MCSM (Minecraft Server Manager)

Windows で Minecraft のサーバーを作って、動かして、管理するためのアプリです。画面はすべて日本語。無料・オープンソース(MIT)。

## できること
- **サーバーを作る**: Java版(Vanilla・Paper・Purpur・Spigot・Fabric・Forge・NeoForge・Quilt・Velocity・BungeeCord など)と統合版(Bedrock 公式・PocketMine-MP・PowerNukkitX・WaterdogPE)。必要な Java も自動で用意
- **動かす**: 起動・停止・再起動・コンソール・クラッシュの検知。画面を閉じてもサーバーは止まりません
- **管理する**: プレイヤー(OP・ホワイトリスト・BAN)、ワールド、プラグイン・Mod(Modrinth・Hangar・Poggit から検索して導入)、統合版のアドオン、バックアップ、スケジュール、モニター(CPU・メモリ・TPS)、server.properties
- **ポート開放**: UPnP(IPv4 の転送・IPv6 の穴あけ)と Windows ファイアウォール
- **AI連携**: ローカル MCP サーバーとして Claude Desktop などから操作(できることは画面で細かく許可)
- **Web版**: スマホ・PC のブラウザから操作。招待リンク → Web でアカウント作成 → PC で許可。役割(管理者・オペレーター・見るだけ)とサーバーごとの許可
- **Tailscale**: ポートを開けられないときに、Tailscale でマイクラに入る・Web版を使う(Funnel でだれでも開ける)
- **統合版(BDS)のアップデート**: 新しいバージョンのお知らせ・ボタンひとつで入れ替え(自動も)
- **Discord 連携**: 自分で作った Bot(通知・チャットの橋渡し・/mcsm コマンド・コンソールのチャンネル、ロールやアカウントで権限)か、Webhook だけ(通知とチャット)
- **インターネットから使う**: HTTPS(Let's Encrypt の IP アドレス証明書・自分のドメイン・自分で用意した証明書)。外部サービスのアカウントは不要

Android アプリは [MCSM-Android](https://github.com/sunaneko1223/MCSM-Android) で作っています。

## 使い方(Windows)
1. [Releases](https://github.com/sunaneko1223/MCSM/releases/latest) から **`MCSM-Setup-<バージョン>.exe`** をダウンロードして開く
   - 「Windows によって PC が保護されました」と出たら、**「詳細情報」→「実行」** で進めます(MCSM はコード署名をしていないため。中身はこのリポジトリから GitHub Actions で作っています)
   - 最初の画面で「自分だけ」か「すべてのユーザー」かを選べます(ふつうは「自分だけ」。管理者の確認がいりません)
2. スタートメニューかデスクトップの **MCSM** から起動
3. 新しいバージョンが出ると知らせます。**アプリ設定 › MCSMについて › アップデート** から入れ替えられます

### Python で動かす(MCSM.bat)
1. Python 3.11 以上を入れる(python.org。インストール時に「Add python.exe to PATH」にチェック)
2. このリポジトリをダウンロードして、**`MCSM.bat` をダブルクリック**
   - 初回は自動でセットアップします(数分)。2回目からはすぐ起動します
   - 更新で部品が増えたときも、起動時に自動で入れます

データの置き場所: `%APPDATA%\MCSM\`(設定・ログ)、サーバーは既定で `C:\MCSM\servers`、Java は `C:\MCSM\java`。

## 開発
```
py -3.11 -m venv .venv
.venv\Scripts\activate
pip install -e .[gui,dev]
python -m mcsm.app          # コアがなければ裏で起動して接続します
ruff check .
```
- 構成: コア(FastAPI、127.0.0.1 限定・トークン認証)と画面(PySide6)は別のプロセス
- インストーラー: `pyinstaller packaging/MCSM.spec` → `iscc /DMyVersion=x.y.z packaging\MCSM.iss`(main に push すると `.github/workflows/windows.yml` が作って、新しいバージョンなら Releases に出します)

## ライセンス
MIT License(`LICENSE` を参照)。Minecraft は Mojang Studios / Microsoft の商標です。このソフトは公式のものではありません。
