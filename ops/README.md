# 未完整交付与玩家反馈自动排查

这是部署机的独立用户服务。它只读群任务库，按任务号、尝试次数和报告版本去重，另按反馈编号排查 `/feedback`。Bot 提交异常状态或新反馈后，通过数据库旁的 `-repair.sock` 主动唤醒服务。通知只含一个字节。监听器自行从数据库核对状态，不接收命令或聊天内容。监听服务离线时不影响群消息。启动、解除暂停、上个修复结束时都会查漏，空闲时每五分钟再查一次。首次设置的回看起点保存在私有目录，无需修改群配置。

| 任务结果 | 处理 |
| --- | --- |
| 处理失败后仅保留局部结果、中断、明确发送失败 | 落库即通知，启动前检查是否已续算或纠正 |
| 送达不明 | 留 180 秒等待 QQ 回执，仍未确认才排查，不重发 |
| 新的待处理反馈 | 落库即通知，即使原回答标为完成。已解决或已驳回的反馈跳过 |
| 已完成、已受理尚未读回、排队、运行、暂停、取消、用户拒绝扩展、已更正 | 跳过 |

可读的模型终稿即使自评为部分完成也正常交付，条件假设和未确定的概率不会触发修复。玩家仍可主动提交反馈。

每次仅启动一个修复会话，其他异常留待下次检查。tmux 启动失败且未进入模型时等 90 秒重试一次。付费请求一旦启动，超时、服务重启或异常退出均不会对同一版或同一反馈编号自动再开模型。新尝试或新报告仍未完成可以再次排查。每次排查最多一小时。费用使用部署机的 Codex 登录账户，与群机器人账单分开。

反馈任务以 F 加反馈编号标识，例如 `F7`。按原答复编号和群关联问题、答复和可用的计算摘要。缺失原任务记录时只带反馈及对应问答。反馈可能有误，知识缺口和建议写入隔离报告供维护者判断。补丁合入与原反馈的处理状态独立。自动发布不代替对反馈是否解决的判断。

## 查看和暂停

在项目根目录执行以下命令。暂停只影响新任务，恢复后继续查漏。下例会话名需换为状态列表中的实际名称。退出查看时按 Ctrl+B 再按 D。

```bash
systemctl --user is-active stronghold-repair
.venv/bin/python ops/repair_watch.py status
.venv/bin/python ops/repair_watch.py pause
.venv/bin/python ops/repair_watch.py resume
tmux -L stronghold-repair list-sessions
tmux -L stronghold-repair attach -t fix-T98-a1-v1
tail -f private/repairs/T98-a1-v1/run.log
```

结束后 tmux 自动退出。每个任务独立存放在 `private/repairs/T编号-a尝试-v版次/`。状态 review 表示有补丁待审，diagnosed 表示只给出诊断，superseded 表示触发条件已经消失。failed 或 lost 时看本机日志。报告、日志、代码副本和补丁都含私有上下文，不要公开。

## 自动合入与部署

Astra High 在隔离副本中读程序发布快照、当前测试，以及经过基本遮盖的提问、解释、失败摘要和工具名。不会复制群数据库、凭据、账号列、完整聊天记录或工具代码参数。自由文本仍可能含个人信息。修复进程禁用网络工具与插件，模型命令仅能写入临时工作区。诊断模型本身通过 Codex 连接服务商。

本部署为监听服务设置了 `STRONGHOLD_REPAIR_AUTO_MERGE=1`。工作进程结束立即通知监听器，生成的补丁直接进入隔离回归，无需二次模型审查或人工批准。监听器也会处理旧的 `review` 补丁。其他部署在启用前需配置同样的发布环境，在 systemd 用户服务的 `[Service]` 下增加 `Environment=STRONGHOLD_REPAIR_AUTO_MERGE=1` 并重启监听服务。未启用时保留手动合入方式。

- `ready` 等待空闲，按已上线源码处理版本差异。仅接受业务和测试目录的顶层 Python 文件。隔离测试通过 bwrap 运行，不访问部署凭据、消息库和网络。个人模型封装不提供给修复模型。
- `installing` 重新核对版本、并行修改、请求队列和发送任务，写入通过测试的改动并升补丁版。切换只针对 stronghold-bot 的 %0 窗格及 8080 端口。发布期间请勿并行修改生产文件，维护前用 pause 暂停并等当前任务结束。
- `publishing` 核对健康响应、私信回执和公开仓库同步，不重复升版或发送。核对成功进入 `merged`。更新只私发固定收件人，不重发原题。
- `conflict` 表示同处代码冲突、范围不符或涉及私有内容。`test-failed` 查看任务目录的 verification.log。`delivery-failed` 表示部署异常。遇到这些状态时检查对应错误，保留原任务记录，其他补丁可以继续。

## 本机安装

需要已登录的 Codex CLI、支持命名权限的 Linux 沙箱、tmux、项目虚拟环境及用户级 systemd。将 stronghold-repair.service 中的 @ROOT@ 替换为部署目录，保存到 ~/.config/systemd/user/。私有目录 private/repairs 设为 0700，watch.env 设为 0600，按部署机填 CODEX_HOME 和必要的网络代理环境变量，不要复制 API Key。模板仅首次回看 30 分钟。执行 `systemctl --user daemon-reload` 和 `systemctl --user enable --now stronghold-repair`。服务随用户的 systemd 管理器启动。维护时先暂停并等当前会话结束再重启服务。

运行 `.venv/bin/python -m unittest ops.test_repair_watch ops.test_repair_delivery` 进行离线测试。

如已手动发布旧版 review 补丁，可执行 `.venv/bin/python ops/repair_watch.py merged T98-a1-v1` 标记已合入，或用 `dismiss` 标记放弃。两条命令仅记录审核决定，均不会修改 Bot 源码。

## 公开仓库同步

`sync_public.py` 供本项目的发布机使用。普通用户安装 Bot 无需启用。默认只在临时目录做检查，附带 `--publish` 才会写入 GitHub。目标是 `RabbitEG/StrongholdProtocolBot` 的 `main` 和同一提交的 `v主.次.修订` 标签。发布机需提前准备同级目录 `StrongholdProtocolBot-public` 的干净 main 工作区、已验证的 GitHub SSH 主机密钥和仓库写权限。派生项目应先更换目标仓库、签名身份和本机路径。

1. 核对本机 8080 端口的健康响应、更新记录和已保存的上线源码。只同步新版本，跳过同版重启和回滚。
2. 按脚本清单读取源码、技能、结构化计算数据、测试、文档和运维文件。只保留空凭据模板。原始素材、私有目录、数据库和聊天记录不参与暂存。私有快照只用于逐文件核对。
3. 用本机配置和默认会话库检查账号、密钥、长问题和反馈原文。部署机可在 `private/github/rewrites.json` 中维护测试用例改写表，键为原句，值为保留验证条件的示例。表和发布状态均不提交。检查只能辅助审阅，新增文件仍需在上线前人工确认来源与授权。
4. 公开工作区有改动、远端已分叉、标签冲突或检查不通过时停止。只移除上次清单内本次已删除的文件，保留仓库独有文件。一次推送同时更新分支和标签，回读远端成功后快进本地公开仓库。网络超时会保留待核对状态，下次先查看远端结果。

在部署根目录执行以下命令检查脚本和公开范围。

```bash
.venv/bin/python -m unittest ops.test_sync_public
.venv/bin/python -I ops/sync_public.py
```

首次启用前核对上述检查结果。定时器约每两分钟检查一次，新版本上线后也可以立即启动服务。同步进程独立运行，不会重启 Bot 或发送 QQ 消息。

```bash
mkdir -p ~/.config/systemd/user
sed "s|@ROOT@|$PWD|g" ops/stronghold-public-sync.service > ~/.config/systemd/user/stronghold-public-sync.service
cp ops/stronghold-public-sync.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now stronghold-public-sync.timer
systemctl --user start stronghold-public-sync.service
journalctl --user -u stronghold-public-sync.service -n 20 --no-pager
git -C ../StrongholdProtocolBot-public ls-remote origin refs/heads/main "refs/tags/$(awk '/^## v/{print $2;exit}' CHANGELOG.md)"
```

若同步停止，先查看服务日志和公开仓库状态。发现私有信息时，清理待发布内容或为测试补充改写并重新验证。遇到外部提交时先核对差异和清单，再人工协调基线。不要用强推覆盖远端。可用 `systemctl --user disable --now stronghold-public-sync.timer` 暂停定时检查。
