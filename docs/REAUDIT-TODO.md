# LabManager Phase 1–3 回归复审与 CI 失败修复清单（给 geminiapp 交接）

> **复审基线**：`origin/main @ 715f39c`（含 `d59a4c6` 后端/部署加固 + `715f39c` 前端/主题升级）  
> **GitHub Actions CI**：[LabManager CI #51700324379](https://github.com/lcviovoiv-bot/LabManager/actions/runs/51700324379) — Frontend ✅ / Alembic MySQL ✅ / Bash Lint ✅ / SQLite Pytest ✅ / **Live MySQL Pytest ❌（72 passed, 1 failed）**  
> **结论**：当前为 **NO-GO**，请按以下优先级（`S0 阻断 → S1 高危 → S2 中危/前端收尾`）逐项修复，每修完一项在对应 `[ ]` 打勾并补齐回归测试。

---

## 一、已确认彻底关闭的项（无需重复修改）

- [x] **P0-1 离线 License 校验顺序与宽限期防无限重置**：`license_service.py:336-405` 已前置 `valid_from` / `expire_dt`、`drift_grace_end` 以 `expire_dt` 封顶、移除指纹恢复清零 `grace_started_at`。
- [x] **P0-2 主路径**：新增 `0004_p0_hardening.py`（`purchase_request.frozen_remaining`）、删除 `or target == "CLOSED"`、补齐 `budget_item_id` 过滤、手动 `/freeze` 写死 `MANUAL`。
- [x] **P0-6 ①**：`FilesView.vue:266-273` 已兼容 `row?.id ?? row?.fileId` 修复下载 422/404。
- [x] **P1-15 ①**：PC 与 H5 已将 `localStorage.clear()` 替换为 7 个 `lm_*` 白名单键逐项清理。
- [x] **P3-4**：`csv_safe.py:8-15` 已处理前导空白绕过公式注入。

---

## 二、S0 立即阻断项（CI 红灯 + 新引入 P0 安全/部署故障）

### [x] S0-1 [CI 失败 + N-6] MySQL `stock_usage.source` 超长报错（Error 1406）且管控试剂审批通过后重复记账
- **CI 失败用例**：`tests/test_09_slice3_stock_projects_offboard.py::test_slice3_fefo_cross_batch_soft_block_and_controlled_hard_block`
- **位置**：`backend/app/services/stock_service.py:382-394, 449-461, 642-668, 705-728`、`backend/app/api/v1/stock.py:173-178`
- **问题**：
  1. `approve_controlled_claim()` 传入 `source="APPROVED_CONTROLLED_CLAIM"`（**25 字符**），超过 MySQL `stock_usage.source` 列 `VARCHAR(24)` 限制，Live MySQL 报错 `DataError 1406`（SQLite 不校验长度故未暴露）。
  2. 申请时已插一条 `StockUsage(quantity=Q, usage_status="PENDING_APPROVAL")`，审批通过时把它改成 `APPROVED`（数量仍为 `Q`）又调用 `deduct_fefo` 新增一条 `DEDUCTED`（数量 `Q`），导致 `stock_usage` 表及导出 CSV 中用量翻倍。
  3. `GET /api/v1/stock-usages/pending-approval` 未对 `MEMBER` 按 `operator_id == ctx.user.user_id` 过滤，暴露全组危化品申领明细。
- **修复要求**：
  1. 将 `source` 值缩短为 `CONTROLLED_CLAIM`（16 字符 ≤ 24）或复用 `DIRECT_CLAIM`；
  2. 审批通过时直接复用原 `StockUsage` 行写入首个扣减批次并置为 `DEDUCTED`（跨多批时剩余批次拆分新建，原行更新为首批扣减量），消除双倍记账；
  3. `list_pending_controlled_claims` 对 `MEMBER` 仅返回本人记录。

### [x] S0-2 [N-1 + P0-5 + P1-5] `kkFileView` 预览鉴权存在三连缺陷（生产 401 瘫痪 + 双位数 ID 403 + Bearer 直通 SSRF）
- **位置**：`deploy/nginx/nginx.conf:55-73`、`backend/app/api/v1/files.py:84-132`、`backend/app/services/file_service.py:446-459, 488-496`
- **问题**：
  1. **静态资源全量 401**：`nginx.conf:64` 对整个 `/preview/` 启 `auth_request /_preview_auth`，`/preview/js/*`、`/preview/css/*`、`/preview/pdfjs/*` 无 `?url=` 参数必返 401，导致浏览器预览瘫痪。
  2. **双位数 `file_id`（10..99）必现 403**：`file_service.py:459` 用 `urlsafe_b64encode`，而 `files.py:111` 用标准 `b64decode` 导致含 `_`/`-` 时抛 `binascii.Error`。
  3. **Bearer 直通绕过 SSRF**：`files.py:96-98` 只要带任意登录态 `Authorization: Bearer` 就直接返回 204，跳过全部 URL/域名/Token 校验，学生可访问 `/preview/index`、`/preview/fileUpload`、`/preview/deleteFile` 或 SSRF。
  4. **`preview_token` 逃逸离组清退**：未写入/校验 `tv`（`token_version`）与用户启用/在组状态。
- **修复要求**：
  1. 删除 `files.py:96-98` 的 `credentials` 短路，统一使用 `urlsafe_b64decode` 并强制校验 `BACKEND_INTERNAL_URL` + 路径正则 + `verify_preview_token`；
  2. `nginx.conf` 显式封禁 `/preview/index`、`/preview/fileUpload`、`/preview/deleteFile`（`return 403;`），仅对动态预览入口（`onlinePreview` / `picturesPreview` / `getCorsFile`）启用 `auth_request`，放行纯静态前端资源；
  3. `preview_token` 写入 `tv`（`token_version`），验证时校验用户启用状态、当前 `token_version` 及在组活跃状态。

### [x] S0-3 [N-2 + P1-11] `Dockerfile` 非 root 用户导致 Linux 挂载卷无写权限 500 + PID 1 信号问题
- **位置**：`backend/Dockerfile:15-25`、`deploy/docker-compose.yml:36, 69-70, 146-188`
- **问题**：
  1. `adduser --system labmanager`（动态 UID ~101）无法写入 Linux Docker 自动以 `root:root 0755` 创建的宿主机 `./data/license` 和 `./data/files`，触发 `PermissionError` 500；
  2. `CMD ["sh", "-c", "... && uvicorn ..."]` 缺 `exec`，PID 1 无法传递 `SIGTERM`；
  3. `docker-compose.yml` 仍含 `:latest` 标签，且 `--profile full` 存在 MinIO 空口令、RabbitMQ `guest/guest`、ES `xpack.security.enabled: "false"`。
- **修复要求**：固定 UID/GID（如 `10001:10001`）并配套宿主机目录权限初始化（如 `init-permissions` 一次性服务或部署脚本 `chown 10001:10001`）；改用 `exec uvicorn`；锁定镜像版本号并加固 `--profile full` 口令/鉴权。

---

## 三、S1 高危缺陷（安全、权限、并发与账务一致性）

### [x] S1-1 [N-3 + P1-3 + P2-1] `auth.py` 刷新令牌键名写错（`"typ"` vs `"type"`）+ 限流绕过与永久锁死 DoS
- **位置**：`backend/app/api/v1/auth.py:34, 55, 68-72`、`backend/app/core/redis_client.py:113-116`
- **修复要求**：
  1. `auth.py:55` 将 `payload.get("typ") != "refresh"` 修正为 `payload.get("type") != "refresh"`；为 `LogoutRequest.refreshToken` 增加 `max_length=2048`；
  2. 登录查询与限流键统一 `body.username.strip().lower()`（防 MySQL 大小写不敏感 `2^N` 绕过）；
  3. `redis_client.py` 限流改用 Lua 脚本仅首次 `INCR == 1` 时设置 `EXPIRE`（防持续发包永久锁死 DoS）；仅在来源 IP 属于 `TRUSTED_PROXY_IPS` 时读取 `X-Real-IP`。

### [x] S1-2 [N-4 + P0-3 + P1-4] 审批流按 `biz_type` 隔离合法角色 + 跨组通知隔离 + 权限矩阵收敛
- **位置**：`backend/app/services/approval_service.py:26, 62, 125, 217-221`、`backend/app/api/v1/dashboard.py:53-97, 301-311`、`backend/app/api/v1/system.py:30-80`、`backend/app/api/v1/finance.py:149`、`backend/app/api/v1/projects.py:203-222`
- **修复要求**：
  1. `_ALLOWED_APPROVER_ROLES` 改为按 `biz_type` 映射：仅 `PURCHASE`/`REIMBURSEMENT` 含 `FINANCE_ADMIN`，其余（`LEAVE`/`RESERVATION`/`HANDOVER`/`STOCK_CLAIM`）仅限 `{"PI", "GROUP_ADMIN"}`；同步应用至 `dashboard.py:_dispatch_approval` 与 `sys_role_permission` 校验；
  2. `POST /purchases` 挂载 `require_permission("purchase:apply")`；补齐 `POST /project-handovers/{handover_id}/reject`；
  3. `system.py` `/notifications`、`/read`、`/read-all` 增加 `or_(Notification.group_id == ctx.group_id, Notification.group_id.is_(None))` 防止跨组泄露。

### [x] S1-3 [P1-1 + P1-2] 封堵跨组盲拉踢下线 + 超管改密组内审计可见
- **位置**：`backend/app/services/member_admin_service.py:249-259, 322-326, 379-384`
- **修复要求**：
  1. `add_member` 移除按纯整数 `userId` 跨组盲拉（要求 `username` + `realName` 双重匹配或邀请确认），防全实例枚举与两步离组踢下线他组 PI；
  2. 超管 `reset_user_password` 时为目标用户所有所属组写入带 `group_id` 的审计日志并推送站内通知给各组 PI（建议补 `must_change_password` 首次强制改密）。

### [x] S1-4 [P1-6 + N-5] 发票号规范化防重 + 采购低估高报校验 + 超额报销冲正回补公式修正
- **位置**：`backend/app/services/finance_service.py:28-38, 259, 635-660`、`backend/app/services/purchase_service.py:143-146, 416-421`
- **修复要求**：
  1. 新增 `normalize_invoice_no()`（Unicode NFKC + 大写 + 去空白/连字符/`NO.`/`#` 前缀）统一存库与查重；
  2. 采购 `actual_amount` 或累计有效报销超 `5000`（原单比价不足 3 家）或超 `estimated_amount` 上限时阻断；
  3. 修正 `reverse_reimbursement()` L640 回补上限：基于该采购单冲正后的累计净核销额 `net_reimbursed`，令 `target_frozen = max(0, pr.estimated_amount - net_reimbursed)`，`refill = max(0, min(amt, target_frozen - cur_rem))`。

### [x] S1-5 [P1-7 + P1-8 + P1-9] License `maxGroups` 启用校验 + `StockService` / `offboard_member` 补 `FOR UPDATE` 行锁
- **位置**：`backend/app/services/member_admin_service.py:262-271`、`backend/app/api/deps.py:204-221`、`backend/app/services/stock_service.py:359-371`、`backend/app/api/v1/members.py:163-240`
- **修复要求**：
  1. `set_group_status(1)` 强制调用 `_assert_group_quota(db)`；`_WRITE_MODULE_PREFIXES` 补全 `/approvals/tasks`、`/approval-flows`、`/leave-requests`、`/notifications` 等路径；
  2. `StockService.deduct_fefo` 非 SQLite 下对 `StockBatch` 加 `.with_for_update()`（按 `expire_date ASC, id ASC` 固定顺序防死锁）；
  3. `offboard_member` 入口锁 `SysGroupMember` 行，终态更新用 `WHERE id=:id AND status=1` 并校验 `rowcount == 1`。

### [x] S1-6 [P1-12 + P1-14] 运维脚本权限、`backup.sh` 健壮性与 CI 冻结锁文件
- **位置**：`deploy/scripts/{backup.sh,doctor.sh,init-host-fingerprint.sh,sign-license.py}`、`.github/workflows/ci.yml:82`
- **修复要求**：
  1. `chmod +x` 上述 4 个脚本并提交 `100755` 权限；
  2. `backup.sh` 加 `flock` 并发锁、`EXIT` trap、仅检测到运行中 MinIO 容器时执行 `mc mirror`；
  3. `ci.yml` 改为 `pnpm install --frozen-lockfile`，添加 `permissions: contents: read`。

---

## 四、S2 前端收尾与暗黑模式修复（基于 `715f39c` 复审）

### [x] S2-1 [P1-15 ② + P0-6 边界] 401 刷新排除 `/auth/logout` & 路由守卫改为 Fail-Closed
- **位置**：`packages/api/src/index.ts:74-80`、`apps/web/src/router/index.ts:75`
- **修复要求**：
  1. `packages/api/src/index.ts` 401 刷新排除 `/auth/logout`，并校验刷新响应 `accessToken` 非空；
  2. `router/index.ts:75` 去掉 `&& session.roleCode` 的 fail-open 条件，改为 `if (allowedRoles && !allowedRoles.includes(session.roleCode))`（或在守卫中确保先完成 `loadGroups()`）。

### [x] S2-2 [P1-10 + P2-10] 补齐前端权限、去 `v-html`/`doc.write`、数电票 `date` 回填与 423 禁用
- **位置**：
  - `apps/web/src/views/MembersView.vue:11`：「发布组内公告」按钮加 `v-if="session.canManageMember"`；
  - `apps/web/src/views/StockView.vue:138, 344`：标签预览改为 SVG Blob URL `<img :src>`（卸载时 `revokeObjectURL`），打印改用 DOM API 替代 `doc.write` 拼接；
  - `apps/web/src/views/FinanceView.vue:285-296` & `apps/h5/src/App.vue:340-347`：回填 `d.date` 到 `invoiceDate`；
  - `apps/web/src/views/NotificationsView.vue:26`：单条「标记已读」加 `:disabled="session.licenseReadOnly"`；
  - `apps/web/src/layout/AppLayout.vue:392-423`：切换课题组或标记已读后同步刷新顶栏未读角标。

### [x] S2-3 [新引入 UI 问题] 暗黑模式水印/对比度与移动端课题组切换
- **位置**：`apps/web/src/views/FilesView.vue:98,109,117`、`apps/web/src/layout/AppLayout.vue:803-805, 975-977`
- **修复要求**：
  1. `FilesView.vue` 水印文字颜色改用自适应变量（暗黑模式下提高浅色透明度，避免 `rgba(15,23,42,0.16)` 几乎不可见）；
  2. `AppLayout.vue` `.lm-notify-dot` 暗黑模式下保证对比度 ≥ 4.5:1（改用深红底色或深色文字）；
  3. 移动端（`<= 640px`）将课题组切换器放入 `AppLayout.vue` 侧边抽屉或全局顶栏，避免非工作台页面无法切组。

---

## 五、S3 其余中低危尾项（已全部收口）

- [x] `backend/app/api/deps.py:109, 114`：补 `isascii()` 防 Unicode 上标数字 `²` 触发 500；新增 `POST /api/v1/reimbursements/{id}/cancel`（含 Alembic `0005_s3_reimb_cancel_flag` 更新 MySQL `active_flag`）防单 PI 组发票号永久锁死。
- [x] `backend/app/api/v1/files.py` & `utils/invoice_parser.py`：上传改为有界分块读取 + 扩展名/MIME 危险类型拦截；OFD 改流式有界解压并拦截 `<!DOCTYPE`/`<!ENTITY`。
- [x] `backend/app/models/*.py`：统一主键 `BIGINT_PK`，移除误导性的 `db/seed/V1__seed_data.sql`。
- [x] `backend/app/main.py:30` & `core/exceptions.py:23-69`：CORS `allow_headers` 补 `Idempotency-Key`；422 错误剔除 `input` 原文防回显密码，补齐 `timestamp`。
- [x] `apps/h5/src/App.vue` & `public/manifest.json`：补齐切换课题组表单重置、错误 Toast 提示、超管提示与 PWA 图标。

---

## 六、验证门禁（全部通过后推送再跑 CI）

1. `cd backend && pytest -v`（SQLite 全量通过，含 `test_09`、`test_14`、`test_15`、`test_16` 与新增回归用例）
2. 确保 `stock_usage.source` 所有写入值长度 ≤ 24，且推送后 GitHub Actions `Backend Alembic + Pytest (MySQL 8.0 + Redis 7)` 全绿
3. `pnpm -r typecheck && pnpm -r build` 零错误
4. `bash -n deploy/scripts/*.sh` 通过且 4 个运维脚本权限为 `100755`
