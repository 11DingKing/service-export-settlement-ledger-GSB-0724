# Service Export Settlement Ledger (GSB-0724)

面向海外客户交付包含设备、软件许可、培训、运维和本地化的整体服务合同的结算后端系统。

## 技术栈

- Python 3.12
- FastAPI
- PostgreSQL 16
- SQLAlchemy 2.0 (异步/同步混合)
- Alembic (数据库迁移)
- Docker Compose
- pytest (自动化测试)

## 核心特性

### 金额处理
- **定点十进制 (Decimal)**: 所有金额使用 `Decimal(20,6)`，禁止浮点运算
- **逐行舍入再汇总**: 每行先舍入到 6 位小数，再汇总，舍入差额单独记录
- **多币种**: 合同币种、发票币种、收款币种可不同，按业务日期选择已维护的汇率并记录版本号

### 合同与里程碑
- 支持合同包含多种服务项目（设备、软件许可、培训、运维、本地化）
- 多履约里程碑，支持预付款和分批开票
- 按量计费（Usage-based billing）
- 阶梯折扣 (Tiered discount)
- SLA 罚款规则

### 发票状态流转
```
草稿(draft) → 已开具(issued) → 部分收款(partial_paid) → 已结清(settled)
    ↓
 已作废(voided)
```
- 已收款发票不能直接作废，只能退款或冲销

### 支付与核销
- 外部支付流水号唯一约束，重复提交只入账一次（幂等）
- 并发核销同一发票使用 `SELECT FOR UPDATE` 行锁，确保不超过未收金额
- 支持部分开票、分批收款、退款、冲销（净额核销）

### 复式记账
- 每次开票、收款、退款、冲销均生成不可删除的借贷分录
- 分录必须平衡（借方合计 = 贷方合计）
- 余额由分录汇总计算，而非直接修改
- 试算平衡表 (Trial Balance) API
- 应收账龄分析 (AR Aging) API

---

## 一键启动

```bash
docker compose up --build
```

启动后:
- API 服务: http://localhost:8000
- API 文档 (Swagger): http://localhost:8000/docs
- API 文档 (ReDoc): http://localhost:8000/redoc
- PostgreSQL: localhost:5432 (user: settlement, pass: settlement, db: settlement)

系统自动执行:
1. 数据库迁移 (alembic upgrade head)
2. 种子数据 (汇率初始数据)
3. 启动 FastAPI 服务

---

## 本地开发（非 Docker）

```bash
# 1. 创建虚拟环境
python3.12 -m venv .venv
source .venv/bin/activate

# 2. 安装依赖
pip install -r requirements.txt

# 3. 确保 PostgreSQL 运行并创建数据库
createdb settlement

# 4. 设置环境变量
export DATABASE_URL="postgresql+psycopg://settlement:settlement@localhost:5432/settlement"
export DATABASE_URL_SYNC="postgresql+psycopg2://settlement:settlement@localhost:5432/settlement"

# 5. 运行迁移
alembic upgrade head

# 6. 种子数据
python -m scripts.seed

# 7. 启动服务
uvicorn app.main:app --reload --port 8000
```

---

## 自动化测试

```bash
# 创建测试数据库
createdb settlement_test

# 运行所有测试
pytest tests/ -v

# 运行特定测试
pytest tests/test_decimal.py -v
pytest tests/test_e2e.py -v
pytest tests/test_concurrency.py -v

# 覆盖率
pytest tests/ --cov=app --cov-report=term-missing
```

测试覆盖范围:
| 测试文件 | 覆盖内容 |
|---------|---------|
| `test_decimal.py` | 定点十进制、浮点禁止、舍入规则、百分比 |
| `test_discounts_penalties.py` | 阶梯折扣、SLA罚款（百分比/固定/每单位）、折扣罚款顺序 |
| `test_exchange_rates.py` | 汇率查找、版本管理、反向汇率、日期选择 |
| `test_rounding.py` | 逐行舍入再汇总、舍入差额、FX转换舍入 |
| `test_payments.py` | 全额/部分支付、多币种支付、退款、冲销、状态机 |
| `test_concurrency.py` | 并发核销不超收、重复支付幂等 |
| `test_e2e.py` | 从签约到结清完整生命周期 |
| `test_api.py` | HTTP API 层集成测试 |

---

## 从签约到结清的验收脚本

以下脚本展示完整的业务流程，可通过 `curl` 或 Swagger UI 执行:

```bash
BASE_URL="http://localhost:8000"

# ========================================
# 1. 创建合同（含设备、软件许可、培训、运维、本地化）
# ========================================
curl -X POST $BASE_URL/api/contracts \
  -H "Content-Type: application/json" \
  -d '{
    "contract_number": "CTR-2026-ACME-001",
    "customer_name": "Acme Global Services Ltd",
    "contract_date": "2026-01-15",
    "currency": "USD",
    "line_items": [
      {"line_type": "equipment", "description": "Network Equipment Package", "unit_price": "120000", "quantity": "1"},
      {"line_type": "software_license", "description": "Annual Platform License", "unit_price": "25000", "quantity": "2"},
      {"line_type": "training", "description": "Team Training (5 days)", "unit_price": "3000", "quantity": "5"},
      {"line_type": "operations", "description": "12-month Ops Support", "unit_price": "8000", "quantity": "12"},
      {"line_type": "localization", "description": "Localization Package", "unit_price": "15000", "quantity": "1"}
    ],
    "milestones": [
      {"name": "Equipment Delivery", "due_date": "2026-03-01", "amount": "120000", "billing_percentage": "40"},
      {"name": "Go-Live", "due_date": "2026-06-01", "amount": "106000", "billing_percentage": "35"},
      {"name": "Final Acceptance", "due_date": "2026-12-01", "amount": "55000", "billing_percentage": "25"}
    ],
    "discount_tiers": [
      {"lower_bound": "0", "upper_bound": "100000", "discount_percentage": "0"},
      {"lower_bound": "100000", "upper_bound": "200000", "discount_percentage": "3"},
      {"lower_bound": "200000", "upper_bound": null, "discount_percentage": "5"}
    ],
    "sla_penalty_rules": [
      {"metric_name": "uptime_percent", "threshold": "99.5", "penalty_type": "percentage", "penalty_value": "2"}
    ]
  }'

# ========================================
# 2. 激活合同
# ========================================
curl -X POST $BASE_URL/api/contracts/1/activate

# ========================================
# 3. 维护汇率（已通过种子数据初始化）
# USD→CNY=7.24, USD→EUR=0.92 等
# ========================================
curl "$BASE_URL/api/exchange-rates/lookup?from_currency=USD&to_currency=CNY&business_date=2026-03-20"

# ========================================
# 4. 里程碑达成 + 开票（里程碑1: 设备交付）
# ========================================
curl -X POST $BASE_URL/api/milestones/1/achieve \
  -H "Content-Type: application/json" \
  -d '{"achieved_date": "2026-02-28"}'

curl -X POST $BASE_URL/api/invoices/from-milestones \
  -H "Content-Type: application/json" \
  -d '{
    "milestone_ids": [1],
    "invoice_date": "2026-03-05",
    "due_date": "2026-04-05",
    "currency": "USD"
  }'

# 开具发票（从草稿到已开具，生成会计分录）
curl -X POST $BASE_URL/api/invoices/1/issue

# ========================================
# 5. 里程碑2 开票（欧元发票 - 多币种）
# ========================================
curl -X POST $BASE_URL/api/milestones/2/achieve \
  -H "Content-Type: application/json" \
  -d '{"achieved_date": "2026-05-28"}'

curl -X POST $BASE_URL/api/invoices/from-milestones \
  -H "Content-Type: application/json" \
  -d '{
    "milestone_ids": [2],
    "invoice_date": "2026-06-05",
    "due_date": "2026-07-05",
    "currency": "EUR"
  }'
curl -X POST $BASE_URL/api/invoices/2/issue

# ========================================
# 6. 记录按量计费（API 超量使用）
# ========================================
curl -X POST $BASE_URL/api/contracts/1/usage \
  -H "Content-Type: application/json" \
  -d '{
    "description": "Additional API calls (overage Q1)",
    "quantity": "50000",
    "unit_price": "0.01",
    "usage_date": "2026-03-31"
  }'

# ========================================
# 7. 里程碑1收款（美元支付）
# ========================================
curl -X POST $BASE_URL/api/payments \
  -H "Content-Type: application/json" \
  -d '{
    "external_transaction_id": "BANK-TXN-20260401-001",
    "contract_id": 1,
    "payment_date": "2026-04-01",
    "currency": "USD",
    "amount": "120000",
    "payer": "Acme Global Services Ltd",
    "invoice_ids": [1]
  }'

# ========================================
# 8. 里程碑2部分收款（人民币支付欧元发票）
# ========================================
curl -X POST $BASE_URL/api/payments \
  -H "Content-Type: application/json" \
  -d '{
    "external_transaction_id": "BANK-TXN-20260710-002",
    "contract_id": 1,
    "payment_date": "2026-07-10",
    "currency": "CNY",
    "amount": "500000",
    "payer": "Acme Global Services Ltd",
    "invoice_ids": [2]
  }'

# ========================================
# 9. 验证重复支付（幂等 - 应返回 409 Conflict）
# ========================================
curl -X POST $BASE_URL/api/payments \
  -H "Content-Type: application/json" \
  -d '{
    "external_transaction_id": "BANK-TXN-20260401-001",
    "contract_id": 1,
    "payment_date": "2026-04-02",
    "currency": "USD",
    "amount": "120000",
    "payer": "Acme Global Services Ltd",
    "invoice_ids": [1]
  }'

# ========================================
# 10. SLA罚款 - 里程碑3开票（正常运行时间未达标）
# ========================================
curl -X POST $BASE_URL/api/milestones/3/achieve \
  -H "Content-Type: application/json" \
  -d '{"achieved_date": "2026-11-28"}'

curl -X POST $BASE_URL/api/invoices/from-milestones \
  -H "Content-Type: application/json" \
  -d '{
    "milestone_ids": [3],
    "invoice_date": "2026-12-05",
    "due_date": "2027-01-05",
    "currency": "USD",
    "sla_metrics": {"uptime_percent": "99.0"}
  }'
curl -X POST $BASE_URL/api/invoices/3/issue

# ========================================
# 11. 退款（SLA信用）
# ========================================
curl -X POST $BASE_URL/api/refunds \
  -H "Content-Type: application/json" \
  -d '{
    "invoice_id": 1,
    "refund_date": "2026-12-15",
    "amount": "5000",
    "currency": "USD",
    "reason": "SLA credit for Q3 downtime"
  }'

# ========================================
# 12. 冲销（争议金额净额核销）
# ========================================
curl -X POST $BASE_URL/api/write-offs \
  -H "Content-Type: application/json" \
  -d '{
    "invoice_id": 3,
    "writeoff_date": "2027-03-01",
    "amount": "2000",
    "currency": "USD",
    "reason": "Negotiated settlement for disputed items"
  }'

# ========================================
# 13. 查看试算平衡表（验证所有分录平衡）
# ========================================
curl $BASE_URL/api/trial-balance

# ========================================
# 14. 查看应收账龄
# ========================================
curl "$BASE_URL/api/ar-aging?as_of=2026-12-31"
```

---

## API 端点

| 端点 | 方法 | 说明 |
|------|------|------|
| `/api/contracts` | POST | 创建合同 |
| `/api/contracts` | GET | 合同列表 |
| `/api/contracts/{id}` | GET | 合同详情 |
| `/api/contracts/{id}/activate` | POST | 激活合同 |
| `/api/contracts/{id}/usage` | POST | 记录按量计费 |
| `/api/milestones/{id}/achieve` | POST | 达成里程碑 |
| `/api/invoices/from-milestones` | POST | 按里程碑开票 |
| `/api/invoices/from-usage` | POST | 按量开票 |
| `/api/invoices/custom` | POST | 自定义开票 |
| `/api/invoices/{id}/issue` | POST | 开具发票 |
| `/api/invoices/{id}/void` | POST | 作废发票（仅草稿） |
| `/api/payments` | POST | 收款核销 |
| `/api/payments` | GET | 收款列表 |
| `/api/refunds` | POST | 退款 |
| `/api/write-offs` | POST | 冲销/坏账核销 |
| `/api/exchange-rates` | POST | 维护汇率 |
| `/api/exchange-rates/lookup` | GET | 查询汇率 |
| `/api/trial-balance` | GET | 试算平衡表 |
| `/api/ar-aging` | GET | 应收账龄分析 |

---

## 会计科目表

| 科目代码 | 科目名称 | 类型 |
|---------|---------|------|
| 1122 | Accounts Receivable - Trade | 资产 |
| 1123 | AR - Unapplied Cash | 资产 |
| 4001 | Cash and Bank | 资产 |
| 4200 | Exchange Gain/Loss | 损益 |
| 4300 | Rounding Difference | 损益 |
| 5001-5005 | Revenue (各服务线) | 收入 |
| 5100 | Discount Given | 收入抵减 |
| 5200 | SLA Penalty | 收入抵减 |
| 5301 | Refunds | 收入抵减 |
| 5400 | Bad Debt / Write-off | 费用 |

---

## 项目结构

```
├── app/
│   ├── main.py              # FastAPI 入口
│   ├── config.py            # 配置
│   ├── database.py          # 数据库连接
│   ├── models/              # SQLAlchemy 模型
│   │   ├── contract.py      # 合同、行项目、里程碑、用量、折扣、SLA规则
│   │   ├── exchange_rate.py # 汇率版本
│   │   ├── invoice.py       # 发票及行项目
│   │   ├── payment.py       # 支付及核销
│   │   ├── refund.py        # 退款
│   │   ├── writeoff.py      # 冲销
│   │   └── accounting.py    # 会计分录
│   ├── schemas/             # Pydantic 请求/响应模型
│   ├── services/            # 业务逻辑层
│   │   ├── decimal_utils.py # 定点十进制工具
│   │   ├── currency.py      # 汇率转换
│   │   ├── discount.py      # 阶梯折扣 & SLA罚款
│   │   ├── accounting.py    # 复式记账引擎
│   │   ├── contract_service.py
│   │   ├── invoice_service.py
│   │   ├── payment_service.py
│   │   └── aging_service.py
│   └── routers/             # API 路由
├── alembic/                 # 数据库迁移
├── scripts/                 # 种子数据、工具脚本
├── tests/                   # 自动化测试
├── docker-compose.yml
├── Dockerfile
└── requirements.txt
```
