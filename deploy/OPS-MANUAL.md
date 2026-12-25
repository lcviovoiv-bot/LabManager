# LabManager V2.0 — 内网部署、私有 CA 与季度恢复演练手册

## 1. 首次部署流程（纯内网）
1. 在宿主机导入离线镜像：`docker load -i labmanager-images.tar.gz`
2. 在宿主机运行只读指纹采集脚本：
   ```bash
   sudo bash deploy/scripts/init-host-fingerprint.sh /var/lib/labmanager/host-fingerprint.json
   ```
3. 生成内网 HTTPS 证书（若无学校信息中心签发证书，执行私有 CA 脚本生成 `deploy/nginx/certs/server.crt` 与 `server.key`）：
   ```bash
   bash deploy/scripts/init-self-signed-ca.sh labmanager.local
   ```
4. 复制环境变量并修改默认口令：`cp deploy/.env.example deploy/.env`，运行 `make doctor` 完成部署前体检。
5. 启动标准档服务：`docker compose -f deploy/docker-compose.yml up -d`（自动通过 `init-permissions` 对 `./data/files`、`./data/license` 完成 UID `10001` 权限初始化）。
6. 超级管理员登录查看「宿主机机器码」，由管理方运行 `deploy/scripts/sign-license.py` 签发 `.lic` 文件后导入激活。

## 2. 校园内网私有 CA 根证书安装指南（移动端 H5 拍照必需）
若校园网未签发正式内网 HTTPS 证书，使用自签证书时需在终端信任私有 CA 根证书（`labmanager-ca.crt`），否则手机浏览器会禁用摄像头与扫码：
- **iOS**：AirDrop / 邮件导入 `.crt` → 设置 → 已下载描述文件安装 → 设置 → 通用 → 关于本机 → 证书信任设置 → 开启完全信任。
- **Android**：设置 → 安全 → 加密与凭据 → 安装证书 → CA 证书 → 选择 `labmanager-ca.crt`。
- **macOS / Windows**：双击导入系统钥匙串 / 受信任的根证书颁发机构并设为「始终信任」。

## 3. 季度备份恢复演练步骤（RTO/RPO 验收）
1. 每日定时任务（crontab）执行 `deploy/scripts/backup.sh`，滚动保留 30 天快照（内置 `flock` 并发锁与 `umask 077` 权限保护）。
2. 每季度在测试机执行一次完整恢复演练：
   - **恢复数据库**（通过环境变量传口令，避免密码出现在 `ps` 进程列表中）：
     ```bash
     docker exec -i -e MYSQL_PWD="$MYSQL_PASSWORD" labmanager-mysql \
       mysql -u"$MYSQL_USER" "$MYSQL_DATABASE" < labmanager.sql
     ```
   - **恢复标准档本地文件与授权心跳**：
     ```bash
     tar -xzf files.tar.gz -C deploy/data/files
     tar -xzf license.tar.gz -C deploy/data/license
     chown -R 10001:10001 deploy/data/files deploy/data/license
     ```
   - **恢复增强档 MinIO 对象存储（仅 `--profile full`）**：
     ```bash
     mc mirror --overwrite ./minio local-minio/labmanager-files
     ```
   - 验证 `/api/v1/health`、登录态、预算流水校验与全量归档导出均正常，记录恢复耗时（RTO）与数据时间差（RPO）。
