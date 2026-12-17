"""設定の保存で、ほかの人の変更と重なった項目を見つける(設計 5.4)。"""


def clashes(current: dict, base: dict, changes: dict) -> list[str]:
    """changes のうち、読んだとき(base)から今(current)までに変わっていて、自分の値とも違う項目。値は文字で比べる。"""
    return [k for k in changes if k in base and str(current.get(k)) != str(base[k]) and str(current.get(k)) != str(changes[k])]
