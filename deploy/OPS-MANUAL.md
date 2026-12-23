# LabManager V2.0 — 内网部署、私有 CA 与季度恢复演练手册

## 1. 首次部署流程（纯内网）
1. 在宿主机导入离线镜像：`docker load -i labmanager-images.tar.gz`
2. 在宿主机运行只读指纹采集脚本：
   ```bash
   sudo bash deploy/scripts/init-host-fingerprint.sh /var/lib/labmanager/host-fingerprint.json
   ```
3. 复制环境变量并修改默认口令：`cp deploy/.env.example deploy/.env`
4. 启动标准档服务：`docker compose -f deploy/docker-compose.yml up -d`
5. 超级管理员登录查看「宿主机机器码」，由管理方运行 `deploy/scripts/sign-license.py` 签发 `.lic` 文件后导入激活。

## 2. 校园内网私有 CA 根证书安装指南（移动端 H5 拍照必需）
若校园网未签发正式内网 HTTPS 证书，使用自签证书时需在终端信任私有 CA 根证书（`labmanager-ca.crt`），否则手机浏览器会禁用摄像头与扫码：
- **iOS**：AirDrop / 邮件导入 `.crt` → 设置 → 已下载描述文件安装 → 设置 → 通用 → 关于本机 → 证书信任设置 → 开启完全信任。
- **Android**：设置 → 安全 → 加密与凭据 → 安装证书 → CA 证书 → 选择 `labmanager-ca.crt`。
- **macOS / Windows**：双击导入系统钥匙串 / 受信任的根证书颁发机构并设为「始终信任」。

## 3. 季度备份恢复演练步骤（RTO/RPO 验收）
1. 每日定时任务（crontab）执行 `deploy/scripts/backup.sh`，滚动保留 30 天快照。
2. 每季度在测试机执行一次完整恢复演练：
   - 恢复数据库：`docker exec -i labmanager-mysql mysql -u"$MYSQL_USER" -p"$MYSQL_PASSWORD" "$MYSQL_DATABASE" < labmanager.sql`
   - 恢复对象存储：`mc mirror --overwrite ./minio local-minio/labmanager-files`
   - 验证 `/api/v1/health`、登录态、预算流水校验与全量归档导出均正常，记录恢复耗时（RTO）与数据时间差（RPO）。
