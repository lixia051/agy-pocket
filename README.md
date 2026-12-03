# AGY Pocket

AGY Pocket 是 Antigravity CLI 的第三方 Android 和网页客户端。后端运行在自己的 Linux 主机上，通过 Google Antigravity 的 [Agent Client Protocol（ACP）](https://antigravity.google/docs/cli/acp) 发起对话。Android 和浏览器可以打开同一个服务，继续服务器上的会话。

首版部署目标是 **Debian 或 Ubuntu + Tailscale**。Android 8.0 及以上可以安装 APK，也可以直接用手机或电脑的浏览器。

## 下载 Android 版

从 [GitHub Releases](https://github.com/lixia051/agy-pocket/releases) 下载 `AGY-Pocket-v1.0.0.apk`。安装包首次打开会请你填写自己的 Tailscale HTTPS 地址。

## 在自己的 Linux 主机部署

1. 安装 [Antigravity CLI](https://antigravity.google/docs/cli/install) 并确认 `agy acp --help` 能运行。安装 [Tailscale](https://tailscale.com/download/linux)，在主机和手机上以同一个 Tailscale 用户登录。在 tailnet 中启用 MagicDNS 和 HTTPS 证书。
2. 将仓库下载到主机，进入目录，安装 Python 3.9 或更高版本和 Nginx。脚本需要 systemd，并会把本机的 Antigravity CLI 独立可执行文件复制到服务目录。

   ```bash
   sudo apt update
   sudo apt install python3 nginx
   sudo bash deploy/install.sh "$(command -v agy)"
   ```

   若主机的 Tailscale 登录归属和手机不同，第二个参数可以填想授权的 Tailscale 用户登录名。后端的 Nginx 入口监听本机 `127.0.0.1:18080`。

3. 以服务用户登录一次 Google。按终端提示完成认证，CLI 凭据会保存在服务用户自己的主目录。

   ```bash
   sudo -u agy-pocket -H /opt/agy-pocket/bin/agy acp --login
   ```

4. 通过 [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve) 将入口开放给 tailnet。

   ```bash
   sudo tailscale serve --bg --https=18443 http://127.0.0.1:18080
   sudo tailscale serve status
   ```

   服务使用 Serve 提供的 Tailscale 身份，并只接受部署时授权的用户。请使用 Serve 给出的 HTTPS 地址，在 App 填入这个地址，或用浏览器打开它。例如 `https://device.example.ts.net:18443`。

## 会话与文件

- 在手机上开启对话、继续已有会话、取消生成，以及确认 ACP 发出的权限请求。模型和推理选项由当前安装的 AGY CLI 版本和账号决定。
- 会话保存在服务器的 `/var/lib/agy-pocket/data`，代理的工作目录是 `/var/lib/agy-pocket/workspace`。把项目文件放进该目录，并赋予服务用户所需权限即可操作它们。
- 登录失败时，用服务用户重新运行 `agy acp --login`。服务状态可用 `sudo systemctl status agy-pocket` 查看。模型请求使用服务器上的账号和网络出口。

## 从源码构建 APK

在 Windows 安装 PowerShell 7.2+、Python、JDK 和 Android SDK，设置 `JAVA_HOME` 和 `ANDROID_HOME`。脚本需要 SDK Platform 35 和 Build Tools 36.0.0。

```powershell
pwsh -File android/Build.ps1
```

默认生成 `android/build/AGY-Pocket-unsigned.apk`。传入 `-Keystore` 和 `-KeyAlias` 可用自己的密钥签名。也可以通过环境变量 `AGY_POCKET_SIGN_PASSWORD` 传入签名密码。
