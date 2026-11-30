"""红测乙（BUGFIX-07 撤单修锚 · 乙路留痕校验）：委托页不得把幽灵成交当成合法 filled 假绿。

故障面：GET /api/tickets/{tid} 对 cancelled 且带 fills 的委托回 display_filled=True，
委托撮合页据此展示假「已成」绿态。本修采用甲路径（幽灵撮合整笔拒写、正式成交零增），
本测试只校验页面读口径：cancelled 委托永远不得自报合法 filled。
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
    dbmod.DB_PATH = tmp_path / "cancel_fill_fake.db"
    dbmod.init_db()
    with TestClient(__import__("app").app) as c:
        yield c


def _headers(client, username="trader", password="trader123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_cancelled_ticket_detail_never_reports_fake_filled(client):
    """cancelled 委托详情不得回 display_filled 假绿，状态口径必须诚实。"""
    h = _headers(client)
    body = {
        "code": "TKT-CXL-RED-B",
        "sleeve_id": 1,
        "instrument_id": 2,
        "side": "sell",
        "order_type": "limit",
        "price": 3550,
        "qty": 10,
        "leverage": 1,
    }
    r = client.post("/api/tickets", headers=h, json=body)
    assert r.status_code == 200
    tid = r.json()["id"]

    # 先部分成交，再撤单：这是 cancelled 且带 fills 的真实形态
    r = client.post("/api/matcher/match", headers=h, json={"ticket_id": tid, "fill_qty": 4})
    assert r.status_code == 200
    r = client.post(f"/api/tickets/{tid}/cancel", headers=h)
    assert r.status_code == 200

    detail = client.get(f"/api/tickets/{tid}", headers=h).json()
    assert detail["status"] == "cancelled"
    # 假绿灯字段不得出现为 True
    assert detail.get("display_filled") is not True
    # 列表口径同样不得把 cancelled 算成已成交
    rows = client.get("/api/tickets", headers=h).json()
    row = next(x for x in rows if x["id"] == tid)
    assert row["status"] == "cancelled"
    assert row["filled_qty"] == 4  # 历史真实成交保留，但状态不假绿


def test_ghost_match_on_cancelled_ticket_does_not_pollute_fills_view(client):
    """撤单后再撮即使被调用，成交回报页也不得出现该委托的新增正式成交。"""
    h = _headers(client)
    body = {
        "code": "TKT-CXL-RED-B2",
        "sleeve_id": 2,
        "instrument_id": 3,
        "side": "buy",
        "order_type": "limit",
        "price": 147.5,
        "qty": 8,
        "leverage": 1,
    }
    tid = client.post("/api/tickets", headers=h, json=body).json()["id"]
    client.post(f"/api/tickets/{tid}/cancel", headers=h)

    before = {f["id"] for f in client.get("/api/matcher/fills", headers=h).json()}
    rm = client.post("/api/matcher/match", headers=h, json={"ticket_id": tid, "fill_qty": 8})
    assert rm.status_code == 409
    after = {f["id"] for f in client.get("/api/matcher/fills", headers=h).json()}
    assert after == before

    detail = client.get(f"/api/tickets/{tid}", headers=h).json()
    assert detail["fills"] == []
    assert detail.get("display_filled") is not True
