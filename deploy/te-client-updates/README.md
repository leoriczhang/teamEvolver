# 内网 te-connect 更新仓库

可用 Docker 容器 `te-client-updates-origin` 提供更新服务，地址由部署方配置，例如 `https://updates.example.com:52443`。容器只发布签名元数据和按哈希命名的 `te.pyz`，与 `:52010` 上的 TE API 分开运行。

## 发布后续版本

在本仓库根目录执行，把 `2` 换成下一个未使用的发布号：

```bash
release=2
archive="dist/client-update-release/$release/te.pyz"
mkdir -p "$(dirname "$archive")"
python3 scripts/te_client_zipapp.py "$archive" \
  --skill-zip "$(dirname "$archive")/te-connect.zip" --release "$release"
"$HOME/.local/state/te-connect-channel/venv/bin/python" -m scripts.te_client_tuf \
  --repository "$PWD/runtime/te-client-updates/repository" \
  --keys "$HOME/.local/state/te-connect-channel/signing" \
  publish --archive "$archive" --release "$release"
```

`systemctl --user list-timers te-client-updates-refresh.timer` 可查看续期计划。该任务每日给当前版本续签，使用 `runtime/te-client-updates/ops` 下的发布工具副本；它不会产生新的客户端版本。修改发布工具后应重新同步该副本。查看续期结果可用 `journalctl --user -u te-client-updates-refresh.service`。根签名私钥在本机受限目录 `~/.local/state/te-connect-channel/root-custody`，没有挂载到容器，也不用于日常发布和续期。应在根或 HTTPS 证书到期前办理轮换。

## 让其他 Agent 主机接入

通过可信渠道给管理员分发公开的 `metadata/1.root.json`、其 SHA-256 和本入口的 `server.crt`。签名目录和 TLS 私钥不分发。各客户端按[接入说明](../../docs/zh/guides/07-client-updates.md)操作。如果系统没有信任该证书，可把 `server.crt` 保存为专用验签虚拟环境的 `origin.crt`，把本目录的 `update-verifier` 放到该虚拟环境的 `bin/` 并赋予执行权限，然后将其路径传给 `--verifier-python`。这只为更新子进程配置信任。
