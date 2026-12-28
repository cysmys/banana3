# Web 基础版

正式启动、局域网和公网配置、备份与恢复见 [部署与恢复](DEPLOYMENT.md)。

提供 FastAPI、React/TypeScript 工作台、登录、用户管理、画布编辑、历史导入、使用日志和服务设置。**当前部署示例仅用于本机开发，请勿直接暴露到局域网或公网。**

## 本机开发

从项目根目录执行。需要 Python 3.10 或以上及 Node.js/npm。以下为 Windows PowerShell 示例。

```powershell
py -3 -m venv .venv-web
.\.venv-web\Scripts\python.exe -m pip install -r webapp/backend/requirements.txt
$env:NB_WEB_COOKIE_SECURE = "0"
$initial = Read-Host "输入管理员初始密码（至少 12 个字符）" -AsSecureString
$env:NB_WEB_ADMIN_PASSWORD = [System.Net.NetworkCredential]::new("", $initial).Password
.\.venv-web\Scripts\python.exe -m uvicorn webapp.backend.main:app --host 127.0.0.1 --port 8000 --reload
```

在另一个 PowerShell 窗口从项目根目录执行

```powershell
Set-Location webapp/frontend
npm ci
npm run dev
```

打开 Vite 输出的本机地址。开发服务器将 `/api` 转发至 `127.0.0.1:8000`。健康检查地址为 `http://127.0.0.1:8000/api/health`。

首次启动会在 Web 数据目录创建账号库和用户名为 `admin` 的管理员。密码由上述安全输入提供，服务端仅保存 Argon2 哈希。已有管理员时忽略初始化密码。服务停止后执行 `Remove-Item Env:NB_WEB_ADMIN_PASSWORD`，以后启动无需提供该变量。请勿把密码写入脚本、命令历史或 Git。

默认 Cookie 使用 Secure 属性。上面的 `NB_WEB_COOKIE_SECURE=0` 仅供本机 HTTP 开发。使用 HTTPS 时保留默认值，并将 `NB_WEB_ALLOWED_ORIGINS` 设置为浏览器访问的完整 origin。多个 origin 用逗号分隔。默认只允许本机 8000 和 5173 端口。

## 构建与检查

```powershell
Set-Location webapp/frontend
npm run build
```

从项目根目录运行后端测试

```powershell
.\.venv-web\Scripts\python.exe -m pytest webapp/backend/tests -q
```

构建后，后端启动时会自动提供 `webapp/frontend/dist` 中的页面。可从 `http://127.0.0.1:8000` 访问。重新构建后如需重新加载静态资源目录，可重启后端。

## 数据与边界

- Web 数据目录默认是项目根目录下的 `web_data`，可通过 `NB_WEB_DATA_DIR` 环境变量指定。服务启动时创建目录和 `accounts.sqlite3`。
- 数据库通过 `PRAGMA user_version` 顺序迁移，备份前应停止服务，或使用 SQLite 的在线备份机制。
- 管理员可创建、启用、禁用普通用户及重置密码。禁用账号或修改密码会撤销该账号已有会话。所有登录及管理权限均由服务端验证。
- 自动创建和重置普通账号时生成 8 位随机密码。需配置稳定的服务端密钥 `NB_WEB_CONFIG_ENCRYPTION_KEY`。登录验证使用 Argon2，系统分配的密码另存加密副本，供管理员通过 HTTPS 或回环地址复制。用户自行改密后清除该副本，旧备份仍可能含有当时的密文。普通用户新密码为 8～128 位，管理员为 12～128 位。旧账号保持原密码，若没有系统分配的密文，管理员须先重置才能复制。
- 会话使用 HttpOnly、SameSite=Lax Cookie，默认启用 Secure。写操作检查来源和 CSRF 令牌。登录限流按来源地址和账号组合执行。部署到反向代理后应仅信任受控代理传递的客户端地址，并额外限制请求体大小。
- 图片与历史接口按当前会话用户 ID 查询归属。

## 生成服务配置

生成服务使用服务端配置，不读取桌面 `config.json`。环境变量提供初始配置，管理员可在网页高级设置保存覆盖值。未配置时生成接口返回 503，登录和图片管理仍可使用。

- `NB_WEB_API_BASE_URL` 为可信服务商的 HTTPS 地址，可带 `/v1`。
- `NB_WEB_API_KEY` 为服务端密钥，请使用安全输入或部署环境的密钥管理机制设置。
- `NB_WEB_API_MODEL` 为生成模型名称，默认 `gemini-nano-banana-3`。
- `NB_WEB_VISION_MODEL` 为支持图片输入和 JSON 输出的分析模型名称。未设置时智能分析接口返回 503。
- `NB_WEB_CONFIG_ENCRYPTION_KEY` 为 Fernet 密钥，启用网页保存新 API Key 时必需。请通过部署环境的密钥管理机制持久保存并备份此密钥。密钥丢失后无法解密数据库中的 API Key，需要重新输入。现有环境变量 API Key 可以继续使用。

管理员保存配置后立即生效。API Key 只写入服务端，网页不会读回已有值。更换服务主机时须重新输入或明确清除密钥。连接检查仅请求已保存服务的模型列表，不发起生成请求。不要把密钥写入前端环境变量、代码或 Git。

## 工作台新手引导

首次进入工作台会显示欢迎页和五步引导。普通用户完成或跳过后，服务端按账号保存状态，换浏览器仍然有效。右上角问号可重看，Esc 跳过。旧账号首次使用本版本时也会看到引导。登录或刷新时画布留空，已有图片从最近任务或历史记录打开。当前页面新提交的渲染完成后仍会展示结果。

右上角「帮助中心」可选择基础介绍和空间标注实操。练习使用独立画布与内置卧室图片，不上传练习数据、不提交渲染或扣费。保存两个标注后填写主提示词，选择现代简约风格，再点击「开始渲染」完成练习。教学图片会随前端发布，不能放置私密素材。

普通用户通过 `POST /api/auth/guide/annotations` 保存自己的学习进度。数据库字段 `users.annotation_lesson` 按未开始、已开始、已保存背景墙、已完成依次取值 0 到 3，重学不降级。练习文字和顶点只保留到退出，续练衣柜时用示例背景墙。升级后重启后端以执行迁移。

「立方体摆放与空间标注」使用独立练习画布，按六点校准、地面放置、柜体尺寸与位置、左侧面和正面、三个平面标注、主提示词与风格的顺序练习。示例卧室、摆放图、成品图对应前端的 `suite.png`、`suite-layout.png`、`suite-result.png`。更换底图时需要同步调整 `BoxLesson.tsx` 中的目标坐标。服务端通过 `POST /api/auth/guide/box` 仅记录当前用户的完成状态，不保存练习图片、标注或提示词。服务升级后需重启后端加载新接口和数据库迁移。

## 额度与统一提醒

管理员在「计费设置」统一配置低额度提醒金额，默认 20 元，设为 0 关闭提醒。旧个人设置保留但不再生效。工作台显示本站人民币钱包余额，点击可刷新。低于提醒金额时顶部通知 10 秒后关闭，也可手动关闭。普通用户在右上角账号菜单修改密码或退出登录。

个人余额与消费以本站账本为准。提醒金额与新用户初始额度、生图单价分别设置，关闭提醒不影响扣费和余额不足时的生图限制。

## 图片和任务接口

以下接口均需要登录。写操作还需要允许的 Origin 和 `X-CSRF-Token`。登录接口返回的 CSRF 令牌可从 `GET /api/auth/session` 恢复。

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/api/assets?kind=upload` | 上传原图，HTTP 请求体为图片字节 |
| POST | `/api/assets?kind=mask` | 上传局部蒙版，白色区域表示选中 |
| GET | `/api/assets/{id}` | 查询图片元数据 |
| GET | `/api/assets/{id}/content` | 获取本人图片 |
| GET | `/api/assets/{id}/thumbnail` | 获取本人图片的缓存缩略图 |
| POST | `/api/jobs` | 提交生成任务 |
| GET | `/api/jobs/{id}` | 查询本人任务状态和结果资产 |
| GET | `/api/jobs?limit=30` | 查询本人最近任务 |
| GET | `/api/jobs?active=true` | 查询本人仍在执行的任务 |
| GET | `/api/job-requests/{key}` | 根据幂等标识查询本人提交结果 |

上传支持 PNG、JPEG、WebP，请发送匹配的 Content-Type。默认上传上限 20 MiB、像素上限 2400 万。服务端保留解码后的像素，按 EXIF 方向规范化并存为不带原始元数据的 PNG。文件位于 Web 数据目录的 `assets` 下，桌面图片目录不会被扫描。

任务请求必须携带唯一的 `Idempotency-Key`，建议使用 UUID。相同用户、相同标识和相同参数会返回原任务。参数不同时返回 409。

任务 JSON 包含 `mode`、`prompt`、`aspect_ratio`、`resolution`，以及按需提供的 `source_asset_id` 和 `mask_asset_id`。模式为 `text_to_image`、`image_to_image`、`inpaint`、`upscale`、`analyze`。局部蒙版须与原图尺寸一致，放大需使用 2K 或 4K。图片编辑可附带 `annotations`，坐标范围为 0 到 1。分析结果保存在任务的 `analysis` 字段中。

任务状态为 `queued`、`running`、`succeeded`、`failed`、`timed_out`。每个任务最多发送一次远端生成请求，服务端不会因超时、进程退出或图片数量不足自动补发。全站按入队顺序串行执行，单任务超时 240 秒。远端超时后仍可能计费。渲染期间可继续编辑和提交，完成后保留当前画布，新生成的图片在最近任务中标为未查看，点击后按账号记录已查看状态。

仅记录服务商明确返回的费用和额度字段。没有实际费用时 `usage` 不提供该字段，不通过余额变化推算费用。外部图片下载只允许 HTTPS 公网地址，逐跳验证并固定解析出的公网 IP。任务运行使用独立子进程，图像和提示词规则目前复用桌面端的 Qt 图片类型，因此 Web 后端依赖 PySide6。

数据库版本 2 添加资产和任务表，版本 3 添加分析结果字段，沿用 Web 账号库。部署前请备份 Web 数据目录。任务异常退出后不会重新执行；未登记的中间图片可能需要管理员在停机后核对清理。

## 工作台

登录后可打开或拖入图片，使用模式、比例和分辨率选择生成任务。滚轮缩放，空格加左键或鼠标中键拖动画布，双击画布恢复适应视图。画笔和橡皮擦在原图像素尺寸的蒙版上操作。空间标注支持矩形、椭圆和多边形，选择后可拖动、调整、命名和删除。多边形单击加点，双击或右键结束。智能分析区域可加入蒙版。支持工具栏撤销重做以及 Ctrl+Z、Ctrl+Shift+Z。

原图资产保持不变。未提交的画布编辑保存在浏览器内存中，刷新或退出前会提示。蒙版提交时编码为 PNG。撤销历史采用 128 像素分块，最多 40 步和 64 MiB。单次操作超过预算时清空撤销历史并提示。单张图片仍需浏览器提供原尺寸画布内存。

任务栏定期查询状态，刷新或返回工作台后恢复正在执行的任务。提交结果不确定时，页面保留提交标识供查询，解除锁定前会提示重复计费风险。

浏览器模拟测试可在 `webapp/frontend` 下执行 `npm run test:workspace`。测试使用本机 Chrome 或 Edge，可用 `NB_TEST_BROWSER` 指定其他 Chromium 可执行文件。测试服务仅监听回环地址。

## 历史、使用日志与桌面导入

工作台的「历史记录」支持分页查看、下载和恢复图片及生成参数，提供小、中、大三档缩略图。图片与日志均按登录用户隔离。使用日志按浏览器本地日历查询日、周、月，周一为一周起点，范围采用左闭右开。

实际费用仅使用服务商明确返回的字段。估算费用单独展示，缺少实际费用时显示未知。不同服务、币种、额度单位分别汇总，未知服务逐条分组。Token 元数据和账户余额变化均不参与费用计算。用时从远端调用前计至结果处理结束，旧任务或异常退出可能没有用时。

数据库版本 4 增加历史元数据、导入索引、导入日志、导入审计和任务用时字段。导入会复制图片并校验源文件与 Web 副本，保留原始文件。相同来源重复导入会跳过，已导入来源发生变化时报告冲突。

默认检查项目的 `outputs/session_history.json`、`outputs/nb3_*.png` 和 `outputs/usage_logs.sqlite3`。可通过服务端环境变量 `NB_WEB_LEGACY_OUTPUTS_DIR` 和 `NB_WEB_LEGACY_USAGE_DB` 指定其他来源。Web 数据目录必须与桌面数据目录分离。导入前请正常关闭桌面软件，存在未合并的 SQLite 日志时检查会停止。

只读预览可运行 `python -B -m webapp.backend.legacy`。登录初始管理员后，在设置菜单选择「桌面数据导入」，先检查预览，再确认导入。缺失文件和未知字段记录在导入审计中。导入不读取桌面 API 配置。
- Web 不读取桌面 `config.json`。桌面历史仅通过管理员确认的导入流程复制，风格素材保持原样。
- `app/api/chat_payload.py` 和 `app/api/pillow_codec.py` 提供共享函数。提示词构造仍使用桌面模型和 Qt 类型。
