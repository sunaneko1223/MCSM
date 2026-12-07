"""server.properties の項目の定義(日本語の名前・説明・グループ・入力の形)。設計書 14-3。

ここに無い項目も消さずに「詳細」に出す(MCSMが知らない新しい項目に対応するため)。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

GROUPS = ("基本", "ワールド", "参加と安全", "ネットワーク")


@dataclass(frozen=True)
class Item:
    key: str
    group: str
    label: str
    desc: str
    kind: str  # bool / int / enum / text
    default: str
    min: int | None = None
    max: int | None = None
    options: list[tuple[str, str]] = field(default_factory=list)  # (値, 表示名)
    max_len: int | None = None

    def to_dict(self) -> dict:
        return asdict(self)


ITEMS: list[Item] = [
    # 基本
    Item("motd", "基本", "サーバーの説明文(MOTD)", "サーバー一覧で名前の下に出る文。", "text", "A Minecraft Server", max_len=200),
    Item("max-players", "基本", "最大人数", "同時に入れる人数。", "int", "20", 1, 1000),
    Item(
        "gamemode",
        "基本",
        "ゲームモード",
        "新しく入った人のゲームモード。",
        "enum",
        "survival",
        options=[
            ("survival", "サバイバル"),
            ("creative", "クリエイティブ"),
            ("adventure", "アドベンチャー"),
            ("spectator", "スペクテイター"),
        ],
    ),
    Item("force-gamemode", "基本", "ゲームモードを強制", "入るたびに上のゲームモードに戻す。", "bool", "false"),
    Item(
        "difficulty",
        "基本",
        "難易度",
        "敵の強さや空腹の減り方。",
        "enum",
        "easy",
        options=[("peaceful", "ピースフル"), ("easy", "イージー"), ("normal", "ノーマル"), ("hard", "ハード")],
    ),
    Item("hardcore", "基本", "ハードコア", "死ぬとスペクテイターになる。難易度はハード固定。", "bool", "false"),
    Item("pvp", "基本", "PvP", "プレイヤー同士で攻撃できる。", "bool", "true"),
    Item("allow-flight", "基本", "飛行を許可", "オフだと、飛べるMod等を使う人が「飛行」でキックされる。", "bool", "false"),
    Item("spawn-monsters", "基本", "モンスターを出す", "オフにすると敵モブが自然に湧かない。", "bool", "true"),
    # ワールド
    Item(
        "level-name",
        "ワールド",
        "ワールドのフォルダ名",
        "使うワールドのフォルダ。変えると別のワールドになる。",
        "text",
        "world",
        max_len=100,
    ),
    Item(
        "level-seed",
        "ワールド",
        "シード値",
        "地形の元になる値。空なら毎回ランダム。作成済みのワールドには効かない。",
        "text",
        "",
        max_len=100,
    ),
    Item(
        "level-type",
        "ワールド",
        "ワールドの種類",
        "新しく作るワールドの地形の種類。",
        "enum",
        "minecraft:normal",
        options=[
            ("minecraft:normal", "ふつう"),
            ("minecraft:flat", "フラット"),
            ("minecraft:large_biomes", "大きなバイオーム"),
            ("minecraft:amplified", "アンプリファイド"),
        ],
    ),
    Item("generate-structures", "ワールド", "建造物を生成", "村や遺跡などを作る。", "bool", "true"),
    Item(
        "spawn-protection",
        "ワールド",
        "スポーン保護の範囲",
        "スポーン地点の周りでOP以外が壊せない範囲(ブロック)。0で無効。",
        "int",
        "16",
        0,
        1000,
    ),
    Item("view-distance", "ワールド", "表示距離", "見えるチャンク数。大きいほど重い。", "int", "10", 2, 32),
    Item("simulation-distance", "ワールド", "シミュレーション距離", "作物や機械が動くチャンク数。大きいほど重い。", "int", "10", 2, 32),
    Item("allow-nether", "ワールド", "ネザーを有効化", "オフにするとネザーに行けない。", "bool", "true"),
    # 参加と安全
    Item("white-list", "参加と安全", "ホワイトリスト", "許可した人だけ入れる。", "bool", "false"),
    Item("enforce-whitelist", "参加と安全", "今いる人にも適用", "リストから外した人を、その場でキックする。", "bool", "false"),
    Item(
        "online-mode",
        "参加と安全",
        "正規アカウント認証",
        "Microsoftアカウントで本人確認する。オフにすると誰でも名前を名乗れて危険。",
        "bool",
        "true",
    ),
    Item("enforce-secure-profile", "参加と安全", "チャット署名を必須にする", "署名のないチャットのプレイヤーを入れない。", "bool", "true"),
    Item("player-idle-timeout", "参加と安全", "放置キック(分)", "この分数放置するとキック。0で無効。", "int", "0", 0, 10000),
    # ネットワーク
    Item("server-port", "ネットワーク", "ポート", "接続に使う番号。ふつうは25565。", "int", "25565", 1, 65535),
    Item("server-ip", "ネットワーク", "待ち受けIP", "特定のアドレスだけで待ち受けるとき。ふつうは空。", "text", "", max_len=100),
    Item(
        "network-compression-threshold",
        "ネットワーク",
        "通信の圧縮",
        "このバイト数以上の通信を圧縮する。-1で圧縮しない。",
        "int",
        "256",
        -1,
        65535,
    ),
    Item("enable-status", "ネットワーク", "サーバー一覧に状態を出す", "オフだと一覧でオフラインに見える。", "bool", "true"),
]

BY_KEY = {i.key: i for i in ITEMS}


_GM = [("survival", "サバイバル"), ("creative", "クリエイティブ"), ("adventure", "アドベンチャー")]
_DF = [("peaceful", "ピースフル"), ("easy", "イージー"), ("normal", "ノーマル"), ("hard", "ハード")]

# 統合版公式(Bedrock Dedicated Server)の server.properties
BDS_ITEMS: list[Item] = [
    Item(
        "server-name",
        "基本",
        "サーバー名",
        "サーバー一覧に出る名前(統合版は説明文ではなくこれが出ます)。",
        "text",
        "Dedicated Server",
        max_len=100,
    ),
    Item("max-players", "基本", "最大人数", "同時に入れる人数。", "int", "10", 1, 1000),
    Item("gamemode", "基本", "ゲームモード", "新しく入った人のゲームモード。", "enum", "survival", options=_GM),
    Item("force-gamemode", "基本", "ゲームモードを強制", "オンにすると、入るたびに上のゲームモードに戻します。", "bool", "false"),
    Item("difficulty", "基本", "難易度", "", "enum", "easy", options=_DF),
    Item("allow-cheats", "基本", "チートを許可", "オンにするとコマンドが使えます(実績は解除されなくなります)。", "bool", "false"),
    Item("level-name", "ワールド", "ワールド名", "worlds フォルダの中のどのワールドを使うか。", "text", "Bedrock level", max_len=100),
    Item("level-seed", "ワールド", "シード値", "新しくワールドを作るときだけ使います。", "text", "", max_len=100),
    Item("view-distance", "ワールド", "描画距離", "チャンク単位。大きいほど重くなります。", "int", "32", 5, 96),
    Item("tick-distance", "ワールド", "シミュレーション距離", "プレイヤーの周りで動く範囲(4〜12)。", "int", "4", 4, 12),
    Item("online-mode", "参加と安全", "Xbox ログインを必須にする", "オフにすると誰でも名前を偽って入れます。", "bool", "true"),
    Item("allow-list", "参加と安全", "許可リストを使う", "オンにすると、許可リストの人だけ入れます。", "bool", "false"),
    Item(
        "default-player-permission-level",
        "参加と安全",
        "初めて入った人の権限",
        "",
        "enum",
        "member",
        options=[("visitor", "見学者"), ("member", "メンバー"), ("operator", "オペレーター")],
    ),
    Item("player-idle-timeout", "参加と安全", "放置で切断(分)", "0 で切断しません。", "int", "30", 0, 1440),
    Item("texturepack-required", "参加と安全", "リソースパックを必須にする", "", "bool", "false"),
    Item("server-port", "ネットワーク", "IPv4 ポート", "UDP。ふつうは 19132。", "int", "19132", 1, 65535),
    Item("server-portv6", "ネットワーク", "IPv6 ポート", "UDP。ふつうは 19133。", "int", "19133", 1, 65535),
    Item("enable-lan-visibility", "ネットワーク", "LAN に表示", "同じネットワークの人の「フレンド」タブに出します。", "bool", "true"),
]

# PocketMine-MP の server.properties
PMMP_ITEMS: list[Item] = [
    Item("motd", "基本", "サーバー名", "サーバー一覧に出る名前。", "text", "PocketMine-MP Server", max_len=100),
    Item("max-players", "基本", "最大人数", "同時に入れる人数。", "int", "20", 1, 1000),
    Item("gamemode", "基本", "ゲームモード", "新しく入った人のゲームモード。", "enum", "survival", options=_GM),
    Item("force-gamemode", "基本", "ゲームモードを強制", "", "bool", "false"),
    Item(
        "difficulty",
        "基本",
        "難易度",
        "",
        "enum",
        "normal",
        options=[("0", "ピースフル"), ("1", "イージー"), ("2", "ノーマル"), ("3", "ハード")],
    ),
    Item("pvp", "基本", "PvP", "プレイヤー同士で攻撃できるか。", "bool", "true"),
    Item("hardcore", "基本", "ハードコア", "", "bool", "false"),
    Item("level-name", "ワールド", "ワールド名", "worlds フォルダの中のどのワールドを使うか。", "text", "world", max_len=100),
    Item("level-seed", "ワールド", "シード値", "新しくワールドを作るときだけ使います。", "text", "", max_len=100),
    Item("view-distance", "ワールド", "描画距離", "チャンク単位。", "int", "16", 2, 64),
    Item("xbox-auth", "参加と安全", "Xbox ログインを必須にする", "オフにすると誰でも名前を偽って入れます。", "bool", "true"),
    Item("white-list", "参加と安全", "ホワイトリストを使う", "オンにすると、ホワイトリストの人だけ入れます。", "bool", "false"),
    Item("server-port", "ネットワーク", "IPv4 ポート", "UDP。ふつうは 19132。", "int", "19132", 1, 65535),
    Item("server-portv6", "ネットワーク", "IPv6 ポート", "UDP。ふつうは 19133。", "int", "19133", 1, 65535),
    Item("enable-ipv6", "ネットワーク", "IPv6 で待ち受ける", "", "bool", "true"),
]

# PowerNukkitX の pnx.yml(キーは「区分.項目」)
PNX_ITEMS: list[Item] = [
    Item("settings.motd", "基本", "サーバー名", "サーバー一覧に出る名前。", "text", "PowerNukkitX Server", max_len=100),
    Item("settings.sub-motd", "基本", "サブタイトル", "一覧の2行目に出る文。", "text", "", max_len=100),
    Item("settings.maxPlayers", "基本", "最大人数", "同時に入れる人数。", "int", "20", 1, 1000),
    Item(
        "gameplay-settings.gamemode",
        "基本",
        "ゲームモード",
        "新しく入った人のゲームモード。",
        "enum",
        "0",
        options=[("0", "サバイバル"), ("1", "クリエイティブ"), ("2", "アドベンチャー"), ("3", "スペクテイター")],
    ),
    Item("gameplay-settings.forceGamemode", "基本", "ゲームモードを強制", "", "bool", "false"),
    Item(
        "gameplay-settings.difficulty",
        "基本",
        "難易度",
        "",
        "enum",
        "1",
        options=[("0", "ピースフル"), ("1", "イージー"), ("2", "ノーマル"), ("3", "ハード")],
    ),
    Item("gameplay-settings.pvp", "基本", "PvP", "プレイヤー同士で攻撃できるか。", "bool", "true"),
    Item("gameplay-settings.hardcore", "基本", "ハードコア", "", "bool", "false"),
    Item(
        "settings.defaultLevelName", "ワールド", "ワールド名", "worlds フォルダの中のどのワールドを使うか。", "text", "world", max_len=100
    ),
    Item("gameplay-settings.viewDistance", "ワールド", "描画距離", "チャンク単位。", "int", "8", 2, 64),
    Item(
        "gameplay-settings.spawnProtection",
        "ワールド",
        "スポーン保護",
        "スポーンの周りでブロックを壊せない範囲。0 で無効。",
        "int",
        "16",
        0,
        1000,
    ),
    Item("settings.xboxAuth", "参加と安全", "Xbox ログインを必須にする", "オフにすると誰でも名前を偽って入れます。", "bool", "true"),
    Item("settings.allowList", "参加と安全", "ホワイトリストを使う", "オンにすると、ホワイトリストの人だけ入れます。", "bool", "false"),
    Item("settings.port", "ネットワーク", "ポート", "UDP。ふつうは 19132。", "int", "19132", 1, 65535),
]

SCHEMAS: dict[str, list[Item]] = {"je": ITEMS, "bds": BDS_ITEMS, "pmmp": PMMP_ITEMS, "pnx": PNX_ITEMS}
CONFIG_FILE = {"je": "server.properties", "bds": "server.properties", "pmmp": "server.properties", "pnx": "pnx.yml"}
PORT_KEY = {"je": "server-port", "bds": "server-port", "pmmp": "server-port", "pnx": "settings.port"}
LEVEL_KEY = {"je": "level-name", "bds": "level-name", "pmmp": "level-name", "pnx": "settings.defaultLevelName"}
SEED_KEY = {"je": "level-seed", "bds": "level-seed", "pmmp": "level-seed", "pnx": None}


def items_for(schema: str | None) -> list[Item]:
    return SCHEMAS.get(schema or "je", ITEMS)


def validate(key: str, value: str, schema: str | None = "je") -> str | None:
    """値の問題(日本語)。問題なければ None。知らない項目は改行だけ禁止。"""
    if "\n" in value or "\r" in value or "\x00" in value:
        return "改行は使えません"
    item = next((i for i in items_for(schema) if i.key == key), None)
    if item is None:
        return None
    if item.kind == "bool":
        return None if value in ("true", "false") else "オン/オフで指定してください"
    if item.kind == "int":
        try:
            n = int(value)
        except ValueError:
            return "数字で入力してください"
        if (item.min is not None and n < item.min) or (item.max is not None and n > item.max):
            return f"{item.min}〜{item.max} の範囲で入力してください"
        return None
    if item.kind == "enum":
        return None if value in {v for v, _ in item.options} else "選択肢から選んでください"
    if item.max_len is not None and len(value) > item.max_len:
        return f"{item.max_len}文字以内にしてください"
    return None


def valid_key(key: str) -> bool:
    return bool(key) and key == key.strip() and not any(c in key for c in "=:#!\n\r\x00 ")
