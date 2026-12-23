# LabManager 切片 1 复审报告（FastAPI 单体 + Monorepo + CI）

> 本地验证：`uv run --no-project pytest -v` **19/19 通过（3.92s）**，但直接 `uv run` / `pip install -e .` 触发打包报错；静态深度复审共检出 **7 项 P0（含 CI 必红与 2 处新增切片 2 必现 500）** 与 **12 项 P1**。

---

## 一、P0 阻断与高危项（推送前必须修复）

| 编号 | 模块 | 问题摘要 | 关键位置 |
|---|---|---|---|
| **P0-1** | License 签发 | **`sign-license.py` 与后端 `license_service.py` 完全不兼容**：顶层 `payloadJson` vs `payload`、载荷 `machineFactors/validUntil/instanceName` vs `hardwareFingerprint/expireAt/institutionName`、签名未 `sort_keys=True`，真实签发 `.lic` 100% 激活失败 | `deploy/scripts/sign-license.py:44-66`<br>`backend/app/services/license_service.py:80-145` |
| **P0-2** | License 安全 | **防时间回拨可被重传同一 `.lic` 一键洗白**：`upload_license()` 未校验高水位 `max(DB, heartbeat.json)`，且直接覆写 `heartbeat.json`，回拨时间重传原证即可恢复 `ACTIVE` | `backend/app/services/license_service.py:112-157, 210-223` |
| **P0-3** | 部署 / 初始化 | **首次部署仍无超管（死锁未闭环）**：`Dockerfile` 仅跑 `alembic upgrade head && uvicorn`，未调用 `seed.py`；`seed.py` 用 `os.getenv` 读不到 `.env`、生产也插演示组、漏播 `sys_permission`/`sys_role_permission`；`V1__seed_data.sql` 仍留 65 位非法密码占位符 | `backend/Dockerfile:19`<br>`backend/app/core/seed.py:25-51`<br>`db/seed/V1__seed_data.sql:30-31` |
| **P0-4** | License 安全 | **厂商公钥未内置且默认置于宿主机可写卷**：`./data/license/public.pem` 可被客户直接替换后自签永久授权；无公钥时激活全失败 | `backend/app/core/config.py:54-56, 82-88`<br>`deploy/docker-compose.yml:45` |
| **P0-5** | RBAC 权限 | **`GROUP_ADMIN` 可直接清退导师 `PI` 并踢下线**：`offboard_member` 仅禁止自清退，未禁止清退 `PI`（或同级管理员） | `backend/app/api/v1/members.py:51-89` |
| **P0-6** | CI / 打包 | **GitHub Actions 与 `uv` 必红两连击**：① `.github/workflows/ci.yml:70` 配置了 `cache: 'pnpm'` 但仓库无 `pnpm-lock.yaml`，setup 阶段直接失败；② `backend/pyproject.toml` 缺 `[tool.setuptools.packages.find]`（`include = ["app*"]`），`uv run` 报 `Multiple top-level packages discovered: ['app', 'alembic']` | `.github/workflows/ci.yml:70`<br>`backend/pyproject.toml` |
| **P0-7** | 新增切片 2 预警 | **工作区刚新增的 `finance` 代码存在 2 处必现 500**：① `backend/app/api/v1/finance.py:270` 调用未定义函数 `ok_response(data)`（应为 `ok(data)`）；② `invoice_parser.py:52` `import pdfplumber` 但 `requirements.txt` 未安装 `pdfplumber` | `backend/app/api/v1/finance.py:270`<br>`backend/app/utils/invoice_parser.py:52`<br>`backend/requirements.txt` |

---

## 二、P1 高风险与联调阻断项（12 项）

1. **Vite 开发代理仍指向旧 Java 端口 `8080`**（应为 FastAPI `8000`）：`apps/web/vite.config.ts:10`、`apps/h5/vite.config.ts:11`。
2. **`AdminLicenseView.vue` 字段错位**：读 `instanceName`/`validUntil`/`daysRemaining`，后端返回 `institution_name`/`expire_at` 且无 `daysRemaining`。
3. **`AppLayout.vue:44` 渲染 `(undefined)`**：切组下拉读 `g.roleName`，但后端只返回 `roleCode`。
4. **宿主机指纹 `"unknown"` 碰撞 + 缺硬件漂移 7 天宽限期 + 导入未拒过期证**：`init-host-fingerprint.sh` 采集失败回退 `"unknown"` 导致 2 项均未知的主机互相命中；`grace_started_at` 未接入。
5. **心跳文件固定 `heartbeat.tmp` 多线程竞态 500 + 未鉴权写请求先触发 License DB 写**：`license_service.py:72-80`、`deps.py:144-159`。
6. **`config.py` Fail-Fast 绕过 & Access TTL 不符**：无密码 `REDIS_URL` 与弱口令 DB URL 放行；`JWT_ACCESS_TTL_SECONDS=7200` 与文档 30 分钟（`1800`）不符。
7. **JWT/Refresh 缺陷**：`/logout` 未校验 `refreshToken` 归属当前用户（可踢他人）；`/refresh` 非原子判重（并发重放双花）；仅存黑名单无白名单（Redis 重启复活）。
8. **停用课题组（`status=0`）仍可读写 + 非数字 `group_id` 路径触发 500 + 成员导出缺角色限制**：`deps.py:108-120`、`members.py:92-96`。
9. **Alembic `0002` 与 MySQL 8.0 隐患**：新建文件表主键为 `INT` 而外键为 `BIGINT`（MySQL 8.0 加外键报 `ERROR 3780`）；预算 `CHECK` 漏 `frozen_amount + used_amount <= budget_amount`；`stock_batch`/`instrument` 跨组唯一索引未修；`alembic/env.py` `target_metadata=None`。
10. **全局异常处理缺口 & 生产宽泛 CORS**：未统一拦截 `RequestValidationError` / `Exception`，`allow_origins=["*"]` + `allow_credentials=True`。
11. **License 配额（`max_groups`/`max_users`/`modules`）无强制校验**。
12. **测试套件 5 类“假绿灯”**：绕过 `seed.py` 与 `sign-license.py`、未测重传 `.lic` 洗白回拨、未测 `alembic downgrade` 与 MySQL `CHECK`、未测 `GROUP_ADMIN` 清退 `PI` 及 PDF 解析。

---

## 三、卫生项
- `backend/uv.lock` 为未跟踪文件（CI/Dockerfile 用 `requirements.txt`），建议删除或明确策略；`.gemini/` 仍在暂存区，推送前请确认是否保留。
