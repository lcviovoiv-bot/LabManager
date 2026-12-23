-- LabManager V2.0 — MySQL 8.0 核心建表 DDL（一期 MVP + 二期表结构预留）
-- 字符集：utf8mb4 / 排序规则：utf8mb4_0900_ai_ci
-- 依据：docs/LabManager-开发文档-V2.0.md

SET NAMES utf8mb4;
SET FOREIGN_KEY_CHECKS = 0;

-- ============================================================================
-- 1. 实例、课题组（租户）、用户与 N:M 权限模型
-- ============================================================================

CREATE TABLE IF NOT EXISTS sys_group (
    id              BIGINT       NOT NULL AUTO_INCREMENT COMMENT '课题组 ID（业务数据隔离边界）',
    group_code      VARCHAR(32)  NOT NULL COMMENT '课题组编码',
    name            VARCHAR(128) NOT NULL COMMENT '课题组名称',
    pi_user_id      BIGINT       DEFAULT NULL COMMENT '导师（PI）用户 ID',
    department      VARCHAR(128) DEFAULT NULL COMMENT '所属学院/系',
    status          TINYINT      NOT NULL DEFAULT 1 COMMENT '1 启用 / 0 停用',
    created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uk_group_code (group_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='课题组（租户）表';

CREATE TABLE IF NOT EXISTS sys_user (
    id              BIGINT       NOT NULL AUTO_INCREMENT COMMENT '用户 ID',
    username        VARCHAR(64)  NOT NULL COMMENT '登录账号（工号/学号）',
    password_hash   VARCHAR(100) NOT NULL COMMENT 'BCrypt 密码哈希',
    real_name       VARCHAR(64)  NOT NULL COMMENT '真实姓名',
    email           VARCHAR(128) DEFAULT NULL COMMENT '校园邮箱',
    phone           VARCHAR(32)  DEFAULT NULL COMMENT '手机号',
    is_super_admin  TINYINT      NOT NULL DEFAULT 0 COMMENT '1 实例级超级管理员（默认不可访问组内业务数据）',
    status          TINYINT      NOT NULL DEFAULT 1 COMMENT '1 正常 / 0 禁用',
    last_login_at   DATETIME     DEFAULT NULL,
    created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uk_username (username)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='用户表';

CREATE TABLE IF NOT EXISTS sys_role (
    id              BIGINT       NOT NULL AUTO_INCREMENT,
    role_code       VARCHAR(32)  NOT NULL COMMENT 'PI / GROUP_ADMIN / MEMBER / FINANCE_ADMIN',
    role_name       VARCHAR(64)  NOT NULL,
    description     VARCHAR(255) DEFAULT NULL,
    created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uk_role_code (role_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='课题组内角色定义表';

CREATE TABLE IF NOT EXISTS sys_permission (
    id              BIGINT       NOT NULL AUTO_INCREMENT,
    perm_code       VARCHAR(64)  NOT NULL COMMENT '权限标识，如 budget:approve',
    perm_name       VARCHAR(128) NOT NULL,
    module          VARCHAR(32)  NOT NULL COMMENT '所属模块 M1-M12',
    PRIMARY KEY (id),
    UNIQUE KEY uk_perm_code (perm_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='功能权限表';

CREATE TABLE IF NOT EXISTS sys_role_permission (
    role_id         BIGINT       NOT NULL,
    permission_id   BIGINT       NOT NULL,
    PRIMARY KEY (role_id, permission_id),
    CONSTRAINT fk_rp_role FOREIGN KEY (role_id) REFERENCES sys_role (id),
    CONSTRAINT fk_rp_perm FOREIGN KEY (permission_id) REFERENCES sys_permission (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='角色权限关联表';

CREATE TABLE IF NOT EXISTS sys_group_member (
    id              BIGINT       NOT NULL AUTO_INCREMENT,
    group_id        BIGINT       NOT NULL COMMENT '课题组 ID',
    user_id         BIGINT       NOT NULL COMMENT '用户 ID',
    role_id         BIGINT       NOT NULL COMMENT '该用户在本课题组的角色 ID',
    status          TINYINT      NOT NULL DEFAULT 1 COMMENT '1 在组 / 2 休学 / 3 已毕业离组',
    joined_at       DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    left_at         DATETIME     DEFAULT NULL,
    PRIMARY KEY (id),
    UNIQUE KEY uk_group_user (group_id, user_id),
    KEY idx_member_user (user_id),
    CONSTRAINT fk_gm_group FOREIGN KEY (group_id) REFERENCES sys_group (id),
    CONSTRAINT fk_gm_user FOREIGN KEY (user_id) REFERENCES sys_user (id),
    CONSTRAINT fk_gm_role FOREIGN KEY (role_id) REFERENCES sys_role (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='课题组成员与角色关联表（N:M）';

-- ============================================================================
-- 2. 离线授权、审计日志、Outbox 异步任务与消息通知
-- ============================================================================

CREATE TABLE IF NOT EXISTS sys_license (
    id               BIGINT       NOT NULL AUTO_INCREMENT,
    instance_name    VARCHAR(128) NOT NULL COMMENT '实例/机构名称',
    license_payload  TEXT         NOT NULL COMMENT 'JSON 授权内容',
    signature        TEXT         NOT NULL COMMENT 'RSA-2048/SM2 签名',
    machine_factors  JSON         NOT NULL COMMENT '绑定的 3 项宿主机硬件因子哈希',
    max_groups       INT          NOT NULL DEFAULT 1,
    max_users        INT          NOT NULL DEFAULT 50,
    modules          JSON         NOT NULL COMMENT '已授权模块清单',
    valid_from       DATE         NOT NULL,
    valid_until      DATE         NOT NULL,
    last_run_time    DATETIME     NOT NULL COMMENT '防时间回拨双写时间戳',
    grace_started_at DATETIME     DEFAULT NULL COMMENT '硬件变更 7 天宽限期起始时间',
    status           VARCHAR(24)  NOT NULL DEFAULT 'ACTIVE' COMMENT 'ACTIVE / GRACE / EXPIRED / CLOCK_LOCKED',
    updated_at       DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='离线授权 License 表';

CREATE TABLE IF NOT EXISTS sys_audit_log (
    id              BIGINT       NOT NULL AUTO_INCREMENT,
    group_id        BIGINT       DEFAULT NULL COMMENT '实例级事件为空',
    operator_id     BIGINT       DEFAULT NULL,
    action          VARCHAR(64)  NOT NULL COMMENT '动作类型',
    resource_type   VARCHAR(64)  NOT NULL,
    resource_id     VARCHAR(64)  DEFAULT NULL,
    detail          JSON         DEFAULT NULL,
    ip_address      VARCHAR(64)  DEFAULT NULL,
    created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_audit_group_time (group_id, created_at),
    KEY idx_audit_resource (resource_type, resource_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='不可删改审计日志表（仅追加）';

CREATE TABLE IF NOT EXISTS sys_outbox_task (
    id              BIGINT       NOT NULL AUTO_INCREMENT,
    group_id        BIGINT       DEFAULT NULL,
    task_type       VARCHAR(64)  NOT NULL COMMENT 'OCR_PARSE / SEND_EMAIL / STOCK_ALERT / LICENSE_WARN',
    payload         JSON         NOT NULL,
    status          VARCHAR(24)  NOT NULL DEFAULT 'PENDING' COMMENT 'PENDING / PROCESSING / DONE / DEAD',
    retry_count     INT          NOT NULL DEFAULT 0,
    max_retries     INT          NOT NULL DEFAULT 5,
    next_run_at     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_error      TEXT         DEFAULT NULL,
    created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_outbox_poll (status, next_run_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='本地异步任务队列表（Outbox 模式，标准档零 MQ）';

CREATE TABLE IF NOT EXISTS notification (
    id              BIGINT       NOT NULL AUTO_INCREMENT,
    group_id        BIGINT       DEFAULT NULL,
    user_id         BIGINT       NOT NULL,
    category        VARCHAR(32)  NOT NULL COMMENT 'APPROVAL / PROGRESS / BUDGET / STOCK / RESERVATION / LICENSE',
    title           VARCHAR(128) NOT NULL,
    content         TEXT         NOT NULL,
    is_read         TINYINT      NOT NULL DEFAULT 0,
    created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_notif_user_read (user_id, is_read, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='站内信通知表';

CREATE TABLE IF NOT EXISTS notice (
    id              BIGINT       NOT NULL AUTO_INCREMENT,
    group_id        BIGINT       NOT NULL,
    title           VARCHAR(128) NOT NULL,
    content         TEXT         NOT NULL,
    publisher_id    BIGINT       NOT NULL,
    is_pinned       TINYINT      NOT NULL DEFAULT 0,
    created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_notice_group (group_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='组内公告表';

-- ============================================================================
-- 3. 学生日常与课题管理（M3 / M4）
-- ============================================================================

CREATE TABLE IF NOT EXISTS student_profile (
    id               BIGINT       NOT NULL AUTO_INCREMENT,
    group_id         BIGINT       NOT NULL,
    user_id          BIGINT       NOT NULL,
    student_no       VARCHAR(64)  DEFAULT NULL,
    grade            VARCHAR(32)  DEFAULT NULL,
    research_topic   VARCHAR(255) DEFAULT NULL,
    expected_grad_at DATE         DEFAULT NULL,
    PRIMARY KEY (id),
    UNIQUE KEY uk_sp_group_user (group_id, user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='学生扩展档案表';

CREATE TABLE IF NOT EXISTS leave_request (
    id              BIGINT       NOT NULL AUTO_INCREMENT,
    group_id        BIGINT       NOT NULL,
    applicant_id    BIGINT       NOT NULL,
    leave_type      VARCHAR(32)  NOT NULL COMMENT 'PERSONAL / SICK / BUSINESS',
    start_time      DATETIME     NOT NULL,
    end_time        DATETIME     NOT NULL,
    reason          VARCHAR(512) NOT NULL,
    status          VARCHAR(24)  NOT NULL DEFAULT 'PENDING' COMMENT 'PENDING / APPROVED / REJECTED',
    created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_leave_group_user (group_id, applicant_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='请假申请表';

CREATE TABLE IF NOT EXISTS project (
    id              BIGINT       NOT NULL AUTO_INCREMENT,
    group_id        BIGINT       NOT NULL,
    project_code    VARCHAR(64)  NOT NULL,
    name            VARCHAR(255) NOT NULL,
    source_type     VARCHAR(32)  NOT NULL COMMENT 'VERTICAL 纵向 / HORIZONTAL 横向 / SELF 自筹 / OTHER 其他',
    owner_id        BIGINT       NOT NULL COMMENT '课题负责人',
    status          VARCHAR(24)  NOT NULL DEFAULT 'INITIATED' COMMENT 'INITIATED / ACTIVE / PAUSED / CLOSED / TERMINATED',
    start_date      DATE         DEFAULT NULL,
    end_date        DATE         DEFAULT NULL,
    objective       TEXT         DEFAULT NULL,
    created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uk_group_project_code (group_id, project_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='科研课题表';

CREATE TABLE IF NOT EXISTS experiment_step (
    id              BIGINT       NOT NULL AUTO_INCREMENT,
    group_id        BIGINT       NOT NULL,
    project_id      BIGINT       NOT NULL,
    step_order      INT          NOT NULL,
    title           VARCHAR(255) NOT NULL,
    description     TEXT         DEFAULT NULL,
    created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_step_project (project_id, step_order)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='实验步骤表';

CREATE TABLE IF NOT EXISTS experiment_data (
    id              BIGINT       NOT NULL AUTO_INCREMENT,
    group_id        BIGINT       NOT NULL,
    project_id      BIGINT       NOT NULL,
    batch_label     VARCHAR(64)  NOT NULL,
    file_object_key VARCHAR(255) DEFAULT NULL,
    content_hash    CHAR(64)     NOT NULL COMMENT '提交锁定防篡改 SHA-256',
    is_locked       TINYINT      NOT NULL DEFAULT 1,
    uploader_id     BIGINT       NOT NULL,
    created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_expdata_project (project_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='实验数据表（提交锁定）';

CREATE TABLE IF NOT EXISTS progress_report (
    id              BIGINT       NOT NULL AUTO_INCREMENT,
    group_id        BIGINT       NOT NULL,
    project_id      BIGINT       NOT NULL,
    author_id       BIGINT       NOT NULL,
    period          VARCHAR(32)  NOT NULL COMMENT '如 2026-W51',
    content         TEXT         NOT NULL,
    content_hash    CHAR(64)     NOT NULL COMMENT 'SHA-256 哈希',
    mentor_comment  TEXT         DEFAULT NULL,
    score           DECIMAL(5,2) DEFAULT NULL,
    created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_pr_group_project (group_id, project_id, period)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='周期进展报告表';

CREATE TABLE IF NOT EXISTS project_handover (
    id              BIGINT       NOT NULL AUTO_INCREMENT,
    group_id        BIGINT       NOT NULL,
    project_id      BIGINT       NOT NULL,
    from_user_id    BIGINT       NOT NULL,
    to_user_id      BIGINT       NOT NULL,
    checklist_json  JSON         NOT NULL,
    status          VARCHAR(24)  NOT NULL DEFAULT 'PENDING' COMMENT 'PENDING / ACCEPTED / APPROVED / REJECTED',
    created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_handover_project (project_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='课题交接单表';

-- ============================================================================
-- 4. 经费管理（三态预算 + 不可变流水）与采购（M5 / M6）
-- ============================================================================

CREATE TABLE IF NOT EXISTS fund (
    id              BIGINT        NOT NULL AUTO_INCREMENT,
    group_id        BIGINT        NOT NULL,
    fund_code       VARCHAR(64)   NOT NULL,
    name            VARCHAR(255)  NOT NULL,
    source_type     VARCHAR(32)   NOT NULL COMMENT 'VERTICAL / HORIZONTAL / SELF / OTHER',
    total_amount    DECIMAL(14,2) NOT NULL,
    owner_id        BIGINT        NOT NULL,
    start_date      DATE          DEFAULT NULL,
    end_date        DATE          DEFAULT NULL,
    created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uk_group_fund_code (group_id, fund_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='经费来源表';

CREATE TABLE IF NOT EXISTS budget_item (
    id              BIGINT        NOT NULL AUTO_INCREMENT,
    group_id        BIGINT        NOT NULL COMMENT '课题组 ID（租户隔离）',
    fund_id         BIGINT        NOT NULL COMMENT '所属经费 ID',
    category        VARCHAR(64)   NOT NULL COMMENT '科目名称（材料费/测试费/劳务费/设备费等）',
    budget_amount   DECIMAL(14,2) NOT NULL COMMENT '预算总额',
    frozen_amount   DECIMAL(14,2) NOT NULL DEFAULT 0.00 COMMENT '冻结金额（已批采购预占）',
    used_amount     DECIMAL(14,2) NOT NULL DEFAULT 0.00 COMMENT '已核销金额',
    version         INT           NOT NULL DEFAULT 0 COMMENT '乐观锁版本号（防并发超支）',
    updated_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_bi_group_fund (group_id, fund_id),
    CONSTRAINT fk_bi_fund FOREIGN KEY (fund_id) REFERENCES fund (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='三态预算科目表';

CREATE TABLE IF NOT EXISTS budget_ledger (
    id              BIGINT        NOT NULL AUTO_INCREMENT,
    group_id        BIGINT        NOT NULL,
    budget_item_id  BIGINT        NOT NULL,
    biz_type        VARCHAR(32)   NOT NULL COMMENT 'FREEZE / UNFREEZE / CONSUME / REVERSAL',
    ref_type        VARCHAR(32)   NOT NULL COMMENT 'PURCHASE / REIMBURSEMENT',
    ref_id          BIGINT        NOT NULL,
    amount          DECIMAL(14,2) NOT NULL COMMENT '变动金额（有符号或按 biz_type 解释）',
    balance_after   DECIMAL(14,2) NOT NULL COMMENT '变动后可用余额快照',
    remark          VARCHAR(255)  DEFAULT NULL,
    operator_id     BIGINT        NOT NULL,
    created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_bl_item_time (budget_item_id, created_at),
    KEY idx_bl_ref (ref_type, ref_id),
    CONSTRAINT fk_bl_item FOREIGN KEY (budget_item_id) REFERENCES budget_item (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='不可变经费流水表（只追加，禁删改）';

CREATE TABLE IF NOT EXISTS purchase_request (
    id               BIGINT        NOT NULL AUTO_INCREMENT,
    group_id         BIGINT        NOT NULL,
    project_id       BIGINT        DEFAULT NULL,
    budget_item_id   BIGINT        NOT NULL,
    applicant_id     BIGINT        NOT NULL,
    purchase_type    VARCHAR(32)   NOT NULL COMMENT 'CONSUMABLE / REAGENT / TEST_SERVICE / EQUIPMENT',
    estimated_amount DECIMAL(14,2) NOT NULL,
    actual_amount    DECIMAL(14,2) DEFAULT NULL,
    supplier_name    VARCHAR(255)  DEFAULT NULL,
    status           VARCHAR(24)   NOT NULL DEFAULT 'PENDING' COMMENT 'PENDING / APPROVED / ORDERED / ARRIVED / ACCEPTED / REJECTED',
    created_at       DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_prq_group_status (group_id, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='采购申请表';

CREATE TABLE IF NOT EXISTS purchase_quote (
    id              BIGINT        NOT NULL AUTO_INCREMENT,
    purchase_id     BIGINT        NOT NULL,
    supplier_name   VARCHAR(255)  NOT NULL,
    quote_amount    DECIMAL(14,2) NOT NULL,
    file_object_key VARCHAR(255)  DEFAULT NULL,
    is_selected     TINYINT       NOT NULL DEFAULT 0,
    PRIMARY KEY (id),
    CONSTRAINT fk_pq_purchase FOREIGN KEY (purchase_id) REFERENCES purchase_request (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='采购比价单表';

CREATE TABLE IF NOT EXISTS reimbursement (
    id              BIGINT        NOT NULL AUTO_INCREMENT,
    group_id        BIGINT        NOT NULL,
    budget_item_id  BIGINT        NOT NULL,
    purchase_id     BIGINT        DEFAULT NULL COMMENT '关联采购单 ID（核销时释放对应冻结额）',
    applicant_id    BIGINT        NOT NULL,
    invoice_no      VARCHAR(64)   NOT NULL COMMENT '发票号码（实例内全局防重）',
    invoice_date    DATE          DEFAULT NULL,
    seller_name     VARCHAR(255)  DEFAULT NULL,
    source_channel  VARCHAR(16)   NOT NULL DEFAULT 'EINVOICE' COMMENT 'EINVOICE / OCR / MANUAL',
    amount          DECIMAL(14,2) NOT NULL,
    status          VARCHAR(24)   NOT NULL DEFAULT 'PENDING' COMMENT 'PENDING / APPROVED / REJECTED / PAID_BY_SCHOOL / REVERSED',
    active_flag     TINYINT       GENERATED ALWAYS AS (IF(status IN ('REJECTED', 'REVERSED'), NULL, 1)) STORED COMMENT '仅有效/在途单参与唯一防重',
    file_object_key VARCHAR(255)  DEFAULT NULL,
    created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uk_active_invoice_no (invoice_no, active_flag),
    KEY idx_reimb_group_status (group_id, status),
    CONSTRAINT fk_reimb_item FOREIGN KEY (budget_item_id) REFERENCES budget_item (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='报销记录表（影子账，支持红字冲正）';

-- ============================================================================
-- 5. 仪器设备与跨组共享预约（M7）
-- ============================================================================

CREATE TABLE IF NOT EXISTS instrument (
    id              BIGINT       NOT NULL AUTO_INCREMENT,
    group_id        BIGINT       NOT NULL,
    asset_code      VARCHAR(64)  NOT NULL,
    name            VARCHAR(128) NOT NULL,
    model           VARCHAR(128) DEFAULT NULL,
    location        VARCHAR(128) DEFAULT NULL,
    manager_id      BIGINT       NOT NULL COMMENT '仪器负责人',
    visibility      VARCHAR(16)  NOT NULL DEFAULT 'GROUP' COMMENT 'GROUP 本组 / INSTANCE 实例共享',
    need_approval   TINYINT      NOT NULL DEFAULT 0,
    max_hours_once  INT          NOT NULL DEFAULT 4,
    status          VARCHAR(24)  NOT NULL DEFAULT 'AVAILABLE' COMMENT 'AVAILABLE / MAINTENANCE / DISABLED',
    PRIMARY KEY (id),
    UNIQUE KEY uk_inst_asset_code (asset_code),
    KEY idx_inst_visibility (visibility, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='仪器设备表（支持跨组共享）';

CREATE TABLE IF NOT EXISTS reservation (
    id              BIGINT       NOT NULL AUTO_INCREMENT,
    group_id        BIGINT       NOT NULL COMMENT '申请人所属课题组',
    instrument_id   BIGINT       NOT NULL,
    user_id         BIGINT       NOT NULL,
    start_time      DATETIME     NOT NULL,
    end_time        DATETIME     NOT NULL,
    status          VARCHAR(24)  NOT NULL DEFAULT 'PENDING' COMMENT 'PENDING / CONFIRMED / REJECTED / CANCELLED / COMPLETED',
    checked_in_at   DATETIME     DEFAULT NULL,
    note            VARCHAR(255) DEFAULT NULL,
    created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_resv_inst_time (instrument_id, start_time, end_time, status),
    CONSTRAINT fk_resv_inst FOREIGN KEY (instrument_id) REFERENCES instrument (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='仪器预约表';

-- ============================================================================
-- 6. 耗材试剂（物料主档 + 批次/容器台账 + FEFO 软阻断）（M8）
-- ============================================================================

CREATE TABLE IF NOT EXISTS material (
    id              BIGINT        NOT NULL AUTO_INCREMENT,
    group_id        BIGINT        NOT NULL,
    name            VARCHAR(128)  NOT NULL,
    alias           VARCHAR(255)  DEFAULT NULL,
    cas_no          VARCHAR(32)   DEFAULT NULL COMMENT 'CAS 登记号（带末位校验位）',
    brand           VARCHAR(128)  DEFAULT NULL,
    specification   VARCHAR(128)  DEFAULT NULL,
    base_unit       VARCHAR(16)   NOT NULL COMMENT '最小基准单位：mL / g / 支 / 盒',
    pack_size       DECIMAL(12,2) NOT NULL DEFAULT 1.00 COMMENT '单包装基准量',
    safety_stock    DECIMAL(12,2) NOT NULL DEFAULT 0.00,
    hazard_level    TINYINT       NOT NULL DEFAULT 0 COMMENT '0 普通 / 1 一般危化品 / 2 易制毒或易制爆管控试剂',
    created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_mat_group_name (group_id, name),
    KEY idx_mat_cas (group_id, cas_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='物料主档表';

CREATE TABLE IF NOT EXISTS stock_batch (
    id              BIGINT        NOT NULL AUTO_INCREMENT,
    group_id        BIGINT        NOT NULL,
    material_id     BIGINT        NOT NULL,
    batch_code      VARCHAR(64)   NOT NULL COMMENT '批次号 / 容器二维码编号',
    initial_qty     DECIMAL(12,2) NOT NULL,
    remaining_qty   DECIMAL(12,2) NOT NULL,
    location        VARCHAR(128)  DEFAULT NULL,
    in_date         DATE          NOT NULL,
    expire_date     DATE          NOT NULL COMMENT '用于 FEFO 排序与临期预警',
    status          TINYINT       NOT NULL DEFAULT 1 COMMENT '1 在库 / 2 已用完 / 3 已过期 / 4 已报废',
    created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uk_batch_code (batch_code),
    KEY idx_sb_fefo (group_id, material_id, status, expire_date),
    CONSTRAINT fk_sb_mat FOREIGN KEY (material_id) REFERENCES material (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='批次/容器台账表（FEFO）';

CREATE TABLE IF NOT EXISTS stock_usage (
    id              BIGINT        NOT NULL AUTO_INCREMENT,
    group_id        BIGINT        NOT NULL,
    material_id     BIGINT        NOT NULL,
    batch_id        BIGINT        DEFAULT NULL COMMENT '软阻断差额记录时可为空',
    quantity        DECIMAL(12,2) NOT NULL COMMENT '扣减或盘点数量（基准单位）',
    source          VARCHAR(24)   NOT NULL COMMENT 'PROGRESS_REPORT / DIRECT_CLAIM / STOCKTAKE / SCRAP',
    usage_status    VARCHAR(24)   NOT NULL COMMENT 'DEDUCTED 已扣减 / PENDING_RECONCILE 库存不足待核对',
    ref_id          BIGINT        DEFAULT NULL COMMENT '关联进展报告 ID 或领用单 ID',
    operator_id     BIGINT        NOT NULL,
    created_at      DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_su_group_status (group_id, usage_status),
    KEY idx_su_material (material_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='耗材领用与差异流水表';

-- ============================================================================
-- 7. 科研成果与统一审批流引擎（M9 / 审批引擎）
-- ============================================================================

CREATE TABLE IF NOT EXISTS achievement (
    id              BIGINT       NOT NULL AUTO_INCREMENT,
    group_id        BIGINT       NOT NULL,
    project_id      BIGINT       DEFAULT NULL,
    type            VARCHAR(24)  NOT NULL COMMENT 'PAPER / PATENT / AWARD / OTHER',
    title           VARCHAR(255) NOT NULL,
    identifier      VARCHAR(128) DEFAULT NULL COMMENT 'DOI 或专利号（组内查重）',
    authors         VARCHAR(512) DEFAULT NULL,
    venue           VARCHAR(255) DEFAULT NULL,
    publish_date    DATE         DEFAULT NULL,
    file_object_key VARCHAR(255) DEFAULT NULL,
    created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_ach_group_type (group_id, type),
    KEY idx_ach_identifier (group_id, identifier)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='科研成果表';

CREATE TABLE IF NOT EXISTS approval_flow (
    id              BIGINT       NOT NULL AUTO_INCREMENT,
    group_id        BIGINT       NOT NULL,
    biz_type        VARCHAR(32)  NOT NULL COMMENT 'LEAVE / PURCHASE / REIMBURSEMENT / RESERVATION / HANDOVER',
    flow_name       VARCHAR(128) NOT NULL,
    nodes_json      JSON         NOT NULL COMMENT '节点与金额条件分支定义',
    is_active       TINYINT      NOT NULL DEFAULT 1,
    PRIMARY KEY (id),
    KEY idx_af_group_biz (group_id, biz_type, is_active)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='审批流模板表';

CREATE TABLE IF NOT EXISTS approval_instance (
    id              BIGINT       NOT NULL AUTO_INCREMENT,
    group_id        BIGINT       NOT NULL,
    biz_type        VARCHAR(32)  NOT NULL,
    biz_id          BIGINT       NOT NULL,
    applicant_id    BIGINT       NOT NULL,
    status          VARCHAR(24)  NOT NULL DEFAULT 'PENDING' COMMENT 'PENDING / APPROVED / REJECTED',
    created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at     DATETIME     DEFAULT NULL,
    PRIMARY KEY (id),
    KEY idx_ai_biz (biz_type, biz_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='审批实例表';

CREATE TABLE IF NOT EXISTS approval_task (
    id              BIGINT       NOT NULL AUTO_INCREMENT,
    instance_id     BIGINT       NOT NULL,
    step_order      INT          NOT NULL,
    approver_id     BIGINT       NOT NULL,
    is_delegated    TINYINT      NOT NULL DEFAULT 0 COMMENT '1 代理审批',
    status          VARCHAR(24)  NOT NULL DEFAULT 'PENDING' COMMENT 'PENDING / APPROVED / REJECTED / SKIPPED',
    comment         VARCHAR(512) DEFAULT NULL,
    handled_at      DATETIME     DEFAULT NULL,
    PRIMARY KEY (id),
    KEY idx_at_approver_status (approver_id, status),
    CONSTRAINT fk_at_instance FOREIGN KEY (instance_id) REFERENCES approval_instance (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='审批待办任务表';

SET FOREIGN_KEY_CHECKS = 1;
