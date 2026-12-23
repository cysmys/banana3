# Web 部署与恢复

## 本机使用

在项目根目录使用 PowerShell。需要 Python 3.10+、Node.js 和 npm。以下命令安装项目声明的依赖，构建前端。

```powershell
py -3 -m venv .venv-web
.\.venv-web\Scripts\python.exe -m pip install -r webapp/backend/requirements.txt
Push-Location webapp/frontend
npm ci
npm run build
Pop-Location
```

首次启动需要为默认账号 `admin` 输入至少 12 个字符的密码。密码仅通过进程环境传递，服务端保存哈希。已有管理员时无需提供初始密码。

```powershell
$env:NB_WEB_COOKIE_SECURE = "0"
$initial = Read-Host "输入管理员初始密码" -AsSecureString
$env:NB_WEB_ADMIN_PASSWORD = [System.Net.NetworkCredential]::new("", $initial).Password
.\.venv-web\Scripts\python.exe -m uvicorn webapp.backend.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers
```

打开 [本机工作台](http://127.0.0.1:8000)。停止服务后执行 `Remove-Item Env:NB_WEB_ADMIN_PASSWORD`，以后启动无需再次输入。不要将密码写入脚本、命令历史或 Git。HTTP 下禁用 Secure Cookie 仅适用于回环访问。

在管理员高级设置中配置服务商地址、模型和密钥。密钥加密存储需要稳定的 `NB_WEB_CONFIG_ENCRYPTION_KEY`，请在启动前从受控密钥管理系统注入并单独备份。Fernet 密钥可用 `cryptography.fernet.Fernet.generate_key()` 生成。丢失密钥后需重新输入服务商密钥。不要使用前端环境变量保存密钥。未配置生成服务时仍可登录和管理数据。

Web 数据默认位于 `web_data`，可通过 `NB_WEB_DATA_DIR` 指定独立目录。限制操作系统权限，仅允许服务进程和授权管理员访问。桌面配置、历史和风格素材不作为 Web 数据目录使用。

## 局域网与公网

局域网和公网均建议在受控反向代理上终止 HTTPS，后端继续监听回环地址。将 `NB_WEB_ALLOWED_ORIGINS` 设为浏览器访问的完整 origin，多个值用逗号分隔，不带路径。保持 `NB_WEB_COOKIE_SECURE=1`。例如：

```powershell
$env:NB_WEB_ALLOWED_ORIGINS = "https://workbench.example.com"
$env:NB_WEB_COOKIE_SECURE = "1"
.\.venv-web\Scripts\python.exe -m uvicorn webapp.backend.main:app --host 127.0.0.1 --port 8000 --proxy-headers --forwarded-allow-ips 127.0.0.1
```

代理应保留原始 Host，并仅由可信代理传递客户端地址。不要将 `forwarded-allow-ips` 设置为任意来源。局域网需配置内网 DNS、受信任的证书和防火墙，仅允许目标网段访问代理。公网还需域名、有效证书、边界防火墙、代理限流、请求体限制、监控与告警、系统补丁和独立安全评估。上传请求体默认最大 20 MiB，JSON 请求最大 128 KiB，可在代理设置相应限制。不要直接将 Uvicorn 端口暴露到互联网。

建议先使用单个后端进程。生成任务由服务端后台子进程执行，超时或进程异常后不会自动重发可能计费的请求。共享额度仅用于提醒，不能据此归属个人费用。公网使用前还需验证服务商联通、证书、并发容量、磁盘配额及恢复演练。

## 备份与恢复

备份命令使用 SQLite 在线备份并校验已登记图片。目标目录必须不存在，且应位于数据目录之外。备份包含账号哈希、会话及加密配置，应按敏感数据保管，另行备份 Fernet 密钥。示例路径请换成具有足够空间的授权位置。

```powershell
.\.venv-web\Scripts\python.exe -B -m webapp.backend.backup backup --data-dir web_data --destination D:\WebBackups\snapshot-001
.\.venv-web\Scripts\python.exe -B -m webapp.backend.backup verify --source D:\WebBackups\snapshot-001
.\.venv-web\Scripts\python.exe -B -m webapp.backend.backup restore --source D:\WebBackups\snapshot-001 --destination D:\WebRecovery\restore-001
```

恢复仅写入新的目录，校验数据库和图片，清除恢复副本中的会话和登录限流记录。恢复后停止服务，将 `NB_WEB_DATA_DIR` 指向恢复目录，再启动并验证账号、图片和日志。不要覆盖原目录。失败时目标可能留下未完成的副本，请人工核对后使用新目标重试。备份不包含未登记的临时文件或桌面数据。

## 离线验收

```powershell
.\.venv-web\Scripts\python.exe -B -m webapp.tools.offline_tests webapp/backend/tests -q -p no:cacheprovider
Push-Location webapp/frontend
npm run build
npm run test:workspace
Pop-Location
```

浏览器测试需要本机 Chrome 或 Edge。以上测试使用模拟服务；真实服务商请求需另行授权。
