# Service Export Settlement Ledger

面向海外整体服务合同（设备、软件许可、培训、运维、本地化）的**多币种结算后端**。
不含前端；提供合同 → 里程碑 → 计费 → 开票 → 收款 → 退款/冲销 → 试算平衡/账龄 的完整闭环。

技术栈：**Python 3.12 · FastAPI · SQLAlchemy 2.0 · PostgreSQL 16 · Alembic · Docker Compose**，
不依赖任何外部支付或汇率服务。

---

## 1. 核心设计原则

1. **定点十进制，禁用浮点**：所有金额在 [decimal_utils.py](file:///Users/huangding/Documents/GSB%203/0724/service-export-settlement-ledger-GSB-0724-Squirtle/app/decimal_utils.py) 中使用
   `Decimal`，`to_decimal()` 见到 `float` 会直接抛 `TypeError`；
   汇率与金额按币种精度 `ROUND_HALF_UP` 量化（JPY/KRW=0 位小数，其余=2 位）。
2. **三币种解耦**：合同币种（功能币）、发票币种、收款币种可各不相同；
   每次按**业务日期**选择已维护的汇率版本，版本号落库到 `fx_version_used`。
3. **逐行舍入再汇总**：开票时每行净额先换算到发票币种并量化，再相加；
   `rounding_difference = 已舍入之和 - 未舍入之和(量化)` 记入 `rounding_difference` 列，
   并贷记/借记科目 `4999 ROUNDING`，避免逐行误差被汇总掩盖。
4. **不可删除的复式分录**：开票、收款、退款、冲销每次落库一条 `JournalEntry` + 多条 `JournalLine`；
   分录**始终平衡**（功能币借=贷；单币种条目本币也平衡），余额由 `SUM(journal_lines)` 派生，
   **从不**直接写 `invoice.paid_amount` 之外的余额列（`paid_amount/status` 仅作缓存，由分录重新计算）。
5. **状态机**：`DRAFT → ISSUED → PARTIAL → SETTLED`，或任意非终态 → `VOID`；
   `ISSUED/PARTIAL/SETTLED` 不能直接作废，只能**退款**或**冲销**；
   作废 ISSUED 发票不是删除分录，而是**再写一条红字（反向）分录**保留审计轨迹。
6. **幂等 + 并发安全**：
   - 支付的 `external_txn_id` 唯一，重复提交返回原付款（数据库唯一约束 + 预查双保险）。
   - 同一支付内按发票 id 升序 `SELECT ... FOR UPDATE`，两笔并发核销同一张发票时，
     第二笔读到的未收金额是第一笔提交后的值，永远不会超过未收金额。
7. **退款与冲销按历史汇率回冲**：退款按原分摊 `fx_rate_payment_to_invoice` 比例回拨；
   冲销使用开票时刻的 `fx_version_used`，确保跨币种账龄与功能币利润不被新汇率污染。

科目表（[constants.py](file:///Users/huangding/Documents/GSB%203/0724/service-export-settlement-ledger-GSB-0724-Squirtle/app/constants.py)）：

| 科目 | 名称 | 方向 |
|------|------|------|
| 1000 | Cash | 借（资产） |
| 1100 | Accounts Receivable | 借（资产） |
| 2000 | Refund Liability | 贷（负债） |
| 2100 | Tax Payable | 贷（负债） |
| 2200 | Unapplied Cash | 贷（负债/多收暂挂） |
| 4000–4004 | Revenue by charge type | 贷（收入） |
| 4100 | Discount | 借（收入抵减） |
| 4200 | SLA Penalty | 借（收入抵减） |
| 4300 | Bad Debt | 借（费用） |
| 4900 | FX Gain/Loss | 轧差 |
| 4999 | Rounding | 轧差 |

---

## 2. 一键启动

前置条件：已安装 [Docker Desktop / OrbStack](https://docs.docker.com/compose/)。

```bash
docker compose up --build
```

首次启动会：

1. 启动 PostgreSQL 16（端口 `5432`，库/账号/密码 = `settlement/settlement/settlement`）；
2. 在 API 容器中执行 `alembic upgrade head` 建表；
3. 执行 `python -m app.seed` 写入示例汇率版本与阶梯折扣表；
4. 启动 uvicorn，监听 `http://localhost:8000`。

健康检查：

```bash
curl http://localhost:8000/health
# {"status":"ok","app":"settlement-ledger"}
```

OpenAPI 文档：<http://localhost:8000/docs>。

本地不使用 Docker 时也可以：

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export DATABASE_URL=postgresql+psycopg://settlement:settlement@localhost:5432/settlement
alembic upgrade head
python -m app.seed
uvicorn app.main:app --reload
```

---

## 3. 从签约到结清的验收脚本

下面这段 `bash` 脚本从零开始，演示合同 USD → 计费（含 5% 折扣 + 2% SLA 罚款 + 阶梯折扣）
→ 发票 EUR（不同币种）→ 部分收款 CNY（第三个币种）→ 幂等重复支付 → 尾款 USD → 多收暂挂 →
拒绝作废已结清发票 → 试算平衡。假设 `docker compose up` 已在运行。

```bash
set -e
BASE=http://localhost:8000/api/v1

echo "=== 1) 签约（合同 USD，两个里程碑）==="
CID=$(curl -s -X POST $BASE/contracts -H 'Content-Type: application/json' -d '{
  "customer_name":"Acme Overseas",
  "contract_ccy":"USD","signed_date":"2026-02-01","total_amount":"185480",
  "milestones":[
    {"name":"M1 Delivery","due_date":"2026-03-01","fixed_amount":"74480"},
    {"name":"M2 Ops","due_date":"2026-06-01","fixed_amount":"111000"}
  ]
}' | python -c "import sys,json;print(json.load(sys.stdin)['id'])")
echo "contract_id=$CID"

echo "=== 2) 设备行：10*8000=80000，5% 折扣=4000，2% SLA 罚款=(80000-4000)*2%=1520，净额=74480 USD ==="
EQ=$(curl -s -X POST $BASE/billing/contracts/$CID/charges -H 'Content-Type: application/json' -d '{
  "charge_type":"EQUIPMENT","billing_mode":"FIXED_PREPAYMENT","description":"Server hardware",
  "quantity":10,"unit_price":"8000","discount_pct":"5","sla_penalty_pct":"2","charge_date":"2026-03-05"
}' | python -c "import sys,json;print(json.load(sys.stdin)['id'])")

echo "=== 3) 运维：1200 小时 * 100 = 120000，阶梯折扣 0/5%/10% 边际，折扣=9000，净额=111000 USD ==="
OPS=$(curl -s -X POST $BASE/billing/contracts/$CID/charges -H 'Content-Type: application/json' -d '{
  "charge_type":"OPS_SUPPORT","billing_mode":"TIERED_DISCOUNT","description":"Ops hours",
  "quantity":1200,"unit_price":"100","tiered_discount_id":1,"sla_penalty_pct":"0","charge_date":"2026-03-05"
}' | python -c "import sys,json;print(json.load(sys.stdin)['id'])")

echo "=== 4) 开票：发票币种 EUR（与合同 USD 不同），逐行按 v1 汇率 0.92 换算再舍入 ==="
INV=$(curl -s -X POST $BASE/invoices -H 'Content-Type: application/json' -d "{
  \"contract_id\":$CID,\"invoice_ccy\":\"EUR\",
  \"issue_date\":\"2026-03-10\",\"due_date\":\"2026-04-10\",
  \"charge_line_ids\":[$EQ,$OPS],\"tax_amount\":\"0\",\"memo\":\"Q1 invoice\"
}")
IID=$(echo "$INV" | python -c "import sys,json;print(json.load(sys.stdin)['id'])")
echo "$INV" | python -c "import sys,json;d=json.load(sys.stdin);print('invoice total EUR:',d['total_amount'],'rounding_diff:',d['rounding_difference'])"

echo "=== 5) 开具发票 -> 生成不可删除的复式分录（Dr AR / Cr Revenue / Cr Tax / Cr 4999 如有舍入差）==="
curl -s -X POST $BASE/invoices/$IID/issue -H 'Content-Type: application/json' -d '{"issue_date":"2026-03-10","due_date":"2026-04-10"}' >/dev/null

echo "=== 6) 部分收款 CNY（第三个币种），指定 85000 EUR，系统按 v1 汇率换算并记录 FX_GAIN_LOSS ==="
curl -s -X POST $BASE/payments -H 'Content-Type: application/json' -d "{
  \"external_txn_id\":\"TXN-0001\",\"contract_id\":$CID,
  \"payment_ccy\":\"CNY\",\"amount\":\"700000\",\"payment_date\":\"2026-03-20\",
  \"allocations\":[{\"invoice_id\":$IID,\"amount_invoice_ccy\":\"85000\"}]
}" >/dev/null
curl -s $BASE/invoices/$IID | python -c "import sys,json;d=json.load(sys.stdin);print('after partial -> status:',d['status'],'paid:',d['paid_amount'],'balance:',d['balance'])"

echo "=== 7) 重复提交同一流水号 -> 幂等，返回同一 payment（不会二次入账）==="
curl -s -X POST $BASE/payments -H 'Content-Type: application/json' -d "{
  \"external_txn_id\":\"TXN-0001\",\"contract_id\":$CID,
  \"payment_ccy\":\"CNY\",\"amount\":\"700000\",\"payment_date\":\"2026-03-20\",
  \"allocations\":[{\"invoice_id\":$IID,\"amount_invoice_ccy\":\"85000\"}]
}" | python -c "import sys,json;d=json.load(sys.stdin);print('idempotent payment_no:',d['payment_no'])"

echo "=== 8) 尾款 USD（FIFO 自动核销剩余 EUR，多 100 USD 计入 Unapplied Cash 2200）==="
BAL=$(curl -s $BASE/invoices/$IID | python -c "import sys,json;print(json.load(sys.stdin)['balance'])")
NEED=$(python -c "from decimal import Decimal as D;b=D('$BAL');print((b/D('0.92')).quantize(D('0.01')))")
FINAL=$(python -c "from decimal import Decimal as D;print((D('$NEED')+D('100')).quantize(D('0.01')))")
curl -s -X POST $BASE/payments -H 'Content-Type: application/json' -d "{
  \"external_txn_id\":\"TXN-0002\",\"contract_id\":$CID,
  \"payment_ccy\":\"USD\",\"amount\":\"$FINAL\",\"payment_date\":\"2026-04-05\",
  \"allocations\":[{\"invoice_id\":$IID}]
}" >/dev/null
curl -s $BASE/invoices/$IID | python -c "import sys,json;d=json.load(sys.stdin);print('after final -> status:',d['status'],'balance:',d['balance'])"

echo "=== 9) 试算平衡：功能币借=贷；包含 4900 FX_GAIN_LOSS 与 2200 Unapplied Cash ==="
curl -s "$BASE/trial-balance" | python -c "
import sys,json
rows=json.load(sys.stdin)
dr=sum(D(r['debit']) for r in rows if (D:=__import__('decimal').Decimal))
cr=sum(D(r['credit']) for r in rows)
print(f'functional dr={dr} cr={cr} balanced={dr==cr}')
for r in rows: print(' ',r['account_code'],r['account_name'],'dr',r['debit'],'cr',r['credit'])
"

echo "=== 10) 应收账龄：该发票已结清，账龄总额应为 0 ==="
curl -s "$BASE/aging?as_of=2026-04-15&currency=USD" | python -c "import sys,json;print('aging total:',json.load(sys.stdin)['total_outstanding'])"

echo "=== 11) 尝试作废已结清发票 -> 必须 400（已收款发票不能直接作废，只能退款或冲销）==="
curl -s -o /dev/null -w "void SETTLED status=%{http_code} (期望 400)\n" -X POST $BASE/invoices/$IID/void
```

上面的纯文本版本：仓库根目录下提供 [smoke.py](file:///Users/huangding/Documents/GSB%203/0724/service-export-settlement-ledger-GSB-0724-Squirtle/smoke.py)，
在服务启动后直接 `python smoke.py` 即可得到完整的 JSON 输出。

也可单独演示**退款/冲销**流程：

```bash
# 退款：把 TXN-0002 的 USD 付款退 5000 USD（按原分摊比例回拨 AR）
curl -s -X POST $BASE/refunds -H 'Content-Type: application/json' -d '{
  "payment_id": <PAYMENT_ID>, "amount":"5000", "refund_date":"2026-04-20", "reason":"customer dispute"
}'

# 冲销：把某发票剩余未收金额全部转为坏账（Dr Bad Debt 4300 / Cr AR 1100）
curl -s -X POST $BASE/reversals -H 'Content-Type: application/json' -d '{
  "invoice_id": <INVOICE_ID>, "amount":"300", "reversal_date":"2026-05-01", "reason":"customer insolvent"
}'
```

---

## 4. API 一览

所有接口前缀 `/api/v1`，请求/响应均为 JSON。Schema 定义在 [schemas/__init__.py](file:///Users/huangding/Documents/GSB%203/0724/service-export-settlement-ledger-GSB-0724-Squirtle/app/schemas/__init__.py)。

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/fx/versions` | 维护一个汇率版本（多条 from→to 即期汇率，生效日） |
| GET  | `/fx/versions` | 列出汇率版本 |
| GET  | `/fx/rate?from=USD&to=EUR&date=2026-03-10` | 按业务日期查询生效汇率与所用版本 |
| POST | `/contracts` | 创建合同（含里程碑） |
| GET  | `/contracts` / `/contracts/{id}` | 列表/详情 |
| PATCH| `/contracts/{id}` | 更新合同状态等 |
| POST | `/contracts/{id}/milestones` | 追加里程碑 |
| POST | `/contracts/milestones/{id}/complete` | 完成里程碑 |
| POST | `/tiered-discounts` | 维护阶梯折扣表（边际/超额累进） |
| POST | `/billing/contracts/{id}/charges` | 录入计费行，服务端按 `compute_line_amounts` 计算折扣/罚款/净额 |
| GET  | `/billing/charges?contract_id=&uninvoiced_only=true` | 查询可开票计费行 |
| POST | `/invoices` | 按多条计费行开票（可指定发票币种，逐行换汇+舍入+舍入差科目） |
| POST | `/invoices/{id}/issue` | 开具发票（DRAFT→ISSUED，生成发票分录） |
| POST | `/invoices/{id}/void` | 作废（DRAFT 直接作废；ISSUED 未收款写红字分录；PARTIAL/SETTLED 拒绝） |
| GET  | `/invoices` / `/invoices/{id}` | 列表/详情（含 `paid_amount` 与 `balance`，由分录实时汇总） |
| POST | `/payments` | 收款（幂等；可指定分摊或留空 FIFO 自动核销；支持多币种与多收暂挂） |
| GET  | `/payments` / `/payments/{id}` | 列表/详情 |
| POST | `/refunds` | 退款（按原分摊比例回拨；生成 Dr AR / Cr Cash 分录） |
| POST | `/reversals` | 冲销坏账（Dr Bad Debt / Cr AR，按开票时历史汇率） |
| GET  | `/trial-balance?as_of=YYYY-MM-DD` | 试算平衡（按科目汇总功能币借/贷/余额，借合计=贷合计） |
| GET  | `/journal-entries?event_type=&contract_id=` | 分录流水查询（审计追溯） |
| GET  | `/aging?as_of=&currency=&contract_id=` | 应收账龄（current / 1-30 / 31-60 / 61-90 / >90，按报告币种换算） |

金额字段在 JSON 中以**字符串**传输以避免浮点精度问题，服务端解析为 `Decimal`。

---

## 5. 自动化测试

```bash
# 单元 + 集成测试共 41 项；需要可连接的 PostgreSQL
# （若已用 docker compose 启动 db，可直接跑：）
pytest -v
```

覆盖范围（[tests/](file:///Users/huangding/Documents/GSB%203/0724/service-export-settlement-ledger-GSB-0724-Squirtle/tests)）：

| 用例文件 | 覆盖点 |
|---------|--------|
| [test_pure.py](file:///Users/huangding/Documents/GSB%203/0724/service-export-settlement-ledger-GSB-0724-Squirtle/tests/test_pure.py) | `to_decimal` 拒绝 float、JPY 0 位小数、**先折扣后罚款**、阶梯折扣边际、逐行舍入差、安全运算拒绝 float |
| [test_fx.py](file:///Users/huangding/Documents/GSB%203/0724/service-export-settlement-ledger-GSB-0724-Squirtle/tests/test_fx.py) | 按业务日期选 v1/v2、反向与三角套算、发票记录 `fx_version_used` |
| [test_invoice_lifecycle.py](file:///Users/huangding/Documents/GSB%203/0724/service-export-settlement-ledger-GSB-0724-Squirtle/tests/test_invoice_lifecycle.py) | 状态机、已收款不能直接作废、DRAFT 作废释放计费行、ISSUED 作废写红字（不删）、非法转移、同一计费行不能二次开票、**逐行舍入差入 4999** |
| [test_payment.py](file:///Users/huangding/Documents/GSB%203/0724/service-export-settlement-ledger-GSB-0724-Squirtle/tests/test_payment.py) | 部分→结清、`external_txn_id` 幂等、跨币种记 `fx_version_used` 并出现 4900、FIFO 多发票分摊、多收→2200、超未收金额拒绝 |
| [test_concurrency.py](file:///Users/huangding/Documents/GSB%203/0724/service-export-settlement-ledger-GSB-0724-Squirtle/tests/test_concurrency.py) | 两线程并发核销同一张发票，付讫金额恒等于未收金额；并发 FIFO 不会超额 |
| [test_refund.py](file:///Users/huangding/Documents/GSB%203/0724/service-export-settlement-ledger-GSB-0724-Squirtle/tests/test_refund.py) | 退款回开 AR、超额拒绝、退款分录本币/功能币均平衡 |
| [test_reversal.py](file:///Users/huangding/Documents/GSB%203/0724/service-export-settlement-ledger-GSB-0724-Squirtle/tests/test_reversal.py) | 冲销清未收→坏账、超额拒绝、冲销净额借贷相等、跨币种冲销使用**开票时**历史汇率 |
| [test_ledger.py](file:///Users/huangding/Documents/GSB%203/0724/service-export-settlement-ledger-GSB-0724-Squirtle/tests/test_ledger.py) | 多币种分录功能币必平衡、余额由分录汇总、试算平衡借=贷 |
| [test_aging.py](file:///Users/huangding/Documents/GSB%203/0724/service-export-settlement-ledger-GSB-0724-Squirtle/tests/test_aging.py) | 账龄按到期日分桶、排除已结清/草稿、跨币种按 as_of 汇率换算 |
| [test_contract.py](file:///Users/huangding/Documents/GSB%203/0724/service-export-settlement-ledger-GSB-0724-Squirtle/tests/test_contract.py) | 合同与里程碑 CRUD、里程碑完成 |

预期输出：`41 passed`。

---

## 6. 目录结构

```
app/
  config.py            # Settings（DATABASE_URL / AUTO_MIGRATE / SEED_ON_START）
  constants.py         # 枚举与科目表
  decimal_utils.py     # 定点十进制 + 禁浮点 + 逐行舍入
  database.py          # SQLAlchemy engine / session_scope / get_db
  models.py            # 全部 ORM 模型
  seed.py              # 种子汇率 v1/v2 与 STD_VOLUME 阶梯折扣
  api.py               # FastAPI 路由
  main.py              # FastAPI 入口 + lifespan（自动迁移/种子）
  schemas/             # Pydantic v2 schemas
  services/
    fx_service.py      # 汇率版本选择、反向/三角换算、历史汇率
    billing_service.py # compute_line_amounts：折扣→罚款→净额
    ledger_service.py  # create_entry 校验平衡、invoice_outstanding/trial_balance
    invoice_service.py # 开票/作废/状态由分录重算
    payment_service.py # 幂等 + FOR UPDATE + FIFO + FX 轧差
    refund_service.py  # 按原分摊比例回拨
    reversal_service.py# 坏账冲销（历史汇率）
    aging_service.py   # 应收账龄
    contract_service.py
    numbering.py
alembic/               # 数据库迁移
tests/                 # pytest 套件（41 项）
docker-compose.yml
Dockerfile
smoke.py               # 端到端验收脚本
```

---

## 7. 常见问题

- **Q: 为什么金额用字符串传递？** A: JSON number 本质上是 float，必然丢精度；
  服务端严格用 `Decimal` 解析字符串，遇到 float 直接拒绝。
- **Q: 作废 ISSUED 发票为什么库里还有两条分录？** A: 设计要求分录不可删除；
  作废是再写一条红字（反向）分录把 AR/收入对冲，保留完整审计轨迹。
- **Q: 同一支付同时核销多张发票时如何避免死锁？** A: 始终按发票 id 升序加 `FOR UPDATE` 行锁，
  所有事务加锁顺序一致，避免交叉等待；`external_txn_id` 唯一索引在最外层提供幂等兜底。
- **Q: 跨币种收款时多出来的几分钱去哪了？** A: 收款币种换算回功能币时与按历史汇率折算的 AR
  之间的尾差，自动写入科目 `4900 FX_GAIN_LOSS`，保证整张分录功能币借=贷。
