# 第一阶段 · 生产自动备份与恢复手册

## 雨云测试站每小时及发布前备份

雨云的 banana3-rain-backup.timer 按北京时间每小时第 12 分钟触发 banana3-rain-backup.service，启用 Persistent 补跑。用 systemctl list-timers banana3-rain-backup.timer 和 run-source、run-local、run-r2 报告核对。服务允许 SQLite 在数据目录创建 WAL 和 SHM 辅助文件，数据库主文件与图片目录挂载为只读。发布前仍单独备份。以下甲骨文定时器和仓库说明不适用于雨云。雨云 root 运行 `/opt/banana3/backup/run run`，随后运行 `/opt/banana3/backup/run drill`。包装脚本使用独立 Restic 口令文件 `/etc/banana3/backup.password`、本地目录 `/var/backups/banana3-rain`、R2 前缀 `banana3-backups/rain-test-v1` 和主机标识 `banana3-rain`。服务设置加密密钥在雨云自己的 service.env。两项密钥需分别异地安全保管，不能用甲骨文密钥代替。仅在新目录进行恢复，严禁再次初始化已有仓库。恢复命令使用本机包装脚本加 `restore --target r2 --snapshot 完整快照编号 --destination 全新绝对路径`。当前没有雨云定时清理任务。

## 范围和边界

- Linux 上运行独立的 systemd 一次性任务，不绑定 Uvicorn 进程，不启动生图或副本同步线程。源码为 `tools/managed_backup.py`，服务和定时器模板在 `ops/`。
- 调用 `backend/backup.py` 生成一致的 SQLite 快照，从快照读取资产清单，复制登记的原件并核验 SHA-256、数据库完整性、外键和清单。包含账号、加密配置、额度账本、任务、历史、标注、蒙版、引用图片和数据库中的风格数据。恢复会清除旧会话和登录限流记录。
- 不包含临时上传、未登记文件、可再生缩略图、桌面版数据、操作系统、证书、环境文件、密钥、Git 仓库。变更代码和部署配置时单独记录版本。不要把备份文件、口令或环境配置提交到 Git。
- 每次制作完整临时快照，再用 Restic 向两个独立仓库写入加密、去重的增量数据。正常退出自动清理临时目录。服务器磁盘仍需容纳临时完整副本，演练时还需要恢复与校验空间。数据增长后监控磁盘、运行时间及云存储费用。
- R2 仓库与业务图片共享私有桶和访问凭据。前缀隔离不提供独立账号权限或不可删除保证。禁止针对备份前缀或整个桶设置自动过期规则。后续可将备份单独隔离到权限受限的独立存储。异地库不可用时本机仍尝试备份，两端分别报告，任一失败均返回非零。
- 每小时快照不保证零丢失。最后一次成功快照之后的上传、充值和消费可能需要补录。计划切换前仍须停止写入，排空任务并补做最终备份。

## 生产位置与时刻

| 内容 | 位置或频率 |
|---|---|
| 在线数据 | 由服务配置 NB_WEB_DATA_DIR 指定 |
| 备份根目录 | /home/ubuntu/banana3-backups/automatic-v1 |
| 本机加密仓库 | 根目录下的 repository |
| 私有 R2 备份前缀 | banana3-backups/production-v1/ |
| 程序与 Restic | /home/ubuntu/.local/share/banana3-backup/ |
| 仓库口令文件 | /home/ubuntu/.config/banana3/backup-v1.password，权限 0600 |
| Web 配置加密密钥 | service.env 中的 NB_WEB_CONFIG_ENCRYPTION_KEY |
| 定时快照 | 北京时间每小时 12 分 |
| 演练与保留策略 | 北京时间每周日 03:42 |

两个仓库使用同一个独立 Restic 口令。恢复需保留仓库口令、原 Web 配置加密密钥，并能使用受限凭据访问原 R2 桶。请单独加密托管两项密钥，验证可读性。切勿在原仓库重新初始化或直接替换口令文件。R2 访问凭据可以由有权限的管理员重新签发。

保留同一生产主机标识与标签的最近 168 个有快照的小时、30 个有快照的日期、12 个有快照的月份，三组取并集。每周按仓库分别从最新快照无缓存恢复，检查快照 ID 与两小时内成功报告一致后，才执行 Restic forget 和 prune。只处理自动备份专用仓库，原有手动备份不参与。首次执行演练前可能尚无 maintain 报告。

## 例行检查

在服务器用 ubuntu 用户运行，以下操作不涉及真实生图。

```bash
systemctl list-timers --all 'banana3-backup*'
sudo systemctl start banana3-backup@run.service
sudo systemctl start banana3-backup@drill.service
sudo systemctl start banana3-backup@list.service
sudo journalctl -u banana3-backup@list.service -n 15 --no-pager
sudo journalctl -u banana3-backup@run.service -u banana3-backup@maintain.service -n 40 --no-pager
cat ~/banana3-backups/automatic-v1/{run,drill,maintain}-*.json
```

- JSON 使用 UTC。检查 run-source、run-local、run-r2 时间与 ok，不能仅看定时器处于 active。drill/maintain 报告包含快照 ID、用户、资产、流水、解密成功条数及在途任务数量。
- 同一时刻只允许运行一个任务。定时器启用 Persistent，停机后会补触发一次。若发生锁冲突、磁盘不足或网络错误，检查日志并在前一个进程结束后补跑。检查实际最后成功时刻，建议超过两小时未成功立即处理。当前没有外部消息通知。
- 若恢复或解密失败，暂停清理，保留两个仓库与原口令。检查文件权限、R2 配置和账本，尝试更早快照并记录差异。不要无条件解锁、清空或重建仓库。

## 真实恢复到新目录

1. 在隔离的 Linux 环境准备同版本代码、依赖、Restic 和密钥。使用 `list` 获取完整 64 位快照 ID。生产服务模板对数据目录只读，不宜通过它直接写入正式恢复目录。
2. 使用受限环境文件注入变量，避免把密钥放在命令行中。下例以 R2 为源。替换示例 ID 及新目录，目标不能已经存在，也不能与在线数据、备份仓库或桌面目录重叠。使用本机库时选择 `--target local`。

```bash
sudo systemd-run --wait --pipe --collect --uid=ubuntu \
  --working-directory=/home/ubuntu/banana3 -p UMask=0077 \
  -p EnvironmentFile=/home/ubuntu/.config/banana3/service.env \
  -p EnvironmentFile=/home/ubuntu/.config/banana3/r2.env \
  --setenv=PYTHONPATH=/home/ubuntu/banana3 \
  --setenv=NB_BACKUP_ROOT=/home/ubuntu/banana3-backups/automatic-v1 \
  --setenv=NB_RESTIC_BIN=/home/ubuntu/.local/share/banana3-backup/restic \
  --setenv=NB_BACKUP_PASSWORD_FILE=/home/ubuntu/.config/banana3/backup-v1.password \
  /home/ubuntu/banana3/.venv-web/bin/python -B /home/ubuntu/.local/share/banana3-backup/managed_backup.py \
  restore --target r2 --snapshot FULL_SNAPSHOT_ID --destination /home/ubuntu/recovery-new
```

3. 工具先恢复到临时目录，核验所有登记图片与数据库，逐表比对业务记录，在演练副本上运行升级并解密已存 API 凭据。通过后再向空的新目录写入原版本快照并注销会话。演练不调用服务商，也不会启动恢复后的任务。
4. 正式接管前核对快照后的充值和消费、在途任务及预留，查明已派发请求是否计费。不要自动重发。停止旧服务，确保只有一个写端，然后手动调整服务数据目录、启动与验证。原目录始终保留。若新端已写入，不直接回退旧库。

## 重建或更新定时任务

Ubuntu 24.04 已验证 Restic 0.16.4。独立安装的二进制需随系统安全更新复核。服务使用现有项目虚拟环境和 Python 模块，升级项目后须重跑演练。

1. 核对 `ops/` 三个模板中的工作目录、环境文件及用户名。准备私有目录、Restic 二进制和备份脚本，目录权限 0700。使用已有仓库必须恢复原口令；仅首次创建新仓库时才生成高强度随机口令。
2. 安装模板至 /etc/systemd/system 后执行 `sudo systemctl daemon-reload`。只有两个仓库都是空白新仓库时才执行 `sudo systemctl start banana3-backup@init.service`。若只需初始化单个新仓库，使用命令行参数 `init --target local` 或 `init --target r2`。
3. 依次执行上述 run、drill，确认两个目标独立恢复通过，再执行 `sudo systemctl enable --now banana3-backup-run.timer banana3-backup-maintain.timer`。
4. 暂停调度使用 `sudo systemctl disable --now banana3-backup-run.timer banana3-backup-maintain.timer`。该操作不会移除快照，需另行确认当前任务已结束。

后续实施范围见 [第二至第五阶段计划](MIGRATION_ROADMAP.md)。
