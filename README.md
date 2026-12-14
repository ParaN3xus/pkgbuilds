# pkgbuilds

个人维护的 aarch64 PKGBUILD 集合，同时也可以直接当作 [paru](https://github.com/Morganamilo/paru)
的 PKGBUILD 仓库（`<pkg>/PKGBUILD` + `.SRCINFO`）使用。

| 包 | 说明 |
| --- | --- |
| `ilspy` | .NET 程序集浏览器/反编译器（Avalonia GUI + `ilspycmd`）。上游不发 linux-arm64 包，这里从源码构建。 |
| `wemeet-16k-page` | 腾讯会议，修复 16K 页 aarch64 内核加载问题（基于 `wemeet-bin` 加补丁）。 |
| `xwayland-satellite-pr452` | `xwayland-satellite` 的 PR #452（mixed-DPI）+ PR #548（光标修复）构建。官方仓库已有 `xwayland-satellite`，所以改名 `-pr452`（`provides`/`conflicts` 原包名）。 |

三个包都只支持 aarch64（`arch=('aarch64')`）。

## 作为 paru 的 PKGBUILD 仓库

`~/.config/paru/paru.conf`：

```ini
[pkgbuilds]
Path = /home/paran3xus/projects/arch/pkgbuilds
# 或推送后：
# Url = https://github.com/ParaN3xus/pkgbuilds.git
# SkipReview = yes
```

然后 `paru -Sya` 刷新（`Path` 方式不需要），`paru -S ilspy wemeet-16k-page xwayland-satellite-pr452`。
PKGBUILD 仓库优先于 AUR，同名还能覆盖 AUR 包。

## 新增/修改包

- 一个目录一个包，目录名 = `pkgbase` = 以后 AUR 的包名；必须有 `PKGBUILD` 和 `.SRCINFO`。
- `PKGBUILD` 引用的本地 source（patch、`.c`、`.py`、`.sh` 等）要一起提交；`pkg/`、`src/`、`*.pkg.tar.*`、下载的源码包等已在 `.gitignore`。
- 重新生成 `.SRCINFO`：`(cd <pkg> && makepkg --printsrcinfo > .SRCINFO)`。
- 本地跑 lint/构建检查（可选，需要 [prek](https://github.com/j178/prek) 或 pre-commit）：
  `prek run --all-files`，其中 `pkglint-build` 在 manual stage，可用 `prek run --stage manual --all-files`。

## CI（GitHub Actions，`.github/workflows/test.yml`）

- 所有包是 aarch64-only，所以 CI 跑在 `ubuntu-24.04-arm` runner 的
  `menci/archlinuxarm:base-devel`（Arch Linux ARM）容器里（镜像 tag 已 pin，过期了手动升级）。
  注意 GitHub 的 arm64 runner 只对 **public** 仓库免费。
- 对改动的包跑 prek 的全部 hook：`pkglint`（静态检查）、`pkglint-build`（`makepkg` 实际构建并检查产物）、`shellcheck`、workflow 的 `actionlint`/`zizmor`、`validate_configs.py`。
- `ilspy` 的 makedepends 里有 AUR 包 `dotnet-sdk-bin`，`prek` action 在 ilspy 有改动时会先从 AUR 构建安装它；其余依赖都在 Arch Linux ARM 仓库里，由 `makepkg -s` 安装。

## 自动更新版本（只给 ilspy 配了 nvchecker）

- `nvchecker.toml` 跟踪 `icsharpcode/ILSpy` 的最新 GitHub release tag；`.github/workflows/hourly.yml` 每小时（及 push 到 `master` 时）跑 `pkgreleaser.py`，有新版就更新 `pkgver`/`pkgrel`、`_commit`、校验和与 `.SRCINFO`，并开一个 auto-merge PR。
- 需要仓库 secret `PAT`（fine-grained token，对本仓库有 Contents + Pull requests 写权限）；没配时该工作流打印一条 notice 并跳过。
- `wemeet-16k-page`（跟踪腾讯 CDN 的 .deb）和 `xwayland-satellite-pr452`（故意 pin 了 PR commit）手工维护，豁免在 `validate_configs.py` 的 `MANUAL_PACKAGES` 里。

## 发布到 AUR（目前停用）

AUR 暂时关闭注册，本仓库还没号。所以 `.github/workflows/deploy.yml` 保留了完整的 subtree 推送逻辑
（对每个包目录执行 `git subtree push --prefix=<pkg> ssh://aur@aur.archlinux.org/<pkg>.git`），
但只挂了 `workflow_dispatch` 手动触发，push/schedule 触发被注释掉了。

等有 AUR 账号后：
1. 在 aur.archlinux.org 账号里添加 SSH 公钥；
2. 在 GitHub 仓库 Settings → Secrets and variables → Actions 添加 `AUR_SSH_PRIVATE_KEY`（对应私钥）；
3. 恢复 `deploy.yml` 的 `on:` 里的 `push`/`schedule` 触发（见文件内注释），或者手动运行该 workflow。
   新包首次推送会自动创建 AUR 仓库。

注意 AUR 要求 pkgbase 与 AUR 仓库名一致，所以目录名（= pkgbase）就是发布后的 AUR 包名。

## 致谢

CI / nvchecker / deploy 的工作流与脚本（`pkgreleaser.py`、`validate_configs.py`、`.github/actions/`）
改编自 [jmelahman/PKGBUILDs-template](https://github.com/jmelahman/PKGBUILDs-template)（MIT，见 `LICENSE`）。
