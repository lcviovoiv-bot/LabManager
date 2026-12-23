-- LabManager V2.0 — 初始化种子数据（角色、权限、演示课题组与默认审批流）
SET NAMES utf8mb4;

INSERT IGNORE INTO sys_role (id, role_code, role_name, description) VALUES
(1, 'PI', '导师（PI）', '课题组负责人，拥有本组最高业务与审批权限'),
(2, 'GROUP_ADMIN', '课题组管理员', '受导师委托代管部分审批与日常台账，受严禁自审约束'),
(3, 'MEMBER', '学生 / 成员', '提交进展、发起请假/采购/报销、预约仪器、领用耗材'),
(4, 'FINANCE_ADMIN', '财务管理员', '负责经费建档、预算调整、报销/大额采购审批与红字冲正');

INSERT IGNORE INTO sys_permission (id, perm_code, perm_name, module) VALUES
(1, 'dashboard:view', '查看工作台', 'M1'),
(2, 'member:manage', '成员管理与离组清退', 'M3'),
(3, 'leave:apply', '发起请假', 'M3'),
(4, 'leave:approve', '审批请假', 'M3'),
(5, 'project:manage', '课题立项与归档', 'M4'),
(6, 'progress:submit', '提交进展报告', 'M4'),
(7, 'budget:manage', '经费建档与预算配置', 'M5'),
(8, 'reimbursement:apply', '发起报销', 'M5'),
(9, 'reimbursement:approve', '审批报销与红字冲正', 'M5'),
(10, 'purchase:apply', '发起采购', 'M6'),
(11, 'purchase:approve', '分级审批采购', 'M6'),
(12, 'instrument:manage', '仪器档案管理', 'M7'),
(13, 'reservation:apply', '仪器预约与签到', 'M7'),
(14, 'material:manage', '物料与批次台账管理', 'M8'),
(15, 'stock:claim', '耗材领用', 'M8'),
(16, 'achievement:manage', '成果审核与导出', 'M9'),
(17, 'audit:group_view', '查看本组审计日志', 'M12');

-- 默认实例级超级管理员（占位哈希为合法 60 位 bcrypt 格式；生产部署请通过 python -m app.core.seed 与 INITIAL_SUPERADMIN_PASSWORD 引导）
INSERT IGNORE INTO sys_user (id, username, password_hash, real_name, is_super_admin, status) VALUES
(1, 'superadmin', '$2b$12$000000000000000000000u0000000000000000000000000000000', '系统超级管理员', 1, 1);

-- 演示课题组与角色示例（仅用于开发联调，生产部署可移除）
INSERT IGNORE INTO sys_group (id, group_code, name, department, status) VALUES
(1, 'LAB-DEMO-01', '智能材料与计算课题组（演示）', '材料科学与工程学院', 1);

INSERT IGNORE INTO approval_flow (group_id, biz_type, flow_name, nodes_json, is_active) VALUES
(1, 'LEAVE', '请假审批（默认）', '[{"step":1,"role":"GROUP_ADMIN","delegated":true},{"step":2,"role":"PI"}]', 1),
(1, 'REIMBURSEMENT', '报销审批（防自审/同人合并）', '[{"step":1,"role":"FINANCE_ADMIN"},{"step":2,"role":"PI"}]', 1),
(1, 'PURCHASE', '采购分级审批（≥5000加财务）', '[{"step":1,"role":"PI"},{"step":2,"role":"FINANCE_ADMIN","minAmount":5000}]', 1);
