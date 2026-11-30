"""撤单消缺复现夹具起笔「cancelled 委托仍撮合成功」。

红测甲（BUGFIX-07 撤单修锚 · 甲路径）：
cancelled 状态委托走撮合写口必须整笔拒写——正式 fills 零增、委托状态零改、
仓位零改，且再撮合企图须拒写留痕（审计写清委托号与撤销态）。
正确性口径：甲路径 = cancelled 撮合整笔拒写，成交正式零增；不引入任何影子成交草案。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import db as dbmod  # noqa: E402

pytestmark = pytest.mark.cancel_anchor


@pytest.fixture()
def client(tmp_path):
    db_path = tmp_path / "cancel_match_red.db"
    dbmod.DB_PATH = db_path
    dbmod.init_db()
    with TestClient(__import__("app").app) as c:
        yield c


def _headers(client, username="trader", password="trader123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _make_open_ticket(client, headers, code: str) -> int:
    body = {
        "code": code,
        "sleeve_id": 1,
        "instrument_id": 3,
        "side": "buy",
        "order_type": "limit",
        "price": 147.5,
        "qty": 10,
        "leverage": 2,
    }
    r = client.post("/api/tickets", headers=headers, json=body)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _fills_for_ticket(client, headers, tid: int):
    return [f for f in client.get("/api/matcher/fills", headers=headers).json() if f["ticket_id"] == tid]


def test_cancelled_ticket_match_is_rejected_and_official_fill_zero_growth(client):
    """甲路径核心：cancelled 撮合整笔拒写，正式成交零增。"""
    h = _headers(client)
    tid = _make_open_ticket(client, h, "TKT-CXL-RED-A")
    before_fills = client.get("/api/matcher/fills", headers=h).json()

    rc = client.post(f"/api/tickets/{tid}/cancel", headers=h)
    assert rc.status_code == 200
    assert rc.json()["status"] == "cancelled"

    rm = client.post("/api/matcher/match", headers=h, json={"ticket_id": tid, "fill_qty": 5})
    # 撤单后再撮：整笔拒写，禁止 200 入账
    assert rm.status_code == 409, rm.text

    # 正式 fills 零增
    after_fills = client.get("/api/matcher/fills", headers=h).json()
    assert len(after_fills) == len(before_fills)
    assert _fills_for_ticket(client, h, tid) == []

    detail = client.get(f"/api/tickets/{tid}", headers=h).json()
    # 委托状态仍为 cancelled，filled_qty 零改
    assert detail["status"] == "cancelled"
    assert detail["filled_qty"] == 0
    # 不允许把幽灵成交包装成合法 filled（与红测乙呼应）
    assert detail.get("display_filled") is not True

    # 仓位零改：该委托簿/标的下不应因拒写产生任何仓位行
    sleeve = client.get("/api/sleeves/1", headers=h).json()
    assert all(p["qty"] == 0 for p in sleeve["positions"] if p["instrument_id"] == 3)


def test_rematch_attempt_is_refused_with_audit_trail(client):
    """再撮合企图须拒写留痕：审计写清委托号与撤销态。"""
    h = _headers(client)
    tid = _make_open_ticket(client, h, "TKT-CXL-RED-A2")
    client.post(f"/api/tickets/{tid}/cancel", headers=h)

    for _ in range(2):
        rm = client.post("/api/matcher/match", headers=h, json={"ticket_id": tid})
        assert rm.status_code == 409

    logs = client.get("/api/audit?limit=500", headers=h).json()
    refusals = [
        row
        for row in logs
        if row["entity"] == "ticket"
        and str(row["entity_id"]) == str(tid)
        and row["action"] == "match_rejected"
    ]
    assert refusals, "再撮合企图必须留痕"
    # 留痕写清委托号与撤销态
    assert all("cancelled" in row["detail"] for row in refusals)
    # 两次拒写都留痕，且正式成交始终零增
    assert len(refusals) == 2
    assert _fills_for_ticket(client, h, tid) == []


@pytest.mark.parametrize("seed_status", ["open", "partial"])
def test_only_open_and_partial_remain_matchable(client, seed_status):
    """核对口径：仅 open/partial 可成；cancelled 之外的终态同样不可撮。"""
    h = _headers(client)
    # open 新单
    tid = _make_open_ticket(client, h, f"TKT-OK-{seed_status}")
    if seed_status == "partial":
        r = client.post(
            "/api/matcher/match", headers=h, json={"ticket_id": tid, "fill_qty": 4}
        )
        assert r.status_code == 200 and r.json()["ticket_status"] == "partial"

    r = client.post("/api/matcher/match", headers=h, json={"ticket_id": tid, "fill_qty": 2})
    assert r.status_code == 200, r.text
    assert r.json()["ticket_status"] in ("partial", "filled")
    assert len(_fills_for_ticket(client, h, tid)) >= 1
