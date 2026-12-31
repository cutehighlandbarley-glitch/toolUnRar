# 飞牛 NAS 常驻部署

程序在 NAS 上直接处理文件，电脑与浏览器关闭后任务仍然继续。当前实测 x86_64；Dockerfile 使用对应架构的 Python 和 Debian 7-Zip 软件包，ARM64 可在相应设备构建，但未做 ARM64 实机验证。

## 通过 SSH 运行原生工作台

在本机工作台打开「SSH 连接 → 管理 SSH 主机」，为飞牛填写 SSH 连接信息、原生工作台目录和默认目录。原生目录可用已有上级目录下的新路径，例如 `/vol2/1000/Documents/toolUnRar/native-workspace`。目录应由 SSH 账号管理，待扫目录与原生目录需要独立。回到顶部「SSH 连接」，选择该主机和独立工作台端口，默认 18765。

连接时客户端通过 SSH 上传所需的程序版本，飞牛用系统 Python 运行。要求 Linux 和 Python 3.10 或更新版本。x86_64 可使用随程序提供的静态 7-Zip，其他架构使用飞牛系统已安装的兼容版本。应用接口通过专用 SSH 命令调用，原生服务只监听飞牛的本机地址。Docker 部署和原生部署各用自己的数据目录，可连接同一批待处理文件。新原生工作台默认关闭自动监控，防止首次接入时同时处理现有目录。

再次连接时检测版本。已有任务时延后升级，空闲时连接即可更新。程序各版本保存在原生目录的 `releases`，`data` 独立保存配置、密码本和业务记录。关闭浏览器后服务继续运行。飞牛重启后可重新连接并启动，原生目录所在存储卷需已挂载。旧容器入口可以通过留空原生目录继续使用。

图片、视频和离线中文识别组件按远端 Python 与 CPU 匹配。针对 CPython 3.11、Linux x86_64 的可选离线组件，可在客户端重新打包前下载到 `build/native-python311-wheels`。客户端仅将匹配的安装包交给远端工作台，安装目录与系统 Python 环境独立。其他环境可使用本机已安装的 Pillow 和 zxing-cpp，缺少时解压、清理规则和文件整理仍可用。

```powershell
python scripts/prepare_native_assets.py
python scripts/prepare_native_assets.py --check
```

准备脚本校验固定版本的离线依赖和中英文识别模型。运行 `python scripts/build_release.py --with-native` 将它们包含在 Windows 便携版中。安装包准备阶段需要联网，连接后可以把组件离线安装到工作台私有目录。已配置的系统 Tesseract 也可使用，Docker 镜像自带中文和英文识别。

## 版本提醒与离线安装

工作台默认每天检查 GitHub 正式版。点击版本号或应用图标可查看新版和关闭自动检查。容器不自行替换镜像或挂载目录。Linux x86-64 用户可从 [最新正式版](https://github.com/cutehighlandbarley-glitch/toolUnRar/releases/latest) 下载名称包含 `NAS-linux-amd64` 的离线 ZIP，按其中的说明导入。更新前先结束任务、备份配置，保留原 `.env` 和挂载目录。原生 SSH 连接由客户端重连时同步，无需另装容器。

## Docker 兼容部署

### 目录与运行用户

配置、下载、结果和垃圾隔离使用四个独立目录，不挂载整块磁盘或 Docker 控制接口。配置目录保存 `config.json`、密码本、数据库和下载回调密钥。镜像中仅包含程序。

1. 在飞牛启用 Docker，并为本应用创建数据、结果、隔离目录，下载目录使用原有文件夹。
2. 将项目上传到 NAS，在 `deploy/fnos` 中复制 `.env.example` 为 `.env`，填写实际路径。
3. `PUID`、`PGID` 分别填写 NAS 用户的 UID 和主组 GID，可通过 `id 用户名` 查询；所选目录需要允许该用户读写。应用不会自动更改其他文件的所有者或权限。
4. 在该目录执行 `docker compose run --rm --build toolunrar --check` 检查目录和解压工具。
5. 执行 `docker compose up -d --build` 并用 `docker compose ps` 查看状态。默认仅将容器端口发布到 NAS 本机，建议从桌面工作台的「SSH 连接」进入。也可在电脑执行以下命令并保留终端，再打开 [本机转发的工作台](http://127.0.0.1:18766/)。

```sh
ssh -N -L 127.0.0.1:18766:127.0.0.1:8765 用户名@NAS地址
```

**访问范围**　工作台没有独立的多用户登录。能打开页面的人也能读取明文密码本和操作挂载文件。确需局域网直连时，将 `.env` 的 `WEB_BIND` 设为 NAS 的具体内网地址，限制允许访问的设备，再运行 `docker compose up -d`，使用 `http://NAS地址:8765/`。不要将端口发布到公网。旧版 `.env` 中显式填写的 `0.0.0.0` 会继续生效，改为 `127.0.0.1` 后重新创建容器即可恢复仅本机访问。直接执行 `python -m tool_unrar.nas` 和 SSH 原生工作台默认只在本机监听。

已导入本地镜像时可执行 `docker compose up -d --no-build`。默认镜像名为 `toolunrar-fnos:5.29.0`。

如果 Windows 通过共享目录访问同一下载位置，可在 `.env` 设置 `DOWNLOAD_SMB_PREFIX='\\NAS\Main\Baidu'`。网页任务可继续使用这一共享路径或其子目录，服务会在已挂载的 `/downloads` 中处理。共享前缀填写对应 `DOWNLOADS_DIR` 的完整路径。

把 `DOWNLOAD_SOURCE_PREFIX` 设为宿主机上实际的下载目录后，「浏览添加」、手动粘贴和下载完成回调都会识别这个前缀。例如 `/vol2/1000/Main/Baidu/新下载` 可映射到 `/downloads/新下载`。只映射已配置的前缀，其他目录需另行挂载。已关闭的旧路径允许留在列表里，开启后才会检查。挂载变化后，旧队列需要在原目录仍可访问时才能恢复。

需要在网页中浏览和解压下载目录之外的文件时，可在 `compose.yaml` 同目录创建 `compose.override.yaml`。将 `source` 改为飞牛上的实际目录，`target` 和 `TOOL_UNRAR_EXTRA_SCAN_DIR` 填写同一个容器路径。重新创建容器后，可在「本地解压 → 浏览添加」中选择这个目录。

```yaml
services:
  toolunrar:
    environment:
      TOOL_UNRAR_EXTRA_SCAN_DIR: /Main/待处理/示例
    volumes:
      - type: bind
        source: /vol2/1000/Main/待处理/示例
        target: /Main/待处理/示例
        bind:
          create_host_path: false
```

可在 `.env` 设置 `NAS_BROWSE_START=/Main`，让「浏览添加」直接进入该容器目录。点击「上级」可回到挂载目录列表。

可从桌面或网页工作台顶部的「SSH 连接」接入飞牛。选中已保存的 SSH 主机，填写容器在飞牛上发布的服务端口（默认 8765）。两端工作台接口需兼容，SSH 服务需允许 TCP 转发。勾选「打开工作台时自动连接这台主机」可记住入口。启用主机的自动启动选项后，软件会在远端端口未响应时通过 SSH 启动已配置的 `toolunrar-nas.service`。SSH 账号需要该服务的启动权限。连上后，各功能使用飞牛上的挂载目录、密码本和历史记录。网盘转存使用远端服务环境中的 bdpan 和授权状态。

仅使用 SSH/SFTP 解压时，会优先复用目标服务器上的 7-Zip。镜像内置供 Linux x86_64 目标使用的静态 `7zzs`，启用自动安装后可上传到服务器设置中的工具安装目录。如果 SSH 账号没有可写的家目录，请填写该账号可写的绝对路径。

## 自动处理的范围

新数据目录默认启用监控和自动入队，并开启成功输出中的精确垃圾样本隔离。遇到同名输出会自动改名。第一次扫描为已有文件建立基线。后续新增或变化的压缩包会等待整组分卷稳定。出现 `.aria2` 等下载标记、空文件或中间缺卷时暂缓。

文件暂时不变并不证明下载完成。建议下载器接入下方完成回调；默认开启「成功后删除源包」，密码和完整性测试通过、输出数量与体积核对成功且没有警告后才会删源。需要保留原件时先关闭该开关。垃圾的推测识别保留预览和手动勾选，自动隔离只匹配已经学习的内容特征。

监控目录、每个目录的开关及解压选项都在同一个网页修改。监控可以关闭，自动入队可以独立关闭。停止队列后，监控不会擅自恢复已停止的执行。服务重启后，旧的中断队列需要在网页明确继续，新发现的下载继续按当前监控设置观察。

## 下载完成回调

在“文件夹监控 → NAS 常驻与下载回调”查看地址和明文密钥。下载器调用：

```text
POST http://NAS地址:8765/api/downloads/completed
Content-Type: application/json
X-Tool-Download-Key: 网页显示的回调密钥

{"path":"下载器看到的内容路径","source":"下载器名称","download_id":"任务编号"}
```

回调仅登记当前启用目录中的文件，不绕过稳定性复核，也不直接启动任意文件操作。相同来源、编号和文件版本重复通知不会重复入队；成功后源包已删除时仍能确认之前的回调。

下载器路径与本容器不同，例如下载器使用 `/vol2/1000/Main/Baidu`，本容器使用 `/downloads`，在 `.env` 的 `DOWNLOAD_SOURCE_PREFIX` 填写下载器前缀。只按完整目录边界替换，不接受越过挂载目录的路径。

项目提供 Python 3 脚本 `download-complete.py`：

```sh
python3 download-complete.py "/下载完成的内容目录" --url http://NAS地址:8765 --key-file /本地回调密钥文件 --source 下载器 --id 任务编号
```

也可以将密钥设置为下载器进程的 `TOOL_UNRAR_DOWNLOAD_KEY` 环境变量，省略 `--key-file`。qBittorrent 可配置完成后执行外部程序，内容路径和任务编号参数请以所用版本界面的占位符说明为准；不要将全部下载目录误填为单个任务的内容路径。参考：[qBittorrent 外部程序说明](https://github.com/qbittorrent/qBittorrent/wiki/External-programs-How-to)。

## 迁移已有密码和样本

在原电脑的项目根目录运行：

```sh
python -m tool_unrar.nas_seed --source dist --destination build/nas-seed
```

目标目录必须尚不存在。该命令只读原数据，通过 SQLite 一致性快照导出密码统计，并仅导出样本特征；不会复制原来的清理日志、待执行队列、账号、原文件或旧的 Windows 目录。

首次启动 NAS 服务之前，将导出的 `passwords.txt`、`password_stats.sqlite3`、`junk_library.sqlite3` 放入新的数据挂载目录。不要覆盖已经运行过的 NAS 数据目录。首次初始化会把样本隔离位置设置为 `/junk`，以后保留用户在 NAS 网页保存的设置。

## 更新与验证

- 更新应用使用 `docker compose up -d --build`，数据挂载保持不变。使用本地导入镜像时改用 `--no-build`。
- `docker compose logs --tail 100` 查看启动错误；`docker compose ps` 查看健康状态。
- 主机上的 Docker 需要正常启动，`restart: unless-stopped` 才能恢复容器。使用可选的 `toolunrar-nas.service` 时，将生产 Compose 配置及环境文件放在 `/etc/toolunrar-nas`，预先导入镜像，并根据实际存储位置填写模板的 `RequiresMountsFor`。
- `python -m unittest tests.test_nas` 验证初始化、目录边界、分卷与回调。
- `python -m tests.check_nas_container` 使用新的临时目录验证真实容器中的加密解压、隔离、删源和重启持久化，不读取实际下载目录。

Compose 配置参考：[Docker 官方服务配置](https://docs.docker.com/reference/compose-file/services/)。
