# toolUnRar 5.29.0

在自己的电脑或 NAS 上递归解压、清理下载目录、批量整理文件。Windows 桌面和网页工作台共用一套操作，Linux 也可以直接用命令行。基本解压不需要注册账号。

**请先看源包开关。默认完整解压成功后会删除源包，并继续解压新发现的压缩包。** 第一次试用，建议取消勾选「成功后删除源包」，选一个小目录点「仅扫描预览」。预览不会解压、移动或删除待处理文件。

[下载最新正式版](https://github.com/cutehighlandbarley-glitch/toolUnRar/releases/latest) · [全部发布记录](https://github.com/cutehighlandbarley-glitch/toolUnRar/releases) · [使用手册](docs/使用手册.md)

## Windows 直接下载

| 只需下载一个 EXE | 适用情况 |
| --- | --- |
| **[下载桌面版 EXE](https://github.com/cutehighlandbarley-glitch/toolUnRar/releases/latest/download/toolUnRar-Desktop.exe)** | 在独立窗口操作，需 WebView2 |
| **[下载网页启动器 EXE](https://github.com/cutehighlandbarley-glitch/toolUnRar/releases/latest/download/toolUnRar-Launcher.exe)** | 在默认浏览器中操作，使用期间保留服务窗口 |

以上链接指向最新 Windows x64 正式版。将文件放入有写入权限的独立文件夹后双击即可。程序未签名，可对照 [SHA256SUMS.txt](https://github.com/cutehighlandbarley-glitch/toolUnRar/releases/latest/download/SHA256SUMS.txt) 校验。需要启动更快的桌面版时，可选发布页中的 Desktop ZIP，完整解压并保留 `_desktop_runtime` 文件夹。

**更新方法**　工作台默认每天检查一次 GitHub 正式版。点击顶部版本号或应用图标，可以检查、跳过一个版本或关闭自动检查。5.29.0 起 Windows 用户可选择「下载并校验」→「安装并重启」。程序试运行新版并等到任务结束后重启，保留设置、密码本和数据库，在 `toolUnRar-updates` 备份原程序。5.28.0 用户可先在工作台下载 ZIP 手动更新，更早版本请从发布页下载一次。

## 选择运行方式

| 运行方式 | 如何开始 | 文件在哪台设备处理 |
| --- | --- | --- |
| Windows x64 桌面 | 双击下载的 `toolUnRar-Desktop.exe` | 本机，需要 WebView2 |
| Windows x64 网页 | 双击下载的 `toolUnRar-Launcher.exe` | 本机，浏览器自动打开 |
| 源码版 | Python 3.10 及以上，运行 `python toolUnRar.py --web` | 启动 Python 的电脑 |
| Linux 命令行 | 在下方示例中替换待扫描目录 | 当前主机 |
| SSH 原生工作台 | 在顶部「SSH 连接」配置 Linux 主机、工作台目录和下载目录 | 远端主机，连接时自动准备兼容版本 |
| 飞牛 Docker | 按 [NAS 部署说明](deploy/fnos/README.md) 配置独立挂载和端口 | NAS 容器 |

两个 Windows 便携包均自带 Python 和解压引擎，任选其一即可。拿到源码时，可按 [开发与验收](docs/开发与验收.md) 构建便携包。首次运行和升级见 [便携版使用说明](docs/便携版使用说明.md)。

同一数据目录重复启动时，桌面和网页会接回已运行的工作台。任务执行期间，请保留最先启动的服务窗口。

## 第一次解压

1. 在「批量解压」添加文件夹或压缩包，核对运行位置和目录开关。可以一次粘贴多行，关闭的子目录即使位于已开启的目录内也会跳过。
2. 点击「仅扫描预览」。右侧列出首批 200 项和预计输出位置，统计覆盖本次扫描发现的全部匹配项。多卷压缩包只列首卷，实际执行时才会知道包内是否有重名文件、密码是否可用。
3. 需要密码时，在「更多」里找到密码本，逐行添加自己有权使用的解压密码。密码本明文显示，自动去重，网页只允许追加。
4. 检查「成功后删除源包」和同名文件处理方式，点击「开始解压」。右侧可查看当前阶段、成功与失败数、输出位置及失败原因。
5. 处理失败可从「解压历史」筛选重试，中断可从「任务队列」继续。默认遇到同名文件时跳过，未完整写出会保留源包。已有文件不想被替换时请使用跳过或自动改名。

## 从源码运行

仓库随附 Windows x64 和 Linux x86-64 的 7-Zip。其他架构请安装兼容的 7-Zip，必要时用 `--seven-zip` 指定可执行文件。建议使用独立虚拟环境。基础扫描与解压使用 Python 标准库和 7-Zip，图片、视频分析及 SSH 需要额外依赖。

```sh
python -m pip install -r requirements.txt
python toolUnRar.py --self-test
python toolUnRar.py --web
```

Linux 环境可将 `python` 换成 `python3`。如果通过源码压缩包安装，先在项目目录执行 `chmod +x 7zzs 7zz`。以下示例保留源文件。

```sh
python3 toolUnRar.py /data/downloads --cli --dry-run
python3 toolUnRar.py /data/downloads --cli --keep-archives --overwrite rename
python3 toolUnRar.py --help
```

网页默认使用本机的 [127.0.0.1:8765](http://127.0.0.1:8765/)，实际地址以启动提示为准。没有独立的多用户权限管理。多人分发时请每人使用独立程序和数据目录，远程访问优先用 SSH。不要把服务端口直接暴露到公网。

## 处理范围与数据

- **批量解压**支持后缀列表、排除项、无后缀识别、分卷、嵌套解压、暂停、续跑和目录监控。默认最多跟进 8 层、1,000 个新产生的压缩包。预留足够的输出磁盘空间。
- **垃圾清理**支持拖入样本、按内容匹配、下载附带文件识别和图片预览。先核对勾选项。疑似广告或水印需要人工复查，同内容重复项清理时可能直接删除来源文件。
- **文件工具**支持按内容查重、批量改名、提取单文件夹内容、清理空目录和[整组归位](docs/使用手册.md#整组归位)。按记录撤销有条件限制，重要文件先另行备份。
- **网盘转存**按需访问外部网站和百度网盘，需要自行配置第三方连接器与授权。解析成功和转存核验是两个环节。

运行后，`config.json`、`passwords.txt`、数据库、连接信息和备份可能含有个人数据。配置示例见 [config.example.json](config.example.json)。**分享软件请使用原始 EXE 或发布 ZIP，不要压缩已运行的目录。**

## 详细说明

[使用手册](docs/使用手册.md) · [大目录复查](docs/使用手册.md#大目录复查) · [飞牛和 SSH](deploy/fnos/README.md) · [构建与验证](docs/开发与验收.md) · [变更记录](CHANGELOG.md)

项目采用 [GNU GPL v3](LICENSE)。内置 7-Zip 的上游说明、源代码链接和许可见 [第三方说明](tool_unrar/licenses/7-Zip.md)。
