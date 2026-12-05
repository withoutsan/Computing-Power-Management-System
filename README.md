# Computing-Power-Management-System
Campus Idle Computing Power Rental and Reservation Scheduling System

校园闲置算力租赁与预约调度系统。HTML、原生 JavaScript、FastAPI 和 PostgreSQL 17。

## Windows 本机启动

启动 Docker Desktop，在仓库目录用 PowerShell 执行：

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
.venv/Scripts/python setup_local.py
.venv/Scripts/python -m uvicorn app:app --host 127.0.0.1 --port 8765
```

打开 [算力市场](http://127.0.0.1:8765)。首次初始化创建六台设备和历史演示租约。重新启动时运行最后两条命令即可，数据库保存在独立的 Docker 卷中。数据库仅监听本机 55432 端口。

| 登录名 | 身份 | 本机 `.env` 中的密码字段 |
|---|---|---|
| `member` | 提供者兼租用者 | `MEMBER_PASSWORD` |
| `admin` | 管理员 | `ADMIN_PASSWORD` |

密码首次初始化时随机生成。保留 `.env` 和数据库卷以便再次登录。

- [使用者指南](docs/使用者指南.md)
- [提供者及管理员指南](docs/提供者指南.md)
- [API 文档](http://127.0.0.1:8765/docs)

设备负载为模拟采样。任务运行本机固定点积计算。每个预约时段独占整台资源，结算按预约时长和下单时单价计算。账单、任务结果及采样在同一数据库事务中提交。
