# S20P / MT7986 25.12 专用构建

本目录只由 `.github/workflows/Openwrt_MT7986-25.12.yml` 使用。目标沿用种子配置中的 CLX S20P（MT7986A，`clx_s20p`）。其他机型工作流及共享 DIY 脚本不变。

## 使用

在 GitHub Actions 中选择 `Openwrt_MT7986-25.12`，先勾选 `BUILD_CONFIG_ONLY` 运行一次。下载配置产物，查看 `config-audit.txt` 中的配置差异。关键目标、无线、BPF、代理和 IPTV 组件丢失时直接失败；其余选项的变化会完整列出，需要按实际需求核对。取消勾选后才会编译并发布。

主源码默认固定到 `419ca3e139f3052a243fed30ae2795552910ac59`，可通过 `SOURCE_REF` 指定完整提交 SHA。构建使用 Ubuntu 24.04，第三方 Actions 固定到提交。第三方插件和 feeds 仍使用各自分支，`build-sources.txt` 记录本次拉取的提交及 OpenClash 内核哈希；这不保证不同日期的构建逐字节一致。

## 修复内容

- 保留 25.12 packages feed 自带的 Go 多版本工具链及 bootstrap，不再用单版本仓库覆盖。将原生默认版本设为 1.27，以满足 dae/daed、Xray 的要求，同时保留有效的 feeds 链接及 `golang1.27/host` 等版本化编译依赖。
- 使用独立 DIY 脚本，消除 PassWall 的第二份克隆；按 OpenWrt 实际生成的软件包元数据处理重复来源，包含 LuCI 动态包名及同一源码的子包。
- OpenClash ARM64 内核放入实际 rootfs overlay；仅生成配置时不下载内核。补充种子已选择的 EasyTier、TimeControl、Mini Disk Manager 源码，将 Fluent 引入放在包索引扫描之前。
- 移除共享脚本中的固定 conntrack 数值和 Qualcomm 专用修改，保留本平台上游默认值。
- 强制检查种子存在，检查 `defconfig` 后的 S20P 目标及关键功能。保留完整请求/结果差异。
- 下载文件交给构建系统校验，不再按“小于 1 KB”删除合法文件。编译失败后保留单线程详细日志和配置。
- 只发布 `profiles.json` 声明的 S20P 构建；镜像必须存在、非空、大小和 SHA256 匹配，且必须有 sysupgrade 镜像。保留镜像原名、压缩文件、manifest 和构建信息，重新生成整个产物集合的校验和。
- 每次运行/重跑使用独立 release tag，避免同一天多个构建混在一起。固件通过验证后才进入单独的发布任务，该任务才有仓库写入权限。
- 完整配置作为 artifact 保存，不再自动提交回主分支，也不再自动删除构建历史。

## 验证

本地回归测试不需要 OpenWrt 工具链：

```sh
python3 -m unittest discover -s tests -v
```

工作流另经 actionlint 检查，Shell 脚本经 Bash 语法检查和 ShellCheck 检查。完整工具链编译、实际 `defconfig` 以及启动、无线、交换机端口、硬件加速、代理/DNS、存储和升级兼容性，仍需在 GitHub Linux runner 和相应 S20P 真机上验证。静态检查通过不等于固件没有运行时问题。
