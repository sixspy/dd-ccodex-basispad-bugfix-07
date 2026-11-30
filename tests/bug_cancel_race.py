"""争用失败测（BUGFIX-07 撤单修锚）：双路并发抢「撤单后再撮互斥」，禁止双成。

同一委托并发发起 cancel 与 match，反复多轮：
- 每一轮最多一个请求成功，禁止撤单与撮合同单双成；
- 若撤单成功，则该委托终态 cancelled 且正式 fills 零增；
- 若撮合成功，则委托仍处 open/partial，后续撤单不得把已成部分回滚；
- 败方路径只留痕（409/审计），不得产生正式写。
"""
from __future__ import annotations

import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import db as dbmod  # noqa: E402

pytestmark = pytest.mark.cancel_anchor

ROUNDS = 20


@pytest.fixture()
def client(tmp_path):
    dbmod.DB_PATH = tmp_path / "cancel_race.db"
    dbmod.init_db()
    with TestClient(__import__("app").app) as c:
        yield c


def _token(client, username="trader", password="trader123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _make_ticket(client, headers, code: str) -> int:
    return client.post(
        "/api/tickets",
        headers=headers,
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


def test_cancel_match_race_never_double_succeeds(client):
    h = _token(client)
    barrier = threading.Barrier(2)
    outcomes = []

    def cancel(tid):
        barrier.wait()
        r = client.post(f"/api/tickets/{tid}/cancel", headers=h)
        return ("cancel", r.status_code)

    def match(tid):
        barrier.wait()
        r = client.post("/api/matcher/match", headers=h, json={"ticket_id": tid})
        return ("match", r.status_code)

    for i in range(ROUNDS):
        tid = _make_ticket(client, h, f"TKT-RACE-{i:03d}")
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(cancel, tid)
            f2 = pool.submit(match, tid)
            results = [f1.result(), f2.result()]
        successes = [name for name, code in results if code == 200]
        failures = [name for name, code in results if code == 409]

        # 互斥：禁止双成，且败方必须是 409 留痕而非静默
        assert len(successes) <= 1, f"第{i}轮双成: {results}"
        assert len(failures) == 2 - len(successes), f"第{i}轮败方未留痕: {results}"

        detail = client.get(f"/api/tickets/{tid}", headers=h).json()
        fills = [f for f in client.get("/api/matcher/fills", headers=h).json() if f["ticket_id"] == tid]

        if "cancel" in successes:
            # 撤单赢：终态 cancelled，正式成交零增
            assert detail["status"] == "cancelled"
            assert detail["filled_qty"] == 0
            assert fills == []
        else:
            # 撮合赢：委托仍是可成交态，成交真实入账；撤单败方不得回滚
            assert detail["status"] in ("open", "partial", "filled")
            assert len(fills) == 1
        outcomes.append(successes[0] if successes else "none")

    # 两种赢家都应实际出现过，避免测试被单一路径短路
    assert "cancel" in outcomes
    assert "match" in outcomes


def test_rematch_after_cancel_under_contention_only_audits(client):
    """已撤单委托在并发再撮下：全部拒写，仅审计留痕，正式成交零改。"""
    h = _token(client)
    tid = _make_ticket(client, h, "TKT-RACE-CXL")
    assert client.post(f"/api/tickets/{tid}/cancel", headers=h).status_code == 200

    barrier = threading.Barrier(4)

    def rematch():
        barrier.wait()
        r = client.post("/api/matcher/match", headers=h, json={"ticket_id": tid})
        return r.status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = list(pool.map(lambda _: rematch(), range(4)))

    assert codes == [409, 409, 409, 409]
    fills = [f for f in client.get("/api/matcher/fills", headers=h).json() if f["ticket_id"] == tid]
    assert fills == []
    detail = client.get(f"/api/tickets/{tid}", headers=h).json()
    assert detail["status"] == "cancelled"
    assert detail["filled_qty"] == 0

    logs = client.get("/api/audit?limit=500", headers=h).json()
    refusals = [
        row for row in logs
        if row["entity"] == "ticket" and str(row["entity_id"]) == str(tid)
        and row["action"] == "match_rejected" and "cancelled" in row["detail"]
    ]
    assert len(refusals) == 4
