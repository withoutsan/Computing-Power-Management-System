# Computing-Power-Management-System
Campus Computing Power Rental System

校园闲置算力即时租赁系统。HTML、原生 JavaScript、FastAPI 和 PostgreSQL 17。

## Windows 本机启动

启动 Docker Desktop，在仓库目录用 PowerShell 执行：

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
.venv/Scripts/python setup_local.py
.venv/Scripts/python -m uvicorn app:app --host 127.0.0.1 --port 8765
```

打开 [算力市场](http://127.0.0.1:8765)。首次初始化会加入 24 套单卡、双卡和四卡演示实例及过去 30 天的租约。系统根据各周已有卡小时和设备空闲时段分散安排模拟长租。升级时只替换旧版标记为「模拟长租」的演示记录，同步更新对应账单和双边流水，保持账户余额不变。重复启动不会重复生成。

重新启动时运行最后两条命令即可。数据库保存在独立的 Docker 卷中，仅监听本机 55432 端口。

| 登录名 | 身份 | 演示密码 |
|---|---|---|
| `member` | 提供者兼租用者 | `member` |
| `admin` | 管理员 | `admin` |
| `studio` | 提供者兼租用者 | `studio` |

- [使用者指南](docs/使用者指南.md)
- [提供者及管理员指南](docs/提供者指南.md)
- [API 文档](http://127.0.0.1:8765/docs)

## 计费与数据升级

运行 `setup_local.py` 会在同一事务内升级数据库。若 PostgreSQL 容器已启动，可用 `.venv/Scripts/python setup_local.py --db-ready` 跳过 Docker Compose。数据库保存每位用户的余额和资金流水。首次升级会导入历史账单，给 member 与 studio 各增加一笔 ¥1,000.00 模拟充值。若其他安装中的历史欠额更大，会补足到零。重复初始化不会重复发放。新注册账号初始余额 ¥100.00。系统未接入真实支付。

确认租用时按整机单价预扣一小时，每满一小时自动续费。余额不足则在已付时段结束时停止。手动停止和定时停止按实际时长退款。每笔租约只生成一张结算账单，出租方收到最终金额。请保持服务运行，后台会定期处理续费和停机，服务重启时会补处理。

「本机 GPU」支持 Docker、NVIDIA CUDA 和 JupyterLab。每个账号在同一台设备上有独立的 `/workspace` 持久卷，停机后保留 10 天。可从「我的租用 → 已保存的工作区」再次租用并恢复。停机立即释放算力，保留文件期间不计费。到期后平台会删除对应的 Docker 卷，重要文件请另行备份。

真实实例按设备规格限制运行内存。租用页显示容器已用内存、上限和占用率，CPU、GPU 和显存显示整机读数。工作区磁盘用量单独显示。其他实例使用模拟采样。该服务和演示账号仅适合本机使用。

## 验证

安装测试依赖 `.venv/Scripts/python -m pip install httpx playwright`。测试使用独立 PostgreSQL schema 和临时本机端口，完成后清理。

- `.venv/Scripts/python tests/check.py --api-only` 验证历史迁移、并发扣款、续租、退款、权限和统计。
- `.venv/Scripts/python tests/check.py` 还会使用本机 Edge 检查桌面与移动布局、充值、停机和 CSV 导出。
- `.venv/Scripts/python tests/check_gpu.py` 在本机 GPU 空闲且已构建镜像时，验证 JupyterLab、CUDA、容器内存、余额不足停机、跨租约恢复、账号隔离和到期清理。测试只调整测试库中的到期时间。
