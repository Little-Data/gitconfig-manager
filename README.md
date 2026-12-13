# Git 身份与代理切换器

一个用 Python + tkinter 写的小工具，用来查看和切换全局 `.gitconfig` 里的`user.name` / `user.email` 以及 `http.proxy`，并把多组常用配置保存在程序目录的 `config.ini` 中。

## 功能

- 启动即读取并显示当前全局 `user.name`、`user.email` 与 `.gitconfig` 路径
- 在 `config.ini` 中添加、编辑、删除多组身份方案（名称 + name + email）
- 选中方案一键应用（双击也可以），立即写回全局 git 配置
- 在方案列表中用“当前”“上次使用”文字标记状态
- 方案列表右键菜单、`F5` 刷新、`Ctrl+N` 新建、`Delete` 删除（macOS 也可用 `Command+N`）
- 代理设置窗口：读取 / 设置 / 清除 git 的 `http.proxy`（http 与 https 仓库共用）
- 代理检测：列出 git 配置、环境变量以及操作系统里的代理地址，可一键填入或应用
- 常用代理方案保存在 `config.ini`，支持新增 / 编辑 / 删除 / 应用
- 优先通过 `git config --global` 读写；没装 git 时直接解析 / 编辑 `.gitconfig` 文件
- 支持高 DPI 屏幕和中文界面

## 运行

通用方式：

```bash
python3 gitconfig_manager.py
```

也可以使用启动脚本：

- Windows：双击 `run.bat`（用 `pythonw` 启动，不弹黑框）
- macOS / Linux：`sh start.sh`

只需要 Python 3.8+ 的标准库，无需第三方依赖。

### 各平台说明


| 平台    | 说明                                                                                                                          |
| ------- | ----------------------------------------------------------------------------------------------------------------------------- |
| Windows | 读写`%USERPROFILE%\.gitconfig`；代理检测读取注册表中的 Internet 选项；打开文件用系统默认程序；按系统缩放比例自适应界面        |
| macOS   | 读写`~/.gitconfig`；代理检测使用 `scutil --proxy`；打开文件用 `open` 命令；右键可用双指点击或 `Control+单击`                  |
| Linux   | 读写`~/.gitconfig`（不存在时兼容 `~/.config/git/config`）；代理检测使用环境变量和 GNOME 的 `gsettings`；打开文件用 `xdg-open` |

Linux 发行版通常需要单独安装 tkinter，例如：

```bash
# Debian / Ubuntu
sudo apt install python3-tk
# Fedora
sudo dnf install python3-tkinter
# Arch
sudo pacman -S tk
```

如果系统没有安装 git，程序会自动改为直接读写 `.gitconfig` 文本文件，功能不受影响。
`config.ini` 使用 UTF-8 编码（可带 BOM）；Windows 下写入 CRLF 换行，
macOS / Linux 下写入 LF 换行，均可用系统文本编辑器直接修改。

## 代理设置

主界面点击“代理设置”打开代理窗口：

- 顶部显示当前 git 的 `http.proxy`
- “设置代理”一栏可填写地址、用户名、密码，再“应用到 git”，或“清除代理”改为直连
- “系统与 git 检测”页列出检测到的代理来源，例如：
  - `git 配置 http.proxy`
  - `环境变量 HTTP_PROXY` / `HTTPS_PROXY` / `ALL_PROXY`
  - Windows“Internet 选项”里的代理服务器和自动配置脚本（PAC）
  - macOS 的 HTTP / HTTPS / SOCKS 代理与 PAC
  - Linux GNOME 桌面代理
- 选中检测结果后可“填入地址框”或“直接应用选中代理”
- “常用代理（config.ini）”页可保存多组代理地址（含账号密码）并快速切换

代理地址支持以下写法：

```text
127.0.0.1:7890                 相当于 http://127.0.0.1:7890
http://127.0.0.1:7890
https://proxy.example.com:8080
socks5://127.0.0.1:1080
[::1]:7890                     相当于 http://[::1]:7890
```

地址里的协议（`http://` / `https://` / `socks5://`）表示 **git 与代理之间** 使用的协议，
不决定代理哪些目标地址。git 官方只读取 `http.proxy`（以及按 URL 的 `http.<url>.proxy`），
它同时作用于 `http://` 和 `https://` 的仓库地址：

```text
git config --global http.proxy http://127.0.0.1:7890
git config --global http.proxy socks5://127.0.0.1:1080
```

两种写法都会让 http 和 https 仓库走代理，区别只是 git 用 HTTP 还是 SOCKS5 去连接代理。
`https.proxy` 不是 git 的配置项，设置了也不会生效，程序不会写入它。

“清除代理”会删除 `http.proxy` 与遗留的 `https.proxy`，不会改动 `.gitconfig` 里的其他内容。

用户名和密码可以直接填在窗口里的两个输入框，也可以写成
`http://user:pass@host:port` 粘贴到地址框（程序会自动拆分到输入框）。
特殊字符会自动进行 URL 编码，例如密码 `pa:ss` 会写成 `pa%3Ass`。

留空或填写 `none` / `direct` 表示不使用代理（直连）。
例外列表（`NO_PROXY`、ProxyOverride、GNOME ignore-hosts）不会显示，它们只是“不走代理”的地址。

## config.ini 格式

文件位于程序同目录，首次运行会自动创建。每个 `[节]` 就是一个身份方案，节名即方案名称；
`[proxy:名称]` 形式的节是代理方案。可以直接用文本编辑器修改，改完在程序里点“刷新”即可：

```ini
; Git 身份切换器配置文件
; 每个 [节] 就是一个可切换的身份方案，节名即方案名称。
; [proxy:名称] 形式的节保存常用代理方案（address = 代理地址）。

[settings]
last = 公司
last_proxy = 本地 HTTP 代理

[公司]
name = 张三
email = zhangsan@corp.example.com

[个人]
name = 张三
email = zhangsan@example.com

[proxy:本地 HTTP 代理]
address = http://127.0.0.1:7890

[proxy:公司 SOCKS5]
address = socks5://10.0.0.8:1080
username = alice
password = secret
```

- `[settings] last` / `last_proxy` 记录上次应用的身份方案和代理方案（由程序自动维护）
- 身份方案固定包含 `name` 和 `email` 两个键
- 代理方案包含 `address`，以及可选的 `username` / `password`
- 身份方案名不能是 `settings` / `default`，也不能包含 `[`、`]`
- 代理方案名不能以 `proxy:` 开头，不能包含 `[`、`]`

## 说明

- 写入的是**全局** git 配置（`git config --global`），不影响单个仓库里已有的本地配置。
- `config.ini` 会保存在程序所在目录，请把程序放在有写权限的位置。
- 修改前建议先备份 `~/.gitconfig`；程序只会改动 `[user]`、`[http]`、`[https]` 中相关的键，
  其他内容（alias、core 等）会保留。
- 程序不会自动提交或上传任何数据，所有操作都在本机完成。
