# LabManager V2.0 — 垂直切片交付任务清单（Vertical Slice Tracker）

> 本清单按**“可验证反馈闭环 + 垂直切片”**策略跟踪 `docs/LabManager-开发文档-V2.0.md` 的落地进度。
> 架构收敛为 **Python 3.11+ FastAPI 单体 + SQLAlchemy 2.0 + Alembic + pytest** 与 **pnpm Workspace 前端 Monorepo（PC Web + Mobile H5）**。
> 每条切片必须完成 **DB 迁移 → 后端 API → pytest 并发/边界集成测试绿灯 → 前端对接** 后再推进下一片。

---

## 里程碑总览

| 阶段 | 目标范围 | 状态 |
|---|---|---|
| **底座与 P0 加固** | FastAPI 单体骨架、Alembic 36 表迁移、pnpm Monorepo、GitHub Actions CI（MySQL 8 + Redis 7）、P0 部署与安全修复 | 🟢 已完成 |
| **切片 1：安全与授权底座** | Fail-Fast 配置、JWT Access+Refresh/离组秒级踢下线、多租户防 IDOR/超管隔离、离线 RSA-2048 License（3中2/防回拨/7天宽限/423 只读） | 🟢 已完成（19/19 pytest 绿灯） |
| **切片 2：经费与报销闭环** | 三态预算乐观锁并发扣减、数电票 PDF/OFD 解析、发票号全局防重、红字全额/差额冲正、影子账对账导出 | 🟢 已完成（24/24 pytest 绿灯） |
| **切片 3：耗材与课题闭环** | 物料/批次 FEFO 跨批次扣减（普通软阻断 / 管控强阻断+审批）、进展报告联动、离组 4 项清退 Checklist | 🟢 已完成 |
| **切片 4：二期扩展闭环** | 仪器跨组防冲突预约、共享文件 kkFileView 水印预览、科研成果 DOI/专利号查重与导出 | 🟢 已完成 |
| **S0–S3 全栈审计加固** | 18 套后端回归测试（SQLite + Live MySQL 8.0 + Redis 7）、PC/H5 主题与权限收口、容器非 root 与运维脚本加固 | 🟢 已完成 |

---

## 底座工程与 P0 缺陷修复（已完成）

- [x] **F0.1** 后端收敛为 **Python FastAPI 单体**（移除旧 Java `backend/` 与独立 `ocr-service/`，将 `cas_validator` / `invoice_parser` / `label_generator` / `reconcile_matcher` 迁入 `backend/app/utils/`）
- [x] **F0.2** 引入 **Alembic 数据库版本迁移**：`0001_v1_init_33_tables.py`（完整执行 V1 33 张表）+ `0002_v2_schema_hardening.py`（补齐 `file_folder`/`file_object`/`file_version`、`token_version`、`freeze_released`、`reversed_amount` 及 `budget_item` 非负 CHECK，共 36 张表）
- [x] **F0.3** 前端收敛为 **pnpm Monorepo**：抽离 `packages/types` 与 `packages/api`（统一 `X-Group-Id`、401 Refresh 队列、423 `42301` License 只读钩子、鉴权 Blob 下载 `downloadWithAuth`），迁移 `apps/web` 与 `apps/h5`
- [x] **F0.4** 修复 P0 前端导出 401：将 `apps/web` 全部 4 处 `window.open(...)` 替换为 `downloadWithAuth(...)`；补齐 `apps/h5` 登录页、课题组切换、423 横幅与审批操作
- [x] **F0.5** 修复 P0 部署与安全项：移除失效的 MySQL `initdb.d` 子目录挂载；`docker-compose.yml` 全量改用 `${VAR:?...}` Fail-Fast 校验；`nginx.conf` 提供 HTTP→HTTPS 301 + 443 TLS 1.2/1.3 模板与 `init-self-signed-ca.sh`；加固 `init-host-fingerprint.sh`（Linux/macOS 兼容 + 原子写）与 `backup.sh`（加载 `.env` + 同步备份 License 心跳）；新增 `make doctor`
- [x] **F0.6** 配置 `.github/workflows/ci.yml`（真实 MySQL 8.0 + Redis 7 服务容器跑 Alembic + pytest，以及 pnpm Monorepo `typecheck` + `build`）并同步更新 `docs/LabManager-开发文档-V2.0.md`

---

## 切片 1：安全与授权底座（已完成 · pytest 19/19 通过）

- [x] **S1.1** Fail-Fast 配置校验（弱 `JWT_SECRET` / 短密钥 / 缺失配置直接拒绝启动）
- [x] **S1.2** 登录、JWT Access（30min）+ Redis Refresh（7d）轮换、登出、离组/禁用秒级踢下线（`token_version` + Redis 吊销）
- [x] **S1.3** 多租户 `X-Group-Id` 拦截器（防水平越权 IDOR、强制隔离超管访问组内业务数据、RBAC 角色校验）
- [x] **S1.4** 离线 RSA-2048 License 引擎（宿主机 3 中 2 指纹校验、防时间回拨双写心跳、7 天宽限期、过期/未激活 423 `42301` 写拦截且永久保留 GET/导出）
- [x] **S1.5** 切片 1 自动化测试套件（`test_01` ~ `test_06`，含 19 个端到端/边界用例，本地与 CI 均支持）

---

## 切片 2：经费与报销闭环（已完成 · pytest 24/24 通过）

- [x] **S2.1** 经费建档、预算科目 CRUD 与三态预算乐观锁引擎（`budget_amount` / `frozen_amount` / `used_amount` + 不可变 `budget_ledger`）
- [x] **S2.2** 数电票 PDF/OFD 解析（含 20MB 上限保护）与实例内发票号全局防重提交
- [x] **S2.3** 报销审批核销（严禁自审 + 原子防采购冻结重复释放）、红字全额/差额冲正（差额冲正锁定发票号防重报）、月度影子账 CSV 导出与学校财务对账匹配
- [x] **S2.4** 并发/边界集成测试：10 线程并发预算乐观锁防超支 + 8 线程跨组重复发票并发提交防重 + 冲正不超额与 P0 防双释放验证

---

## 切片 3：耗材与课题闭环（已完成）

- [x] **S3.1** 物料主档 + 批次台账 CRUD、二维码标签 SVG 导出与 FEFO 跨批次扣减引擎（普通耗材软阻断 `PENDING_RECONCILE` / 管控试剂审批 + 强阻断）
- [x] **S3.2** 课题状态机、实验数据 SHA-256 锁定、周期进展报告联动 FEFO 扣减与三方课题交接
- [x] **S3.3** 成员离组 4 项阻断 Checklist 核查与自动吊销令牌
- [x] **S3.4** 并发/边界集成测试：FEFO 跨批次扣减 + 软/强阻断 + 离组阻断与清零放行

---

## 切片 4：二期扩展闭环（已完成）

- [x] **S4.1** 采购分级比价（≥¥5,000 强制 3 家报价）与审批冻结预算联动
- [x] **S4.2** 仪器跨组共享（`GROUP`/`INSTANCE`）与事务防时段冲突预约 + 空闲时段推荐
- [x] **S4.3** 共享文件目录/版本/回收站 + MinIO/本地预签名下载 + kkFileView 动态水印预览
- [x] **S4.4** 科研成果 DOI/专利号查重与标准报奖清单导出
- [x] **S4.5** 并发/边界集成测试：仪器并发抢约防重叠 + 成果查重 + S0/S1/S2/S3 全量安全与回归测试（`test_01` ~ `test_18`）
