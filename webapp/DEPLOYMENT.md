# Web 部署与恢复

## 已部署双站的日常更新

先运行离线测试，提交并推送到 GitHub main。在项目根目录设置当前终端的环境变量。按目标提供 `NB_RELEASE_RAIN_IP`、`NB_RELEASE_RAIN_KEY` 或 `NB_RELEASE_ORACLE_IP`、`NB_RELEASE_ORACLE_KEY`，分别是 IPv4 地址和本机私钥文件绝对路径。双站需要两组。可用 `NB_RELEASE_SSH` 指定已验证主机指纹的 SSH 客户端路径。不要把凭据或本机配置提交到仓库。

```powershell
# 三条命令按目标选一条
.\.venv-web\Scripts\python.exe -B webapp/ops/publish.py rain
.\.venv-web\Scripts\python.exe -B webapp/ops/publish.py oracle
.\.venv-web\Scripts\python.exe -B webapp/ops/publish.py both
```

- 仅适用于现有两台 Linux 主机。脚本要求本机 HEAD 与远端 main 一致、app 和 webapp 干净，使用现有前端依赖构建到临时目录。只传输允许的 Python 模块、依赖清单和新前端产物。雨云按文件校验部署，甲骨文使用服务器 Git 快进。数据、站点环境和风格目录保留。修改数据库模块或后端依赖清单、删除雨云模块等需另做升级评估。
- 第 27 到 28 版只允许已审查的数据库模块摘要组合。新增本站并发设置表，未保存时沿用原默认值。预检通过 SQLite 在线备份在私有临时目录演练升级，核对版本、完整性、外键和表计数。两站加密备份及恢复验证成功后，应用启动时执行原子升级。旧版程序拒绝新版数据库，代码回退应保留已升级的数据库模块和迁移，不要直接切回旧版或用旧快照覆盖新写入。
- 所选站点全部预检、双份加密备份及还原演练通过后才开始应用。双站先雨云，公网校验通过再更新甲骨文。只在后端运行文件改变时短暂停服。应在无写入时发布，勿并行启动多次。备份为在线快照，快照后新写入不在该快照内。
- 失败后先核对两站服务、实际版本和备份报告。顺序更新不保证跨站原子回退。前站成功、后站失败时可单独修复后站。不要回滚用户库或重置 Git。需要回退时通过新提交恢复代码，检查数据库兼容性后再发布。
- 甲骨文记录在 `~/banana3-releases`，雨云在 `/opt/banana3/releases`。按发布编号保留暂存包、备份快照编号、更新记录及直接替换文件的旧副本。当前清单为 `current.json`。不自动清理，定期检查磁盘。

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

## 可选的私有 R2 图片存储

同桶独立部署时，首次启动前为每个新站设置唯一的 `NB_WEB_R2_NAMESPACE`。雨云测试站使用 `banana3-rain-test`，原站保持默认 `banana3`。取值为 1 至 63 个小写英文字母、数字、下划线或短横线，以字母或数字开头，禁用 `banana3-backups`。不要改动已投入使用的前缀，修改不会迁移旧对象。目录只隔离应用路径，共用桶凭据不能限制跨目录访问。测试站不要复用生产备份仓库。

先安装 `webapp/backend/requirements.txt` 中的依赖。保持 R2 桶私有，关闭公共开发地址。为单个桶创建 Object Read & Write 权限的凭据，将配置存放在仅服务账户和授权运维人员可读取的服务端环境文件。以下是配置变量，示例值按部署环境替换。

```dotenv
NB_WEB_R2_ENDPOINT=https://ACCOUNT_ID.r2.cloudflarestorage.com
NB_WEB_R2_BUCKET=your-private-bucket
NB_WEB_R2_ACCESS_KEY_ID=YOUR_BUCKET_ACCESS_KEY_ID
NB_WEB_R2_SECRET_ACCESS_KEY=YOUR_BUCKET_SECRET_ACCESS_KEY
```

服务重启后，新增上传图片和成功生成的图片先落本地，再由后台将原图和缩略图复制到 R2。图片归属验证通过且两份对象都上传成功后，浏览器通过有效期为 120 秒的链接从 R2 读取。镜像失败会延后重试，复制完成前继续从本地读取。蒙版和启用前的旧记录仍从本地读取，旧记录暂不批量迁移。

上线验证可使用一张非敏感参考图，检查浏览器网络面板中图片和下载请求是否跳转到 R2，以及其他账号是否无法读取同一资产。未完成真实 R2 验证前保留本地副本。当前备份仍基于完整本地图片，可用于恢复 Web 数据。禁用 R2 时清除这四个变量并重启服务，图片改回本地访问。部署包含新数据库迁移的版本前应备份 Web 数据，旧代码可能无法打开已升级的数据库。

## 备份与恢复

生产定时备份、R2 加密仓库、恢复演练和故障处理见 [第一阶段备份手册](BACKUP.md)。后续换桶、换服务器及扩容安排见 [迁移计划](MIGRATION_ROADMAP.md)。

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
