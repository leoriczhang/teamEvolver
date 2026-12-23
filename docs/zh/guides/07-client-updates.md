# te-connect 签名自动更新

`te-connect` 的便携客户端使用 [Python TUF](https://theupdateframework.readthedocs.io/en/latest/) 校验更新。管理员在中心发布签名版本，Agent 所在机器首次接入可信更新渠道后，后续不需要逐个下载 ZIP。更新只作用于同一个客户端数据目录下的便携客户端；租户 Key、连接设置、采集授权、Session 队列和回执保存在原位置。团队 Skill 发布走独立的同步渠道。

## 管理员：创建渠道并发布

在发布机的 TE 仓库中执行。签名目录和公开仓库必须分开放置。

```bash
python3 -m venv .venv-te-tuf
.venv-te-tuf/bin/python -m pip install -r scripts/te_client_tuf_requirements.txt
.venv-te-tuf/bin/python -m scripts.te_client_tuf \
  --repository /srv/te-client-releases --keys /安全目录/te-client-signing init

python3 scripts/te_client_zipapp.py te.pyz --skill-zip te-connect.zip --release 1
.venv-te-tuf/bin/python -m scripts.te_client_tuf \
  --repository /srv/te-client-releases --keys /安全目录/te-client-signing \
  publish --archive te.pyz --release 1
```

- 用只读静态站点、现有 HTTPS 反向代理或对象存储提供公开仓库下的 `metadata/` 和 `targets/`。`--repository` 对应包含两者的 HTTPS 地址，例如 `https://te.example.com/client-updates`。无需部署新的 TE API 路由，也不使用租户 Key；内网 CA 需由 Agent 本机信任。明文 HTTP 仅允许回环地址。
- 只发布公开仓库中的文件。签名私钥留在受控发布机；初始化后把 `root.pem` 离线保管，后续发布不需要它。通过独立可信渠道下发公开的 `metadata/1.root.json` 及其 SHA-256，首次接入时不要用更新站点现场下载的根文件和同站点给出的指纹相互验证。
- 每个新包使用递增的发布号，同一发布号只能对应同一份 `te.pyz`。官方离线包构建可设置 `TE_CLIENT_RELEASE`。把发布命令的 `publish --archive … --release …` 换成 `refresh` 可为当前版本续签，建议在 `timestamp.json` 的七天有效期内续签。静态站点对该文件应禁用长期缓存；同步到对象存储或 CDN 时，最后上传它，并保留已有的版本化元数据和目标文件。根元数据一年过期，过期前按 TUF 的根轮换流程发布后续版本。
- 发行版要兼容前一版及回退版的本地连接配置、授权记录和采集队列格式。

## Agent 主机：首次接入和日常检查

自动更新依赖独立的 Python 环境，普通 `te.pyz` 不依赖它。管理员可在接入时提供已经安装 `scripts/te_client_tuf_requirements.txt` 的 Python；后台检查不会运行 `pip`。该版 Python TUF 使用符号链接保存当前根，Windows 主机需要能够创建符号链接。

```bash
python3 /绝对路径/te.pyz update enable \
  --repository https://te.example.com/client-updates \
  --root /可信渠道取得/1.root.json --root-sha256 "管理员提供的SHA256" \
  --verifier-python /绝对路径/.venv-te-tuf/bin/python
python3 /绝对路径/te.pyz update check
python3 /绝对路径/te.pyz update status
```

如果原客户端没有 `update` 子命令，先手动替换或重新导入新版 `te-connect.zip`。已安装的 Hook 如果仍指向旧客户端，用新版重新运行 `configure`；停止旧采集进程，再从新版启动。无需重新输入 Key。新版确认接入后，采集进程和 `te status` 会触发后台检查，同一数据目录最多每小时一次。没有运行采集进程、也没有调用 CLI 的机器，下次启动才检查。当前轮采集结束后进程会自行切换，Hook 不发起更新请求。

客户端只运行签名校验、文件哈希和启动检查均通过的包。由 TE 管理且未被手改的 Skill 文件会使用新版内容；有上报等待重试时，文档同步会延后，以免改变重试内容。桌面应用自己管理的导入副本仍需重新导入以更新文档，App 内已打开的会话也可能需要重开。在本机能运行便携客户端且共用同一数据目录的新版 Skill 入口，会启动选中的客户端版本。

即使客户端版本未变，更新检查也会补齐已配置目录中的旧 `te-connect` 文件。只有整份目录与安装记录一致，或目录结构和各文件均能与已缓存的可信发行包核对时，才会自动更新；存在本地修改或无法确认来源时保留原件，`update status` 的 `managed_skills.skipped_paths` 会列出原因。

`update status` 显示选中的版本、上一次检查时间和结果；`update rollback` 恢复上一个版本，后续只接受更高发布号；`update disable` 暂停检查并继续使用当前版本。关闭后按原渠道重新接入会保留版本与 TUF 缓存。
