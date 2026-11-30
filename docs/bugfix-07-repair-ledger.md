# 修复册 · basispad-bugfix-07

## 故障单

- 单号：basispad-bugfix-07
- 标题：已撤销委托仍可被撮合（撤单仍撮埋雷案）
- 领域：其它垂类行业 · web3 区块链 量化交易（永续纸面基差台）
- 现象：委托 `status=cancelled` 后，撮合写口仍按原单成交，正式 `fills` 出现幽灵单；委托详情把幽灵成交包装成合法 `filled` 假绿；撤单与撮合并发时同单双成。

## 埋雷点（修复前）

1. `backend/matcher_svc.py` match 分支状态门禁放行 `cancelled`：
   `if ticket["status"] not in ("open", "partial", "cancelled")` —— 撤单仍可撮。
2. `backend/tickets_svc.py` `get_ticket` 对 `cancelled` 且带 fills 的委托回 `display_filled=True` —— 幽灵成交假绿。
3. `cancel_ticket` 不持有委托资源锁，与 match 的 `ticket:{id}` 锁不在同一互斥域 —— 双路并发双成。

## 交易要求（本修独用叙事，禁止粘到锁期禁改修）

- 已撤销委托禁止再撮合、禁止再入账；仅 `open` / `partial` 状态委托可成。
- 撤单后再撮互斥：撤单与撮合争抢同一委托资源锁 `ticket:{id}`，持锁内做状态门禁。
- 再撮合企图须拒写留痕：审计写清委托号与撤销态（`match_rejected`，detail 含 code 与 status=cancelled）。
- 败方路径只留痕：HTTP 409 + 审计行，不产生任何正式写；胜方事务提交后败方不得回滚胜方已落数据。

## 正确性口径（甲路径，当班封存，禁止折中双轨）

- 甲路径：cancelled 撮合整笔拒写，正式成交零增（`fills` 零增、`tickets.filled_qty` 零改、`positions` 零改）。
- 不设乙路径的影子成交草案表，不做「影子草案升正」；任何再撮请求在写口前被状态门禁拦截。
- 本修撤单禁撮叙事本修独用，禁止把本修撤单句整句搬迁或粘贴到结算锁期禁改等其它修复。

## 修复落点（异服务落点，禁止单点救齐三红）

| 红测 | 落点服务/页面 | 修复 |
| --- | --- | --- |
| 甲 `tests/bug_cancel_match_red.py` | 撮合服务 `matcher_svc.py` | 状态门禁收敛为仅 open/partial；fills 写口前跨表状态门禁联查拒写；拒写写审计 |
| 乙 `tests/bug_cancel_fill_fake.py` | 委托服务 `tickets_svc.py` | 拆除 `display_filled` 假绿，显示口径只认真实状态 |
| 争用 `tests/bug_cancel_race.py` | 委托服务 `tickets_svc.py` + 锁 `locks.py` | 撤单接入同一 `ticket:{id}` 资源锁，状态门禁移入持锁区；败方 409 留痕 |

配套只读/聚合（不承担红测主修复，仅口径对齐）：

- 审计服务 `audit_svc.py`：支持按 `action` 过滤留痕。
- 历史服务 `history_svc.py`：时间线成交事件 LEFT JOIN 委托状态，cancelled 名下成交显式标注。
- 策略簿服务 `sleeves_svc.py`：簿维度返回已撤销/可撮合委托计数。
- 总览服务 `dashboard_svc.py`：新增已撤销委托 KPI。
- 前端五页：总览页、委托撮合页、成交回报页、策略纸面簿页、时间线页（仅展示真实状态与禁撮提示，后端写口才是硬门禁；禁止只改页面置灰/角标动画应付）。

## 留痕动作字典

- `match_rejected`（entity=ticket）：再撮合拒写，detail 形如 `TKT-xxx status=cancelled 禁止再撮合` / 写口跨表拒写。
- `cancel_rejected`（entity=ticket）：不可撤状态下的撤单拒写，detail 含委托号与当前状态。
- `cancel`（entity=ticket）：正常撤单成功。

## 复现与验证

- 红测夹具（修链文件名互异强制）：
  - `tests/bug_cancel_match_red.py` —— 起笔「cancelled 委托仍撮合成功」
  - `tests/bug_cancel_fill_fake.py` —— 委托页幽灵成交假绿
  - `tests/bug_cancel_race.py` —— 双路并发抢「撤单后再撮互斥」双成
- 测试器〈撤单修锚〉：`bash scripts/run_cancel_anchor.sh`（pytest 标记 `cancel_anchor` 连跑三文件，见红未齐拒收）。
- 双请求争用脚本：`python3 scripts/duel_cancel_match_pack.py --rounds 30`。
- 核对口径：cancelled 不可撮合；仅 open/partial 可成；败方不得成功句。
