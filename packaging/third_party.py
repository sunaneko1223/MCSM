"""インストーラーに入れる部品のライセンス一覧(THIRD_PARTY_LICENSES.txt)を作る。packaging/MCSM.spec から使う。"""

import re
import sys
from importlib import metadata
from pathlib import Path

HERE = Path(__file__).parent
QT = {"PySide6_Essentials", "shiboken6"}  # 配布物に LGPL の全文が入っていないので、packaging/licenses の全文を付ける
HEAD = """MCSM で使っている部品のライセンス

MCSM そのものは MIT License です。下の部品は、それぞれのライセンスで配られています。

Qt と PySide6(Qt for Python)は LGPL-3.0 で使っています。
- ソースコード: https://download.qt.io/official_releases/ (qt と QtForPython)
- _internal\\PySide6 と _internal\\shiboken6 のファイルは、自分で作ったものに置き換えられます
- Qt の中で使われている部品のライセンス: https://doc.qt.io/qt-6/licenses-used-in-qt.html
"""


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace").strip()


def _license_texts(dist: metadata.Distribution) -> list[str]:
    if dist.metadata["Name"] in QT:
        return ["LGPL-3.0(全文は、このファイルの最後にあります)"]
    files = [f for f in dist.files or [] if re.match(r"(licen[sc]e|copying|notice)", f.name, re.I) and f.suffix not in (".py", ".pyc")]
    return [_read(Path(f.locate())) for f in files]


def build(names: list[str]) -> str:
    """names は PyInstaller が集めたモジュール・ファイルの名前。ライセンス文のない部品があれば止める。"""
    owners = metadata.packages_distributions()
    tops = {re.split(r"[./\\]", n)[0] for n in names}
    dists = sorted({d for t in tops for d in owners.get(t, []) if d.lower() != "mcsm"}, key=str.lower)
    parts = [HEAD, f"===== Python {sys.version.split()[0]} =====\n\n" + _read(Path(sys.base_prefix) / "LICENSE.txt")]
    for name in dists:
        dist = metadata.distribution(name)
        texts = _license_texts(dist)
        if not texts:
            raise SystemExit(f"{name} のライセンス文が見つかりません")
        parts.append(f"===== {name} {dist.version} =====\n\n" + "\n\n".join(texts))
    parts += [f"===== {f.stem} =====\n\n{_read(f)}" for f in sorted((HERE / "licenses").glob("*.txt"), reverse=True)]
    return "\n\n\n".join(parts) + "\n"
