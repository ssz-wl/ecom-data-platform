# 部署到 Linux 服务器

目标环境：Ubuntu Server 24.04 LTS（VMware 虚拟机或云服务器都一样）。
本文以 `ecom` 用户、项目放在 `/opt/ecom-data-platform` 为例。

---

## 0. 前置检查

```bash
uname -a                 # 确认系统
python3 --version        # 应为 3.12
systemctl status ssh     # 必须是 active
```

如果 `ssh` 不是 active：

```bash
sudo apt update && sudo apt install -y openssh-server
sudo systemctl enable --now ssh
```

---

## 1. 安装 MySQL

```bash
sudo apt update
sudo apt install -y mysql-server
sudo systemctl enable --now mysql
sudo systemctl status mysql        # 确认 active (running)
```

创建数据库账号（**不要用 root 跑应用**）：

```bash
sudo mysql <<'SQL'
CREATE DATABASE IF NOT EXISTS ecom_src DEFAULT CHARSET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE DATABASE IF NOT EXISTS ecom_dw  DEFAULT CHARSET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE USER IF NOT EXISTS 'ecom'@'localhost' IDENTIFIED BY '换成你的强密码';
GRANT ALL PRIVILEGES ON ecom_src.* TO 'ecom'@'localhost';
GRANT ALL PRIVILEGES ON ecom_dw.*  TO 'ecom'@'localhost';
FLUSH PRIVILEGES;
SQL
```

> Linux 上 MySQL 默认端口是 3306（Windows 上你改过 3305），`.env` 里记得改。

---

## 2. 把代码传到服务器

**方式 A：Git（推荐）**

```bash
sudo mkdir -p /opt/ecom-data-platform
sudo chown -R $USER:$USER /opt/ecom-data-platform
git clone https://github.com/你的用户名/ecom-data-platform.git /opt/ecom-data-platform
```

**方式 B：Xftp 拖拽**

在 Windows 用 Xftp 连上服务器，把整个项目目录（**不要带 `.venv`**）拖到 `/opt/ecom-data-platform`。

---

## 3. 生成配置

```bash
cd /opt/ecom-data-platform
cp .env.example .env
nano .env
```

改成：

```ini
DB_HOST=127.0.0.1
DB_PORT=3306
DB_USER=ecom
DB_PASSWORD=上面的强密码
SRC_DB=ecom_src
DW_DB=ecom_dw
```

---

## 4. 建表与初始化

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

.venv/bin/python scripts/00_init_src.py     # 建业务库表
.venv/bin/python scripts/01_gen_seed_data.py --reset   # 造数（约 1 分钟）
.venv/bin/python scripts/03_init_dw.py      # 建数仓表
.venv/bin/python scripts/04_extract_ods.py --reset     # 首次全量抽取
.venv/bin/python scripts/05_collect_weather.py         # 采天气（需要外网）
.venv/bin/python scripts/06_scrape_books.py            # 抓竞品（需要外网）
```

> 想省时间：可以直接从 Windows 用 `mysqldump` 导出 `ecom_src` 和 `ecom_dw`，再 `scp` 到服务器 `mysql < dump.sql` 还原，跳过这一步。

---

## 5. 跑部署脚本

```bash
cd /opt/ecom-data-platform
sudo bash deploy/deploy.sh
```

脚本会装依赖、建 systemd 服务、启动定时任务和看板。

---

## 6. 验证

```bash
# 定时器是否装上
systemctl list-timers | grep ecom

# 手动触发一次流水线
sudo systemctl start ecom-pipeline.service
journalctl -u ecom-pipeline.service -n 40 --no-pager

# 看板
curl -I http://127.0.0.1:8501
```

浏览器访问 `http://虚拟机IP:8501`，能看到看板就成功了。

---

## 7. 日常运维

| 操作 | 命令 |
|---|---|
| 看流水线日志 | `journalctl -u ecom-pipeline.service -n 100 --no-pager` |
| 实时看日志 | `journalctl -u ecom-pipeline.service -f` |
| 重启看板 | `sudo systemctl restart ecom-dashboard` |
| 停止定时任务 | `sudo systemctl disable --now ecom-pipeline.timer` |
| 改执行时间 | 编辑 `/etc/systemd/system/ecom-pipeline.timer` 后 `sudo systemctl daemon-reload && sudo systemctl restart ecom-pipeline.timer` |
| 日志占满磁盘 | `sudo journalctl --vacuum-time=7d`（只保留 7 天） |

---

## 8. 常见问题

| 现象 | 原因 | 解决 |
|---|---|---|
| `Can't connect to MySQL server` | MySQL 没启动 / 端口写错 | `sudo systemctl status mysql`，检查 `.env` 的 3306 |
| `Access denied for user 'ecom'` | 账号密码或授权库不对 | 重跑第 1 步的 SQL |
| 看板打不开 | 防火墙 / 服务没起 / 端口 | `sudo ufw allow 8501`；`systemctl status ecom-dashboard` |
| `cryptography is required` | 少了依赖 | `.venv/bin/pip install cryptography` |
| 中文乱码 | 终端 locale | `export LANG=C.UTF-8`，或 `sudo locale-gen en_US.UTF-8` |
| 定时任务没跑 | 时间不对 / 服务未启用 | `systemctl list-timers`，看 NEXT 时间 |
| 磁盘满 | 日志/数据涨太快 | `df -h`；`journalctl --vacuum-size=200M` |

---

## 9. 这套部署能写进简历的点

- systemd `timer` 替代 cron：支持 `Persistent=true`（关机错过后补跑）、`RandomizedDelaySec`（避免整点抢资源）
- 看板用 `Restart=always` 守护，进程挂了 5 秒自愈
- 应用使用独立数据库账号而非 root，最小权限
- 日志统一走 journald，用 `journalctl --vacuum-time` 控制体积
- 部署脚本幂等，重复执行不会破坏已有服务
