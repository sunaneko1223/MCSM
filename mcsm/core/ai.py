"""AI連携(ローカルMCP)の設定と記録。コアが1か所で持つ(MCPサーバーはAPI経由で読み書きする)。

- 設定: ai/config.json … 有効/無効と「AIにできること」
- 記録: ai/activity.jsonl … AIがいつ・どのアプリから・何をしたか(1行1件)
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

# AIにできること(キー: (名前, 最初の値))
PERMS: dict[str, tuple[str, bool]] = {
    "read": ("サーバーの状態・ログを見る", True),
    "power": ("起動・停止・再起動", True),
    "command": ("コンソールにコマンドを送る", True),
    "settings": ("設定を変える", False),
    "backup": ("バックアップを作る", True),
    "players": ("プレイヤーの管理(OP・ホワイトリスト・キック・BAN)", False),
    "addons": ("プラグイン・Mod・アドオンを入れる・切り替える", False),
    "worlds": ("ワールドの切り替え・新しいワールド", False),
    "schedule": ("スケジュールの追加・切り替え", False),
    "create": ("サーバーを作る", False),
    "danger": ("消す操作(削除・強制終了・復元・ワールドの作り直し・プラグインや予定の削除)", False),
}

MAX_LOG_BYTES = 5 * 1024 * 1024  # これを超えたら古い記録を .old に回す


def default_config() -> dict:
    return {"enabled": False, "perms": {k: v for k, (_n, v) in PERMS.items()}}


class AiStore:
    def __init__(self, folder: Path) -> None:
        self.dir = folder
        self._lock = threading.Lock()

    @property
    def config_path(self) -> Path:
        return self.dir / "config.json"

    @property
    def log_path(self) -> Path:
        return self.dir / "activity.jsonl"

    # ---- 設定 ----
    def get_config(self) -> dict:
        cfg = default_config()
        try:
            d = json.loads(self.config_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cfg
        if isinstance(d, dict):
            cfg["enabled"] = bool(d.get("enabled", False))
            perms = d.get("perms") if isinstance(d.get("perms"), dict) else {}
            for k in PERMS:
                if k in perms:
                    cfg["perms"][k] = bool(perms[k])
        return cfg

    def set_config(self, enabled: bool | None = None, perms: dict | None = None) -> dict:
        with self._lock:
            cfg = self.get_config()
            if enabled is not None:
                cfg["enabled"] = bool(enabled)
            for k, v in (perms or {}).items():
                if k in PERMS:
                    cfg["perms"][k] = bool(v)
            self.dir.mkdir(parents=True, exist_ok=True)
            tmp = self.config_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.config_path)
            return cfg

    # ---- 記録 ----
    def add_activity(self, entry: dict) -> dict:
        e = {
            "time": float(entry.get("time") or time.time()),
            "client": str(entry.get("client", ""))[:80],
            "tool": str(entry.get("tool", ""))[:80],
            "label": str(entry.get("label", ""))[:80],
            "server": str(entry.get("server", ""))[:120],
            "detail": str(entry.get("detail", ""))[:2000],
            "ok": bool(entry.get("ok", False)),
            "message": str(entry.get("message", ""))[:1000],
        }
        with self._lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            try:
                if self.log_path.stat().st_size > MAX_LOG_BYTES:
                    os.replace(self.log_path, self.log_path.with_suffix(".old.jsonl"))
            except OSError:
                pass
            with self.log_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")
        return e

    def activity(self, limit: int = 500) -> list[dict]:
        """新しい順。"""
        try:
            lines = self.log_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out: list[dict] = []
        for ln in reversed(lines):
            try:
                out.append(json.loads(ln))
            except ValueError:
                continue
            if len(out) >= limit:
                break
        return out
