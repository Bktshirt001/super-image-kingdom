"""把 `sik-cards/*.json` 打包成 `.sik`（纯标准库 + 项目内 sik_service）。

用法：
    python scripts/pack_cards.py            # 打包到 data/sik/
    python scripts/pack_cards.py --out /tmp # 指定输出目录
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


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cards", default=str(BACKEND_DIR.parent / "sik-cards"))
    parser.add_argument("--out", default=str(BACKEND_DIR.parent / "data" / "sik"))
    args = parser.parse_args()

    cards_dir = Path(args.cards)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    files = sorted(cards_dir.glob("*.json"))
    if not files:
        print(f"[!] 没有找到卡：{cards_dir}")
        return 1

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
    print(f"[done] {len(files)} 张卡 → {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
