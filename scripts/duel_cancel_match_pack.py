#!/usr/bin/env python3
"""duel_cancel_match_pack — 撤单/撮合双请求争用包（basispad-bugfix-07）。

对同一委托同发 cancel 与 match 两请求，断言「撤单后再撮互斥」：
每轮至多一个成功，败方仅留痕（HTTP 409 + 审计），正式成交永不双成。

用法：
    python3 scripts/duel_cancel_match_pack.py [--rounds N] [--keep-db]
脚本使用独立临时库，不触碰 data/app.db，也不依赖登录态之外的任何环境。
"""
from __future__ import annotations

import argparse
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

import db as dbmod  # noqa: E402
from app import app  # noqa: E402


def _headers(client: TestClient) -> dict:
    r = client.post(
        "/api/auth/login", json={"username": "trader", "password": "trader123"}
    )
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['token']}"}


def run_duel(rounds: int) -> list[dict]:
    records: list[dict] = []
    barrier = threading.Barrier(2)
    with TestClient(app) as client:
        h = _headers(client)
        for i in range(rounds):
            code = f"TKT-DUEL-{i:04d}"
            tid = client.post(
                "/api/tickets",
                headers=h,
                json={
                    "code": code,
                    "sleeve_id": 1,
                    "instrument_id": 3,
                    "side": "buy",
                    "order_type": "limit",
                    "price": 147.5,
                    "qty": 10,
                    "leverage": 1,
                },
            ).json()["id"]

            def cancel():
                barrier.wait()
                r = client.post(f"/api/tickets/{tid}/cancel", headers=h)
                return "cancel", r.status_code

            def match():
                barrier.wait()
                r = client.post(
                    "/api/matcher/match", headers=h, json={"ticket_id": tid}
                )
                return "match", r.status_code

            with ThreadPoolExecutor(max_workers=2) as pool:
                fc = pool.submit(cancel)
                fm = pool.submit(match)
                results = dict((fc.result(), fm.result()))

            detail = client.get(f"/api/tickets/{tid}", headers=h).json()
            fills = [
                f
                for f in client.get("/api/matcher/fills", headers=h).json()
                if f["ticket_id"] == tid
            ]
            winners = [name for name, status in results.items() if status == 200]
            record = {
                "round": i,
                "ticket_id": tid,
                "results": results,
                "winner": winners[0] if winners else "none",
                "ticket_status": detail["status"],
                "official_fills": len(fills),
            }
            records.append(record)

            # 互斥硬断言：禁双成；败方必须 409 留痕
            assert len(winners) <= 1, f"第{i}轮撤单与撮合双成: {results}"
            assert all(code == 409 for name, code in results.items() if name not in winners)
            if record["winner"] == "cancel":
                assert detail["status"] == "cancelled" and not fills
            elif record["winner"] == "match":
                assert detail["status"] in ("partial", "filled") and len(fills) == 1
    return records


def main() -> int:
    parser = argparse.ArgumentParser(description="撤单/撮合双请求争用包")
    parser.add_argument("--rounds", type=int, default=30)
    parser.add_argument("--keep-db", action="store_true", help="保留临时库（默认销毁）")
    args = parser.parse_args()

    tmp = tempfile.TemporaryDirectory(prefix="duel_cancel_match_")
    dbmod.DB_PATH = Path(tmp.name) / "duel.db"
    dbmod.init_db()
    try:
        records = run_duel(args.rounds)
    finally:
        if args.keep_db:
            print(f"[keep-db] {dbmod.DB_PATH}")
            tmp.cleanup = lambda: None  # type: ignore[method-assign]
        else:
            tmp.cleanup()

    cancel_wins = sum(1 for r in records if r["winner"] == "cancel")
    match_wins = sum(1 for r in records if r["winner"] == "match")
    print(f"duel rounds={args.rounds} cancel_wins={cancel_wins} match_wins={match_wins}")
    print("PASS duel_cancel_match_pack: 撤单后再撮互斥，无一轮双成")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
