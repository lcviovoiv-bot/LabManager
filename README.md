# LabManager — 课题组科研管理系统 V2.0

面向高校课题组的科研全流程管理平台（纯内网私有化部署），开发依据为 [`docs/LabManager-开发文档-V2.0.md`](docs/LabManager-开发文档-V2.0.md)。

## 技术架构（Option B 收敛版）

- **后端单体**：Python 3.11+ **FastAPI** + SQLAlchemy 2.0 + **Alembic**（自动版本迁移，覆盖 36 张表）+ **pytest**，内置数电票 PDF/OFD 解析、CAS 校验、二维码标签与对账工具。
- **前端 Monorepo**：**pnpm workspace**，共享 `@labmanager/types` 与 `@labmanager/api`（统一鉴权、401 无感刷新、423 License 只读拦截、`downloadWithAuth` Blob 导出），服务 PC 端（`apps/web`，Vue 3 + Element Plus）与移动端 H5/PWA（`apps/h5`，Vue 3 + Vant 4）。
- **基础设施**：MySQL 8.0 + Redis 7.x + kkFileView + Nginx（内置 HTTP→HTTPS 301 与内网私有 CA 模板）；MinIO 为 `--profile full` 可选增强组件，标准档默认使用本地文件卷 `./data/files`。
- **权限与流程**：实例超管 / PI / 课题组管理员 / 财务管理员 / 成员五角色权限矩阵（`require_permission` 查表 + 静态兜底）；统一审批流引擎（`approval_flow / approval_instance / approval_task`，支持多级节点、按金额分支、严禁自审与同人合并）；采购状态机 `APPROVED→ORDERED→ARRIVED→ACCEPTED→CLOSED` 与三态预算联动。

## 目录结构

```text
LabManager/
├── backend/              # FastAPI 单体服务 + Alembic 迁移 + pytest 测试套件
│   ├── alembic/          # 0001 V1 33表 + 0002 V2 加固表与约束 + 0003 审查修复（幂等键/审批流/权限/规范化列）
│   ├── app/              # core / models / services / api / utils
│   └── tests/            # 切片自动化集成与边界测试
├── packages/             # 前端共享包（pnpm workspace）
│   ├── types/            # @labmanager/types 公共类型定义
│   └── api/              # @labmanager/api 拦截器、423 钩子、鉴权 Blob 下载
├── apps/
│   ├── web/              # PC 端前端（Vue 3 + Element Plus）
│   └── h5/               # 移动端 H5 / PWA（Vue 3 + Vant 4）
├── db/
│   ├── migrations/       # MySQL 8.0 基准 DDL（供 Alembic 0001 加载）
│   └── seed/             # 初始化字典与测试种子数据
├── deploy/
│   ├── docker-compose.yml # Fail-Fast 环境变量校验，标准档 + full 增强档
│   ├── nginx/            # 内网 HTTPS 443 反向代理配置
│   ├── scripts/          # init-host-fingerprint.sh / init-self-signed-ca.sh / backup.sh / doctor.sh / export-offline-bundle.sh
│   └── .env.example      # 必填安全配置模板（无弱默认密码）
├── docs/                 # V2.0 开发文档与运维手册
├── .github/workflows/    # CI（MySQL 8.0 + Redis 7 + pytest + pnpm build）
├── TASKS.md              # 垂直切片交付进度跟踪
└── Makefile              # doctor / test / migrate / fe-build 快捷命令
```

## 快速开始与自检

```bash
# 1. 环境与安全配置一键自检
make doctor

# 2. 生成内网自签 CA 证书与宿主机硬件指纹（部署前执行一次）
bash deploy/scripts/init-self-signed-ca.sh labmanager.local ./deploy/certs
bash deploy/scripts/init-host-fingerprint.sh ./deploy/data/host-fingerprint.json

# 3. 后端迁移与 pytest 测试
make migrate
make test

# 4. 前端 Monorepo 构建
make fe-build
```
