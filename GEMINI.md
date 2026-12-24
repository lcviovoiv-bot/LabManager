# LabManager 开发指南与模型省额路由规范

> 本文件供 Gemini CLI 在会话启动时自动加载，用于统一技术约定并通过**模型分级调度**最大限度节省 Pro 额度与 Token 消耗。

---

## 1. 模型分级调度与省额策略（核心原则）

本项目默认启用 `model.name = "auto"` 与 `general.plan.modelRouting = true`（Plan Mode 用 Pro 规划，退出后切回 Flash 落地）。执行任务时按以下矩阵分配模型与子代理：

| 任务级别 | 适用场景 | 推荐模型 / 方式 | 成本与额度策略 |
|---|---|---|---|
| **L1 轻量检索与整理** | 查文档/代码、梳理目录、写注释、生成基础 Mock/种子数据、改文案/样式 | `gemini-2.5-flash` 或 `@codebase-explorer` | 严禁直接用 Pro 读整份 60KB 需求文档或全仓扫代码 |
| **L2 常规功能开发** | 标准 CRUD、Vue 3 / Element Plus / Vant 4 页面、Controller/Service/DTO、FastAPI 常规接口、单元测试、Dockerfile | `gemini-2.5-flash` 或 `@feature-implementer` / `@qa-doc-writer` | 占日常 70%+ 工作量，全部走 Flash |
| **L3 复杂架构与高风险逻辑** | 三态预算事务与防并发超支、多租户防越权拦截器、审批防自审/合并引擎、FEFO 软阻断扣减、Docker 宿主机指纹离线 License 验签与防时间回拨、疑难 Bug 根因定位 | `Plan Mode`（自动切 Pro）或 `@architect-reviewer`（`gemini-2.5-pro`） | 仅在设计/评审/关键算法阶段调用 Pro，方案定稿后交由 Flash 编码 |

### 日常省额操作规范
1. **目标任务驱动（`TASKS.md`）**：每次推进开发先查看 `TASKS.md`，按顺序认领下一个 `[ ]` 任务：
   - 标 `[Flash]` 的任务直接委派 `@feature-implementer` 或 `@qa-doc-writer`（Flash）；
   - 标 `[Pro]` 的任务先用 Plan Mode 或 `@architect-reviewer`（Pro）定方案，定稿后交 Flash 编码。
   - 每完成一项必须做语法/单测验证，并在 `TASKS.md` 中勾选 `[x]` 后再进入下一项，直至全项目建设完成。
2. **先规划、后编码**：复杂模块先按 `Shift+Tab` 或 `/plan` 进入 Plan Mode（Pro 出方案），确认后切回执行模式（自动回落 Flash 写代码）。
3. **隔离长上下文**：用 `@codebase-explorer` 查 `docs/LabManager-开发文档-V2.0.md` 的特定章节，只带回摘要，避免主会话上下文膨胀。
4. **及时压缩与清空**：单个子任务完成后执行 `/compress` 或 `/clear`；随时用 `/stats` 检查 Pro 与 Flash 调用占比。
5. **分批增量改动**：每次只聚焦 1 个任务项（如 `T1.1`），避免一次性要求生成跨前后端的超大变更。

---

## 2. 项目核心约束（摘自 V2.0，无需重复通读全文）

- **部署形态**：纯内网私有化部署（校园网 / VPN），**严禁依赖公网 API、微信小程序或公网域名**。
- **技术栈（V2.0 收敛版，标准档优先）**：
  - `apps/web/`（`@labmanager/web`）：Vue 3.5 + TypeScript + Vite + Element Plus（PC 端）
  - `apps/h5/`（`@labmanager/h5`）：Vue 3 + TypeScript + Vite + Vant 4（响应式 H5/PWA，原生拍照与扫码）
  - `packages/types/`、`packages/api/`：pnpm workspace 共享类型与请求层（统一鉴权、401 无感刷新、423 License 只读拦截、Blob 下载）
  - `backend/`：Python 3.11+ FastAPI 单体（SQLAlchemy 2.0 + Alembic 自动迁移 + pytest；MySQL 8.0 + Redis 7.x；内置数电票 PDF/OFD 解析、CAS 校验、二维码标签与对账工具）
  - `deploy/`：Docker Compose（标准档 + `--profile full` 增强档：MinIO / RabbitMQ / ES / ClamAV）、Nginx、kkFileView
- **功能范围（已落地）**：M1 工作台、M2 共享文件（水印预览/版本/回收站）、M3 成员/请假/离组清退、M4 课题/进展/交接、M5 三态经费与数电票报销、M6 采购分级比价与状态机、M7 仪器预约、M8 物料批次/二维码标签/软阻断与盘点核销、M9 成果与归档、M10 消息通知、M11 宿主机离线授权、M12 审批流配置/审计/租户管理。

### 不可违背的业务硬约束
1. **两级隔离（N:M）**：实例（License 边界）→ 课题组（数据隔离边界，通过 `X-Group-Id` + `sys_group_member` 强制校验）；超级管理员默认不可查看课题组业务数据。
2. **三态预算与不可变流水**：`可用余额 = budget_amount - frozen_amount - used_amount >= 0`，必须事务 + 乐观锁更新并同步追加 `budget_ledger`；报销发票号全局防重；退单/核减走红字冲正，原记录不可删改。
3. **耗材主档/批次分离与软阻断**：`material` + `stock_batch`（FEFO 扣减）；普通耗材在进展报告中库存不足时**不阻断提交**，扣至 0 并将差额记为 `PENDING_RECONCILE`；管控/危化品强制即时领用 + 审批 + 强阻断。
4. **统一审批流**：必须强制执行「严禁自审（自动升级）」与「同人节点自动合并」；审批流节点可通过 `PUT /api/v1/approval-flows/{bizType}` 配置（角色/金额分支）。
5. **离线授权（Docker）**：绝不读容器内虚拟 MAC，仅读宿主机只读挂载的硬件指纹（3 中 2 容错 + 7 天宽限期 + DB/宿主机双写防时间回拨）；到期只读，永久保留数据查看与全量导出。

---

## 3. 目录结构约定

```text
LabManager/
├── .gemini/              # Gemini CLI 模型路由配置与分级子代理
├── docs/                 # 需求与设计文档（V2.0 为唯一权威基准）
├── backend/              # Python FastAPI 单体服务（SQLAlchemy 2.0 + Alembic + pytest）
├── apps/
│   ├── web/              # PC 端前端（Vue 3 + Element Plus）
│   └── h5/               # 移动端 H5/PWA（Vue 3 + Vant 4）
├── packages/
│   ├── types/            # @labmanager/types 共享类型
│   └── api/              # @labmanager/api 请求层与拦截器
├── db/                   # MySQL 8.0 建表 DDL、迁移脚本与种子数据
├── deploy/               # Docker Compose、Nginx、离线指纹采集与备份脚本
├── .github/workflows/    # CI（MySQL 8.0 + Redis 7 + pytest + pnpm typecheck/build）
└── Makefile              # 快捷启动命令（含不同模型档位入口）
```

## 4. 代码与提交规范
- 统一响应格式：`{ code, message, data, timestamp }`，错误码遵循 V2.0 第 8.1 节（`0 / 40001 / 40101 / 40301 / 40901 / 40902 / 42301 / 50001`）。
- Git 提交使用 Conventional Commits（`feat:` / `fix:` / `docs:` / `refactor:` / `chore:`）。
- 禁止将真实 `.env`、私钥、License 文件、本地数据库数据提交到仓库。
