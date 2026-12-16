"""把 `sik-cards/<world_id>/*.json` 打包成 `data/worlds/<world_id>/cards/*.sik`。

角色卡按世界（游戏）分文件夹存放：
    data/worlds/<world_id>/cards/<card_id>.sik

用法：
    python scripts/pack_cards.py                    # 打包 sik-cards/ 下所有世界
    python scripts/pack_cards.py --cards sik-cards  # 指定源目录
    python scripts/pack_cards.py --out /tmp/worlds  # 指定 worlds 根目录
    python scripts/pack_cards.py --world greyhaven  # 只打包一个世界

目录约定：`sik-cards/<world_id>/*.json` 视为该世界；直接放在 `sik-cards/` 顶层的
json 视为内置世界 `demo`。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from src.core.schemas.sik import SikCard  # noqa: E402
from src.services.sik_service.service import (  # noqa: E402
    fingerprint,
    inspect,
    pack,
    unpack,
)
from src.utils.world_paths import CARDS_DIRNAME, check_world_id  # noqa: E402


def _groups(cards_root: Path, only: str | None) -> list[tuple[str, list[Path]]]:
    groups: list[tuple[str, list[Path]]] = []
    loose = sorted(cards_root.glob("*.json"))
    if loose and not only:
        groups.append(("demo", loose))
    for sub in sorted(p for p in cards_root.iterdir() if p.is_dir()):
        if only and sub.name != only:
            continue
        files = sorted(sub.glob("*.json"))
        if files:
            groups.append((sub.name, files))
    return groups


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cards", default=str(BACKEND_DIR.parent / "sik-cards"))
    parser.add_argument("--out", default=str(BACKEND_DIR.parent / "data" / "worlds"),
                        help="worlds 根目录（默认 data/worlds），卡写到 <out>/<world>/cards/")
    parser.add_argument("--world", default=None, help="只打包该世界")
    args = parser.parse_args()

    cards_root = Path(args.cards)
    worlds_root = Path(args.out)
    if not cards_root.is_dir():
        print(f"[!] 没有找到卡源目录：{cards_root}")
        return 1

    groups = _groups(cards_root, args.world)
    if not groups:
        print(f"[!] 没有找到卡：{cards_root}")
        return 1

    total = 0
    for world_id, files in groups:
        wid = check_world_id(world_id)
        out_dir = worlds_root / wid / CARDS_DIRNAME
        out_dir.mkdir(parents=True, exist_ok=True)
        print(f"[world] {wid} → {out_dir}")
        for path in files:
            payload = json.loads(path.read_text(encoding="utf-8"))
            card = SikCard.model_validate(payload)
            fp = fingerprint(card)
            card.meta.fingerprint = fp
            data = pack(card)
            out = out_dir / f"{card.meta.card_id}.sik"
            out.write_bytes(data)

            # 立即回读校验，防止打出坏包
            back, assets = unpack(data)
            assert back.meta.card_id == card.meta.card_id
            info = inspect(data)
            print(
                f"[ok] {card.meta.name:<8} {out.name:<24} {len(data):>5}B "
                f"blocks={info['block_count']} assets={len(assets)} fp={fp[:23]}…"
            )
            total += 1
    print(f"[done] {total} 张卡 → {worlds_root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
