# AegisServerPanel

把一台 Ubuntu 变成可以用浏览器完全操控的服务器：默认只读监控，在服务器本机执行一条命令解锁后，就等同拿到该主机的 root shell。

- **零前端构建**：原生 JavaScript + 一个 CSS 文件，克隆即可运行
- **双模式安全模型**：公网模式只读，内网模式完全控制，模式只能在本机命令切换
- **安全中心**（1.4.0）：TOTP 二次认证、Agent 令牌作用域、活跃会话管理、统一审计日志，一个页面集中管控
- **真终端**：基于 PTY 的网页终端，不是命令回显模拟
- **Agent 接入**：一条 HTTP 请求执行一条命令，让本地脚本 / AI Agent 直接接管服务器；多令牌 + 作用域（只读 / 自定义白名单）
- **常驻应用**：把长期运行的命令交给面板托管，脱离会话活着、崩溃自动拉起
- **快捷设置**：开机自启体检、运行参数调整、配置备份迁移，全部在面板里完成
- **重度优化**：慢操作全部下线程池（单个慢请求不再冻结面板）、后台标签页停止轮询、断网有提示、大目录不卡界面
- **工业战术风界面**（1.5.0）：碳黑基底 + 单一点缀色 + 切角几何 + 等宽数据排版，纯 CSS 纹理，零外部资源，可离线打开
- **平台化**（2.0）：可选多用户 RBAC、应用市场、PWA 可安装、双语骨架（导航 / 常用按钮 / 登录页已翻译，其余文案以中文为主，覆盖率见 `tools/i18n_coverage.py`）、命令面板（`Ctrl / ⌘ + K`）、自诊断包、自包含 API 文档（`/api/docs`）
- **运维扩展**（2.0）：定时任务、备份（本地 + rclone 远程）、系统更新、Docker、防火墙、反代 / 证书、数据库只读、SSH 公钥、网络工具，全部调用宿主机 CLI，**不新增任何 Python 运行时依赖**
- **低能耗**（2.0）：指标落 SQLite（1h / 1d / 30d / 365d）、阈值告警、低功耗模式（采样 2s → 10s）、RAPL 功耗读数、后台标签页零重绘

当前版本 `2.0`（内容 = 外包 2.0.1：1.6.0 + 2.0.0 + 2.0.1 累积；版本号按本仓库口径归一为 `2.0`）。

---

## 一、双模式设计

面板把「看」和「改」彻底拆成两档，默认永远停在安全的一档。

| | 公网模式（默认） | 内网模式 |
|---|---|---|
| 切换方式 | —— | **只能在服务器本机**执行 `serverpanel --enable-internal` |
| 界面入口 | 无任何切换按钮 | 无任何切换按钮 |
| 概览 / 性能监控 / 日志 | ✅ 只读 | ✅ |
| 存储 / 进程 / 服务 列表 | ✅ 只读 | ✅ |
| 网页终端 | ❌ | ✅ 完整 root shell |
| 文件读写 / 上传下载 | ❌ | ✅ |
| 进程发信号 / 调优先级 | ❌ | ✅ |
| 服务启停 / 开机自启 | ❌ | ✅ |
| 挂载 / 卸载 | ❌ | ✅ |
| 重启 / 关机 | ❌ | ✅ |
| 应用与端口发现 | ❌ | ✅ |
| 常驻应用（托管进程 / 常用操作 / 代码片段） | ❌ | ✅ |
| 快捷设置（自启体检 / 参数调整 / 备份迁移） | ❌ | ✅ |
| Agent 接入（远程执行命令） | ❌ | ✅ |

设计要点：

1. **模式只由服务器端命令决定**。面板自身不暴露任何切模式接口，即使页面被攻破也无法自行提权。
2. **配置热加载**。模式写在配置文件里，服务进程按配置文件的**指纹（mtime_ns / 大小 / inode 三元组）**自动重载，同一秒内的改动也不会漏；切换无需重启服务、无需刷新页面，前端通过指标轮询感知变化后自动重排界面。
3. **降级即断连**。从内网切回公网时，正在运行的网页终端会被服务端主动终止，Agent 令牌立即失效，受限于内网模式的标签页自动关闭。

---

## 二、功能

### 概览
系统静态信息（发行版 / 内核 / 架构 / CPU 型号与核心数 / 内存与 Swap 总量 / 运行时长）、实时资源卡片、监听地址、当前模式与权限提示。

### 性能监控
CPU 总体与单核占用、频率、负载（1/5/15 分钟）、内存与 Swap、磁盘读写速率与根分区占用、网络收发速率、CPU 温度、进程与线程数，并绘制一段滚动历史曲线。

### 网页终端
服务端分配真实 PTY，前端用 xterm.js 渲染，支持窗口自适应（fit）、窗口尺寸同步（`TIOCSWINSZ`）、清屏与断线重连，等价于直接 SSH 到服务器。仅在中断开内网模式时会被强制终止。

### 控制台 / 日志
`journalctl` 日志（可按单元、优先级、行数过滤）、`dmesg` 内核环形缓冲、`/var/log` 下文本日志文件的列举与跟随查看。

### 存储空间
块设备与分区列表（`lsblk`）、挂载点与容量占用、目录体积统计（`du`）、S.M.A.R.T. 健康信息（`smartctl`，本机安装时可用）、挂载与卸载。

### 进程管理
进程列表（按 CPU / 内存 / PID 排序）、单个进程详情与环境、发送信号（TERM / KILL / HUP / USR1…）、调整 nice 值。

### 服务管理
systemd 服务列表与状态、启停 / 重启 / 重载、开机自启开关、mask / unmask、按单元查看日志。

### 应用与端口
扫描本机所有 TCP 监听端口，按**进程**聚合，回答「这台机器上跑了几个应用、分别监听哪个 IP 和端口」：
- 列出应用名、PID、运行用户、内存占用、命令行
- 每个监听端口给出**可直接点击的访问链接**
- 监听 `0.0.0.0` / `::` 时自动替换为服务器的局域网 IP，避免给出点不开的地址
- 监听 `127.0.0.1` 的标记「仅本机」，不生成无效链接
- 数据库 / Redis / Kafka / VNC 等端口识别为「非 Web 服务」，不生成误导链接
- `443` / `8443` 等端口自动使用 `https://`

### 常驻应用（持久化运行进程）
把一条需要长期运行的命令交给面板托管，**脱离浏览器会话活着**：

- **真正的持久化**：托管进程用 `start_new_session` 独立成会话组，关掉浏览器、断开终端、网络抖动都不会中断；面板自身升级重启也不会连带杀死它
- **崩溃自动拉起**：按策略重启（`never` / `on-failure` / `always`），可配重启间隔与「5 分钟内最多重启次数」，超过上限标记 `failed` 并停止重试，避免崩溃循环把机器拖垮
- **输出可追溯**：`stdout`/`stderr` **由子进程直接追加**到 `logs/apps/<名称>.log`（不再经过面板管道），页面按字节偏移增量跟随，断线重连不丢历史；也可一键清空。超过上限时就地截断保留尾部（rename 轮转会打断子进程正在写的 inode，故不采用）
- **先试后启**：注册后默认不启动，点「试运行」跑 6 秒抓输出，确认命令与工作目录正确再正式保活
- **开机自启**：勾选 `autostart` 的应用在面板启动 2 秒后被拉起；无 systemd 环境配合 `panel-supervisor.sh` 即实现容器重启后自动恢复
- **面板全挂也能救火**：`serverpanel --apps list/start/stop/restart/logs/remove` 直接在服务器本机操作，不依赖服务进程

注册表在 `/etc/serverpanel/apps.json`（0600，原子替换），与配置分离，升级面板不会丢。

### 常用操作（一键任务）
把"经常要敲的一长串命令"变成一张卡片：资源总览、磁盘占用排行、大文件排查、inode 检查、日志检索、端口占用查询、连通性与 HTTP 探测、面板状态与重启……

- **声明式，不是命令输入框**：任务模板写死在 `app/tasks.py`，只有声明了参数的任务才接受输入，且输入必须匹配白名单正则（默认 `[\w./:@=,\- ]`），`;` `|` `$()` 反引号一律拒绝
- **危险任务要二次确认**：清理 `/tmp`、重启面板等标记 `danger` 的任务弹出确认框
- **能力自适应**：依赖 `systemd` / `journalctl` / `dmesg` / `ss` 的任务按实际探测结果自动置灰
- **执行即审计**：下游仍是 `shell.run`（超时 + 512KB 截断），并记录最近 30 次执行（任务、参数、退出码、耗时）
- **CLI 同样可用**：`serverpanel --recipe list` / `--recipe run <任务ID> [参数=值]`

### 代码 / 命令片段库
AI Agent 与本地脚本接入时反复要用的代码一次给全，并**按当前面板地址实时渲染**：

- 分类：Agent 接入（curl / bash `sp()` / Python / PowerShell / 本机管理命令）、终端常用、Docker、面板运维、开发调试
- `{{endpoint}}`、`{{base_url}}`、`{{shell}}` 等占位符由服务端用当前请求填充，复制出来直接能跑；不再出现 `192.168.1.10` 这种要手工替换的假地址
- 令牌默认渲染为 `YOUR_TOKEN`，只有点「显示」才回填真实令牌；带依赖（`jq`/`docker`/`ss`）的片段会标注出来
- 非破坏性的 bash 片段支持面板内一键运行，通道与审计和 `/api/terminal/exec` 完全一致

### 快捷设置（设置页 · 快捷设置 tab）
把过去只能 SSH 上去改的东西收敛成卡片：

- **开机自启体检**：把「设备 → 守护 → 面板 → 常驻应用 → 设备保活」5 截链路逐段探测，标出通/断/需手工，并对断点给出可一键复制的处方（Termux:Boot 脚本、容器 crontab 命令）。Android 宿主侧的两截改不到，如实标注为「需手工」，不假装能改
- **容器 crontab 一键兜底**：写入 `@reboot` 拉起守护，流程是「备份 → 去重 → 原子写 → 读回校验 → 失败回滚」，绝不留半截 crontab；也可一键移除
- **守护状态与恢复**：显示托管方式（systemd / 守护脚本）、PID、健康检查，支持一键重启面板与按当前配置重装守护
- **可调参数**（改完即生效，无需改源码）：常驻应用日志与面板日志上限、登录会话时长、失败锁定阈值与时长、常驻应用全局自启开关
- **时间与时区**：切时区（systemd 走 `timedatectl`，容器直接写 `/etc/timezone` + `/etc/localtime`）；NTP 开关在无 systemd 环境自动置灰并说明原因
- **反向代理与来源白名单**：`trust_proxy` 开关（含伪造 XFF 绕过锁定的风险提示）+ WebSocket 放行来源
- **日志白名单目录**：保存前自检——若会让 `/etc/shadow` 进入可读范围或包含系统关键目录，直接拒绝
- **监听地址 / 端口**：重建守护产物 + 后台重启 + 失败回滚，页面自动跳转到新地址
- **备份与迁移**：导出配置（默认剔除密码哈希与 Agent 令牌）、就地备份（保留最近 10 份）、导入合并（凭据始终以本机为准）

### 文件管理
目录浏览、在线查看与编辑（2 MB 上限）、新建 / 重命名 / 复制 / 删除、下载与上传、按名称搜索、分区占用概览。`/`、`/etc`、`/usr`、`/boot` 等系统关键目录被列入保护名单，禁止删除。

在此基础上的增强：

- **批量操作**：勾选多文件（或全选）后一键批量删除
- **上传体验**：逐文件进度条、拖拽到列表即可上传、支持整目录上传（保留子目录结构）、「覆盖同名」默认关闭，冲突文件会被明确列出而不是静默覆盖
- **解压**：zip / tar / tar.gz / tgz / tar.bz2 / tar.xz 一键解压到同级同名目录；tar 成员路径逐个校验，拒绝写出目标目录（Python 3.12+ 直接启用官方 `filter="data"`）
- **从 URL 拉取**：粘贴 http/https 直链直接下载到当前目录（1GB 上限，失败不留半截文件）——装个软件包不用再开终端敲 wget
- **权限修改**：单文件 / 递归修改八进制权限（受保护目录除外）
- **编辑器**：未保存关闭会确认；Ctrl/Cmd+S 保存；保存带**纳秒级** mtime 乐观锁——编辑期间文件被其他进程改过时拒绝静默覆盖，可确认后强制覆盖（同时兼容秒级时间戳的旧客户端/外部脚本）
- **浏览增强**：点表头按名称/大小/时间排序、隐藏文件开关、目录一键「查看大小」（du）、图片直接预览、手机上自动隐藏权限/所有者列

### Agent 接入
给本地脚本和 AI Agent 用的入口：`POST /api/terminal/exec` + `X-Agent-Token`。令牌可分 `full` / `readonly` 作用域、限定命令前缀、设有效期，明文只在创建时显示一次。详见下文「Agent 接入」。

### 设置
修改面板密码、查看当前模式、Agent 令牌状态与运行环境信息。

### 运维（2.0 · 「运维」页）
- **定时任务**：读写 crontab，面板管理的行放在独立标记区块里（写前备份、去重、读回校验）
- **备份**：本地 `tar.gz`（可指定目录与排除规则），远程通过 `rclone` 上传（先列已配远端 → 上传 → 回读校验）；本地文件可下载 / 删除
- **系统更新**：列出 apt 可升级包与安全更新数量，一键升级（需确认令牌）
- **Docker**：容器 / 镜像列表、容器日志、启停重启、删除（删除需确认令牌）
- **防火墙**：`ufw` / `iptables` 状态与规则只读展示；放开 / 收紧端口需确认令牌
- **反代 / 证书**：识别 nginx / caddy / apache 站点与证书到期天数，配置测试后重载
- **数据库**：只读探测（sqlite / mysql / postgres 的版本、库列表、大小），**不提供任意 SQL 执行**
- **SSH 公钥**：`authorized_keys` 增删，严格校验公钥格式，原子写回
- **网络工具**：`ping` / `traceroute` / `dig` / `curl -I`，目标白名单校验、超时受控
- **会话录制**：可选开启，终端输出与人机输入写成 asciinema v2（JSONL），面板内按时间回放，也能 `asciinema play`；文件 `0600`、单文件体积上限、文件名严格校验

### 平台化（2.0 · 「平台」页）
- **多用户 RBAC（可选）**：`users` 为空时保持「单密码 = admin」的兼容模式；建用户后按 `admin / operator / viewer` 三档限制写操作
- **应用市场**：`app/market.json` 内置常用服务模板，一键带出常驻应用注册表单
- **PWA**：`manifest.webmanifest` + `sw.js`，可安装到桌面 / 手机
- **多语言**：`static/i18n/*.json`，中英切换（`ui.locale` 落 prefs）
- **命令面板**：`Ctrl / ⌘ + K` 模糊搜索页面与操作
- **自诊断包**：`GET /api/panel/diagnostics` 汇总版本、能力探测与最近错误（脱敏）
- **API 文档**：`/api/docs` 自包含页面 + `/api/openapi.json`，不依赖任何 CDN

---

## 三、架构
### 技术栈

| 层 | 选型 | 说明 |
|---|---|---|
| Web 框架 | FastAPI + Uvicorn | 原生支持 WebSocket 与异步子进程 |
| 系统采集 | psutil | CPU / 内存 / 磁盘 / 网络 / 进程 / 连接 |
| 系统操作 | subprocess（异步） | 统一封装 `systemctl` / `journalctl` / `lsblk` / `du` 等 |
| 终端 | pty + xterm.js | 服务端伪终端，前端渲染 |
| 前端 | 原生 JS / CSS | 无构建步骤，无框架，无 npm |
| 部署 | systemd / 内置守护 | root 运行；无 systemd 环境（容器/PRoot）自动降级为 supervisor 脚本 |

### 目录结构

```
AegisServerPanel/
├── app/
│   ├── main.py               # 应用入口、路由挂载、安全响应头、CLI 与启动横幅
│   ├── config.py             # 配置持久化、密码哈希、运行模式、Agent 令牌
│   ├── auth.py               # 会话管理、各类鉴权依赖（含 WebSocket 与 Origin 校验）
│   ├── apps.py               # 常驻应用：注册表 + 进程守护（拉起/重启/日志/自启）
│   ├── prefs.py              # 快捷设置：可调参数的默认值、范围校验与热加载
│   ├── boot.py               # 开机自启链路体检 + crontab 安全写入 + 时区/日志清理
│   ├── tasks.py              # 常用操作：内置任务模板 + 参数校验
│   ├── snippets.py           # 代码/命令片段库：模板与渲染上下文
│   ├── metrics.py            # 性能采样器（2s 一次，保留 120 点历史）
│   ├── shell.py              # 命令执行封装：超时保护 + 输出截断
│   ├── manage.py             # 生命周期管理：install / start / stop / status / update / apps
│   ├── utils.py              # 跨平台小工具
│   └── routes/
│       ├── auth_routes.py    # 初始化 / 登录 / 登出 / 改密
│       ├── system_routes.py  # 系统信息、指标、历史、网络、能力探测、电源
│       ├── storage_routes.py # 磁盘、挂载、目录体积、S.M.A.R.T.
│       ├── process_routes.py # 进程列表、详情、信号、nice
│       ├── service_routes.py # systemd 服务管理
│       ├── log_routes.py     # journal / dmesg / 日志白名单文件
│       ├── file_routes.py    # 文件浏览、读写、上传下载、搜索
│       ├── terminal_routes.py# PTY WebSocket 终端 + 一次性命令执行
│       ├── app_routes.py     # 应用与端口发现（只读）
│       ├── apps_routes.py    # 常驻应用管理（/api/panel/apps）
│       ├── tasks_routes.py   # 常用操作（/api/panel/tasks）
│       ├── panel_routes.py   # 快捷设置（/api/panel/*：体检、prefs、日志、时区、监听、备份）
│       ├── snippets_routes.py# 代码片段库（/api/snippets）
│       └── agent_routes.py   # Agent 令牌管理、接入信息、执行审计
├── static/
│   ├── index.html            # 单页骨架（登录页 + 主界面）
│   ├── app.js                # 全部前端逻辑：路由、视图、多标签、终端、模式适配
│   ├── style.css             # 全站样式
│   └── vendor/               # xterm.js 与 fit 插件（本地内置，不依赖 CDN）
├── tests/                    # pytest：鉴权、模式门禁、日志白名单、常驻应用、任务与片段
├── scripts/
│   ├── make-offline-bundle.sh  # 制作离线安装包（代码 + 依赖 wheels）
│   ├── smoke_apps.py         # 常驻应用冒烟脚本（开发机可跑，验证守护与日志）
│   ├── smoke_optimizations.py# 深度优化冒烟：起真服务走 HTTP 验证钳制/热加载/逃逸/白名单
│   └── verify-apps.sh        # 服务器端常驻应用生命周期自检（不停面板）
├── install.sh                # 安装引导（环境检查 + venv + 依赖），其余交给 serverpanel --install
├── run.sh                    # 前台快速启动（调试用）
├── requirements.txt          # 直接依赖（~= 兼容约束）
└── constraints.txt           # 锁定版本：经过验证的依赖组合
```

### 分层与请求链路

```mermaid
flowchart TB
    subgraph Browser["浏览器（局域网内任意设备）"]
        UI["static/app.js<br/>侧边栏 · 多标签 · 各视图"]
        XT["xterm.js"]
    end

    subgraph Server["FastAPI 服务进程（systemd, root）"]
        MW["安全响应头中间件<br/>无 API 文档暴露"]
        AUTH["auth.py<br/>会话 / 模式 / Agent 令牌三层鉴权"]
        subgraph Routes["routes/* 业务路由"]
            R1["system · storage · process"]
            R2["service · log · file"]
            R3["terminal / WS · apps · agent"]
        end
        SHELL["shell.py<br/>异步子进程 + 超时 + 512KB 截断"]
        CFG["config.py<br/>配置热加载（指纹）"]
        MET["metrics.py<br/>周期采样"]
    end

    subgraph Host["Ubuntu 主机"]
        PSUTIL["psutil / /proc / /sys"]
        CMDS["systemctl · journalctl<br/>lsblk · du · smartctl"]
        PTY["PTY → /bin/bash"]
    end

    UI -->|"HTTP JSON（轮询）"| MW
    XT -->|"WebSocket 终端流"| MW
    MW --> AUTH --> Routes
    R1 --> PSUTIL
    R2 --> CMDS
    R3 --> PTY
    Routes --> SHELL --> CMDS
    Routes --> MET --> PSUTIL
    AUTH --> CFG
```

一次典型请求：浏览器带 `sp_session` Cookie 发起 HTTP 请求 → 中间件补安全响应头 → 路由级依赖做鉴权 → 业务逻辑通过 `psutil` 或 `shell.run()` 取数据 → 返回 JSON。敏感路由在鉴权依赖里额外校验当前模式。

### 权限模型（三层）

1. **身份层**：`require_auth` —— 校验会话 Cookie。密码用 PBKDF2-HMAC-SHA256（**600,000 轮** + 16 字节随机盐，1.4.0 起）存储，会话有效期默认 12 小时（可在快捷设置里改），Cookie 为 HttpOnly。
2. **模式层**：`require_internal` —— 在身份层之上要求当前处于内网模式，否则 403。所有写操作与敏感读操作都挂在它下面。
3. **令牌层**：`require_exec_auth` —— 供命令执行接口使用，接受「面板会话」或「Agent 令牌」两种身份，且同样要求内网模式；令牌比对用 `hmac.compare_digest` 防时序侧信道。

前端还有一道**展示层过滤**：内网专属视图在公网模式下不出现在导航里，手动改 URL 也会被路由守卫弹回概览。这只是体验层，真正的拦截在服务端。

### 实时数据通道

| 场景 | 通道 | 说明 |
|---|---|---|
| 性能指标 | HTTP 轮询 | 前端定时拉取 `/api/system/metrics`；每次轮询顺带同步当前模式，实现模式切换的界面自适应 |
| 网页终端 | WebSocket | 双向二进制流，PTY 到浏览器直连；另有协程监视模式变化，一旦降级立即终止会话 |
| 日志跟随 | HTTP 轮询 | 按 tail 行数拉取增量 |

采样器由 FastAPI lifespan 启动，每 2 秒采集一次并写入 120 点的环形缓冲，新打开页面时可直接回填历史曲线。

### 常驻应用进程模型

面板自己就是被守护的单进程（systemd 或 `panel-supervisor.sh`），因此"托管应用"的关键是**把应用进程的生命周期与面板进程解耦**，同时又不能在面板退出后留下孤儿：

```
panel-supervisor.sh / systemd
        └── 面板进程（FastAPI，root）
              ├── AppSupervisor（每 1.5s 回收 + 按策略重启）
              │     └── 托管应用…  start_new_session=True ⇒ 独立会话组
              │                     stdout/stderr → 直接追加 logs/apps/<名称>.log（不建管道）
              │                     PID → logs/apps/<名称>.pid（跨面板实例交接）
              └── /api/panel/apps/*（全部要求内网模式）
```

- **升级不断服**：升级 / 重启前 CLI 先写一个带 TTL 的**交接标记**（`<注册表目录>/.apps-survive`），面板 lifespan 退出时读到它就不结束托管应用；新实例启动时按每个应用的 `logs/apps/<名称>.pid` 认领仍在运行的那些（校验命令行防 PID 复用），既不重复拉起也不留孤儿。`serverpanel --stop` 会清掉标记并结束应用——「停面板 = 停应用」的语义不变
- **停止即收尾**：`serverpanel --stop` / 面板 lifespan 退出时显式结束所有托管进程（含它们 fork 的子进程），避免无人认领的孤儿
- **重启可对账**：pidfile 与注册表都在磁盘上，新实例启动时 `adopt_all()` 按 pidfile 认领（命令行不匹配就清掉，防 PID 被复用后误管别人的进程），CLI `--apps list` 也按注册表反查命令行。内存态（重启计数、日志偏移）确实会丢，但不会因此误拉起第二份
- **递归防护**：注册时拒绝把面板自身命令（`-m app.main`）作为托管应用，否则会出现「应用重启 → 面板重启 → 应用重启」的雪崩

---

## 四、安装、升级与运维

### 安装

要求：Linux（Ubuntu / Debian 系优先）+ Python 3.10+。有 systemd 时自动注册系统服务；无 systemd 的容器 / PRoot 环境自动改用内置守护脚本。

```bash
git clone https://github.com/DataBaseC/AegisServerPanel.git
cd AegisServerPanel
sudo bash install.sh
```

安装脚本只做引导（检查 Python ≥ 3.10 → 建 `.venv` → 按 `constraints.txt` 锁定版本装依赖），其余动作统一交给 `serverpanel --install`：生成 `/usr/local/bin/serverpanel` → 写入 VERSION 标记与安装元数据 → 有 systemd 注册 `serverpanel.service`（User=root，开机自启，默认 `0.0.0.0:8787`），无 systemd 生成 `panel-supervisor.sh` 守护（崩溃 3 秒拉起、flock 单实例、日志自动轮转）→ 启动并做健康检查。

自定义监听：

```bash
sudo SERVERPANEL_HOST=0.0.0.0 SERVERPANEL_PORT=9000 bash install.sh
```

不用 systemd、只想前台调试：

```bash
./run.sh --port 8787
```

同一台机器跑多套（或把状态放到别处）：`serverpanel --config /path/to/config.json`（等价于 `SERVERPANEL_CONFIG=...`）。
它在**创建配置单例之前**解析，审计、指标库、应用注册表这些状态目录全部跟随配置文件所在目录，互不混写。唯一例外是回收站——root 部署固定在 `/var/lib/serverpanel/trash`（可能几个 GB，不塞 `/etc`），非 root 才退到配置目录旁；要单独指定用 `SERVERPANEL_TRASH_DIR`。

### 外部命令依赖（2.0 起可选）

2.0 的运维扩展**没有新增任何 Python 依赖**：能力来自宿主机命令，探测不到就隐藏对应面板，其余功能不受影响。

| 能力 | 需要的命令 | 缺失时 |
|---|---|---|
| 定时任务 | `crontab` | 定时任务面板提示不可用 |
| 备份 | `tar`；远程备份另需 `rclone` | 远程备份入口隐藏 |
| 系统更新 | `apt-get` / `apt` | 仅 Debian / Ubuntu 可用，其他发行版隐藏 |
| Docker | `docker` | 面板隐藏 |
| 防火墙 | `ufw` / `iptables` / `nft` | 只展示探测到的那个 |
| 反代 / 证书 | `nginx`、`caddy`、`apachectl`、`openssl` | 隐藏对应站点 / 证书信息 |
| 数据库 | `sqlite3`、`mysql`、`psql` | 隐藏对应类型的探测 |
| 网络工具 | `ping`、`traceroute`、`dig`、`curl` | 缺哪个就隐藏哪个按钮 |

### 离线安装（无网络环境）

适用场景：目标机无法访问 PyPI/GitHub（内网隔离、网络受限的移动设备等）。原理是在有网的机器上把**代码 + 全部依赖 wheel** 打成一个包，目标机解包后完全本地安装。

**第 1 步：联网机器上制作离线包**

```bash
git clone https://github.com/DataBaseC/AegisServerPanel.git
cd AegisServerPanel
scripts/make-offline-bundle.sh          # 为当前机器平台打包
```

为**其他架构/Python 版本**的机器打包（wheel 与平台绑定，需透传参数），例如在 x86 电脑上为 aarch64 + Python 3.12 的设备打包：

```bash
scripts/make-offline-bundle.sh \
  --platform manylinux2014_aarch64 --python-version 3.12 \
  --implementation cp --abi cp312
```

得到 `AegisServerPanel-offline.tar.gz`（约 20~40MB），通过 U 盘 / scp / 局域网传输到目标机。

**第 2 步：目标机安装（全程无网络）**

```bash
tar xzf AegisServerPanel-offline.tar.gz
cd AegisServerPanel-offline
sudo bash install.sh
```

`install.sh` 检测到包内的 `wheels/` 目录会自动切换为 `pip install --no-index` 本地安装，后续的 `serverpanel --install/--update` 也同样优先使用本地 wheels。

**前提与注意**：

- 目标机必须预装 `python3`（≥3.10）与 `python3-venv`——它们是系统包，离线包不含。Ubuntu 24.04 自带 3.12；若缺 venv 模块，需在系统离线安装介质里补装
- wheel 与目标机的 **架构 + Python 版本** 双重绑定，交叉打包时两个参数都要对准
- 无网络环境下 `serverpanel --update`（git 拉取）不可用，会安全中止且不影响运行中的服务；离线升级方式：重新制作离线包 → 解包覆盖代码目录（配置在 `/etc/serverpanel/`，不受影响）→ `serverpanel --restart`

安装后打开 `http://<服务器IP>:8787`，首次访问会引导设置面板密码。

部署完成后建议跑一次常驻应用自检（不打扰现有服务，只做一个心跳应用的完整生命周期）：

```bash
bash scripts/verify-apps.sh            # 默认检查 /root/aegis/AegisServerPanel
```

再跑一遍深度冒烟（22 项，自己起独立实例在 8899，不碰生产配置）：

```bash
SERVERPANEL_SMOKE_WORK=/tmp/sp-smoke SERVERPANEL_SMOKE_PORT=8899 \
  .venv/bin/python scripts/smoke_optimizations.py
```

> ⚠️ `SERVERPANEL_SMOKE_WORK` **必须显式指定在仓库之外**。它的默认值是代码根目录下的 `.smoke-work`，会撞上「面板自身配置目录 / 代码目录禁止通过文件管理写入」这条规则，导致 12 / 12b / 12c / 13 / 15 五条用例返回 403 假失败——那是产品语义生效，不是缺陷。

### 日常运维（一条命令搞定）

```bash
serverpanel --status         # 运行状态 + 健康检查 + 版本标记
serverpanel --start          # 启动（systemd 或守护脚本自动二选一）
serverpanel --stop           # 停止（终止整个守护进程组，并收走托管应用）
serverpanel --restart        # 重启
journalctl -u serverpanel -f # systemd 环境查看日志
tail -f panel.log            # 无 systemd 环境查看日志
```

常驻应用与常用操作的命令行入口（面板不可用时也能救火）：

```bash
serverpanel --apps list                       # 列出常驻应用 + 运行状态 + PID
serverpanel --apps start frpc                 # 启动（独立会话，输出写入 logs/apps/）
serverpanel --apps stop frpc                  # 停止（含它自己 fork 的子进程）
serverpanel --apps restart frpc
serverpanel --apps logs frpc                   # 打印最近 120 行运行日志
serverpanel --apps remove frpc                 # 停止并删除托管配置
serverpanel --recipe list                      # 列出所有内置常用操作
serverpanel --recipe run net-ping target=1.1.1.1
```

> **面板停止 = 托管应用一并停止**（`--stop`、Ctrl-C、崩溃都算），避免留下无人认领的孤儿。
>
> **面板升级 / 重启 = 托管应用不中断**（2.0 起）：`--restart` 前 CLI 写一个带 TTL 的交接标记
> （`<配置目录>/.apps-survive`，180 秒过期），退出中的面板读到它就跳过收进程；新实例启动时按
> `logs/apps/<名称>.pid` 认领仍在跑的那些（会校验进程命令行，防 PID 被内核复用后误杀别人的进程），
> 既不重复拉起也不留孤儿。`--stop` 会先清掉标记，语义不变。
>
> 注意：从**旧版本第一次**升级上来时，旧代码还不认识这套协议，托管应用会被停一次、再由自启拉起；
> 从第二次重启起才真正无损。

### 升级

配置文件（`/etc/serverpanel/config.json`）在应用目录之外，任何升级方式都不会碰它。git 部署一条命令完成升级：

```bash
sudo serverpanel --update                # 跟随 origin/main
sudo serverpanel --update --update-ref origin/main   # 显式指定分支/标签/commit
```

升级流程内置多重保护：自动备份配置 → `git fetch`（网络失败立即中止，服务不受影响）→ 仓库有本地改动时默认中止（`--force` 自动 stash）→ 装依赖失败自动回退代码 → 重启 → `/healthz` 健康检查并断言版本 → **检查不过自动回滚旧版本并重启**。升级全程旧服务照常运行，直到新版本健康检查通过。

关于那道"断言版本"的检查：`/healthz` **只对本机回环**请求返回 `version`（远端仍是 `{"ok": true}`，不外泄指纹），而升级是从 `127.0.0.1` 探的，所以「新版本没起来、旧进程还在应答」现在真的会被判失败并回滚——2.0 之前这个断言恒真，等于没校验。

会话存在 `sessions.json` 里，**重启后仍然有效**，不需要重新登录；只有轮换配置或手动踢出会话才会失效。

写脚本调用它时要知道的副作用：

- **exec 通道会断 5~15 秒**（面板 TERM → 守护拉起 → 健康检查通过），客户端要重试 + 退避，别把一次 exec 当原子操作
- **托管应用不中断**（机制见上一节），新面板需要 1~2 秒认领；认领时发现进程已死的，按各应用的 `restart` 策略处理
- `static/*` 有更新时前端会在下次刷新拿到新版（Service Worker 走 network-first）

> zip / 快照安装（目录无 `.git`）无法增量升级，`--update` 会给出迁移指引：克隆新目录 → 复用配置 → 停旧起新。

### 从压缩包 / 内网直传部署（GitHub 不可达，或要先做影子预检）

设备拉不到 GitHub、但开发机与设备在同一内网时，走「本机起 HTTP + 目标机 `curl`」：500KB 的包秒级传完，比 base64 分块走 exec 快一个量级。

```bash
# 1) 开发机：导出指定提交并算校验和，然后起临时 HTTP（用完就关）
git archive --format=tar.gz -o aegis-<ref>.tar.gz <ref>
sha256sum aegis-<ref>.tar.gz
python -m http.server 8899 --bind 0.0.0.0 --directory .

# 2) 目标机：拉取 + 校验（不一致就别往下走）
curl -fsS --max-time 60 -o /root/deploy-tmp/aegis.tar.gz http://<开发机IP>:8899/aegis-<ref>.tar.gz
echo "<上一步的 sha256>  /root/deploy-tmp/aegis.tar.gz" | sha256sum -c -
```

**先做影子预检**（隔离目录里把新代码跑起来，确认能启动再动生产）：

```bash
rm -rf /tmp/sp-pre /tmp/sp-pre-conf /tmp/sp-pre-apps
mkdir -p /tmp/sp-pre /tmp/sp-pre-conf /tmp/sp-pre-apps
tar xzf /root/deploy-tmp/aegis.tar.gz -C /tmp/sp-pre
cp /etc/serverpanel/config.json /tmp/sp-pre-conf/config.json && chmod 600 /tmp/sp-pre-conf/config.json
cd /tmp/sp-pre
SERVERPANEL_CONFIG=/tmp/sp-pre-conf/config.json \
SERVERPANEL_APPS_DIR=/tmp/sp-pre-apps \
SERVERPANEL_METRICS_DB=/tmp/sp-pre-conf/metrics.db \
  setsid nohup /root/aegis/AegisServerPanel/.venv/bin/python -m app.main \
    --host 127.0.0.1 --port 8899 > /tmp/sp-pre.log 2>&1 &
sleep 6 && curl -s http://127.0.0.1:8899/healthz    # 期望 {"ok":true,"version":"2.0"}
```

> ⚠️ `SERVERPANEL_APPS_DIR` 与 `SERVERPANEL_METRICS_DB` **必须隔离到生产之外**：新代码启动时会按注册表接管托管进程，若共用生产注册表，影子实例退出时会把线上应用一起收走。

生产落盘（备份 → 覆盖 → 记账 → 重启）：

```bash
cd /root/aegis/AegisServerPanel
BK=/root/deploy-backup; TS=$(date +%Y%m%d-%H%M%S); mkdir -p $BK
tar czf $BK/code-$TS.tar.gz --exclude=.venv --exclude=.git --exclude=panel.log --exclude=logs .
cp -a /etc/serverpanel/config.json $BK/config-$TS.json

tar xzf /root/deploy-tmp/aegis.tar.gz --overwrite -C /root/aegis/AegisServerPanel
.venv/bin/python -m compileall -q app                      # 语法级冒烟
git add -A && git commit -m "deploy: <ref>"                # 设备侧记账，--show-version 才准
( setsid nohup serverpanel --restart >/tmp/restart.log 2>&1 & )   # 必须后台化，否则响应被自己切断
```

落盘校验：目标机 `git write-tree` 应与开发机 `git rev-parse <ref>^{tree}` **完全一致**（逐字节，比逐个比文件可靠）。

回滚：`git reset --hard <旧提交>` 或解包 `$BK/code-$TS.tar.gz`，再 `serverpanel --restart`；配置用同名 `config-*.json`。

### 自启动与持久化（容器 / PRoot / Termux 部署必读）

PRoot 容器有一条决定一切的特性：`proot-distro` 默认带 **`--kill-on-exit`**——
登录会话退出时，容器内**所有**进程（包括后台化的、nohup 的）都会被杀。
持久化方案必须围绕这一点设计，任何"在会话里 `&` 后台化然后退出"的启动方式都会静默失败。

#### 推荐方案：登录即拉起（实测有效，最简单）

在容器 `/root/.bashrc` 末尾装一段幂等的自启动块（装好后**每次登录容器自动拉起面板**，已运行则跳过）：

```bash
grep -q "serverpanel autostart" /root/.bashrc || cat >> /root/.bashrc << 'EOF'

# >>> serverpanel autostart >>>
service cron start >/dev/null 2>&1
if ! pgrep -f panel-supervisor >/dev/null 2>&1 && ! pgrep -f "python -m app.main" >/dev/null 2>&1; then
  ( setsid nohup /root/aegis/AegisServerPanel/panel-supervisor.sh >/dev/null 2>&1 & )
fi
# <<< serverpanel autostart <<<
EOF
```

行为：登录容器 → cron 启动（看门兜底生效）→ 没在跑的面板被守护拉起；你正常使用 shell，
互不干扰。退出容器时面板随会话停止（`--kill-on-exit`，改不了），下次登录自动恢复。

#### 会话存活期间的四层兜底

| 层 | 机制 | 自愈速度 |
|---|---|---|
| 1 | `panel-supervisor.sh` while 循环：面板进程崩溃立即拉起 | ~1 秒 |
| 2 | `--restart` 自愈：TERM 面板后若守护不在运行，自动补位启动守护 | 秒级 |
| 3 | crontab 每分钟看门行（`serverpanel-watchdog` 标记）：守护死亡后 cron 补拉 | ≤60 秒 |
| 4 | crontab `@reboot`（`serverpanel-supervisor` 标记）：容器重启后拉起守护 | 容器启动时 |

看门与 @reboot 依赖 cron 守护在运行；两者都靠脚本内 `flock -n` 幂等，不会重复拉起。
面板「设置 → 快捷设置 → 开机自启体检」会逐段检查这条链并给出修复按钮。

#### 日常操作命令

```bash
serverpanel --status                    # 面板运行状态、守护 PID
serverpanel --restart                   # 重启面板（保证返回后守护在岗，挂了会补位）
serverpanel --stop                      # 停止面板（守护一并停止）
serverpanel --update --update-ref origin/main   # 从 GitHub 升级（详见下文通道说明）

serverpanel --apps list                 # 常驻应用：状态一览
serverpanel --apps start 名称           # 启动（stop / restart / logs / remove 同理）
```

#### 面板没起来怎么排查

1. 打开面板「设置 → 快捷设置 → 开机自启体检」，哪一截断了一目了然
2. 容器内看守护与进程：`pgrep -af panel-supervisor`、`pgrep -af app.main`
3. 看日志：`tail -40 /root/aegis/AegisServerPanel/panel.log`
4. 手动拉起：重新登录容器即可（.bashrc 自动处理）；或 `serverpanel --start`
5. 守护脚本本身丢失（如快照安装切分支被 checkout 删掉）：`serverpanel --install`
   重新生成；较新版本在 `--restart` / `--update` 时会自动补生成

#### 升级 / 部署代码的两条通道

GitHub 可达时：面板「设置 → 面板升级」一键升级（自动备份、失败回滚），或 `serverpanel --update`。

GitHub fetch 不稳时（TLS 中途断开，`ls-remote` 能通不代表 `fetch` 能通），
走**局域网 bundle 通道**——在任一能连通服务器的机器上：

```bash
# 本机（与服务器同局域网）：
git bundle create aegis-main.bundle main
python -m http.server 8000          # 在 bundle 所在目录起临时服务

# 服务器容器内：
wget -O /root/aegis/aegis-main.bundle http://<本机IP>:8000/aegis-main.bundle
cd /root/aegis/AegisServerPanel
git fetch /root/aegis/aegis-main.bundle main:refs/remotes/origin/main
git checkout -B main origin/main
serverpanel --restart
```

注意事项：
- 快照式安装（仓库只有一个本地提交）切到官方历史时，`panel-supervisor.sh`
  等运行时生成物会被 checkout 删除，随后 `serverpanel --install` 重新生成即可
  （新版 `--update` / `--restart` 会自动补生成）
- 远程操作一律不要用 `pkill -f` 杀面板——命令文本会被自身匹配（用精确 PID 或
  `serverpanel` 命令族）

#### 可选：Termux:Boot（手机重启后全自动，无需人工登录）

装 Termux:Boot APP（F-Droid / GitHub 源，Play 版不可用）后创建 `~/.termux/boot/start-panel.sh`：

```bash
#!/data/data/com.termux/files/usr/bin/sh
termux-wake-lock
proot-distro login ubuntu -- bash -c "service cron start; exec /root/aegis/AegisServerPanel/panel-supervisor.sh"
```

**关键：脚本里用 `exec` 让守护占住会话前台，绝不能加 `&` 或 nohup**——
后台化启动会让会话立刻退出，`--kill-on-exit` 把刚拉起的一切全部带走。
另给 Termux 关闭电池优化、允许后台运行。

### 模式与令牌管理命令

全部命令都打印结果后立即退出，可安全地在服务器本机执行。

```bash
serverpanel --show-mode             # 查看当前模式
serverpanel --enable-internal       # 激活内网模式（完全控制）
serverpanel --disable-internal      # 关闭内网模式（回到只读）

serverpanel --set-password 新密码    # 重置面板密码（忘记密码时用）

serverpanel --agent-token           # 新建一个 full 作用域令牌（明文只显示这一次）
serverpanel --show-agent-token      # 列出令牌：id / 名称 / 作用域 / 过期时间（磁盘只存哈希，取不回明文）
serverpanel --revoke-agent-token    # 吊销**全部** Agent 令牌，旧令牌立即失效
serverpanel --show-version          # 版本与部署来源
```

---

## 六、Agent 接入

让本地脚本或 AI Agent 像登录服务器一样执行命令，不需要维持交互式会话。

**准备**（内网模式下）：

```bash
serverpanel --enable-internal    # Agent 通道只在完全控制模式下开放
serverpanel --agent-token        # 新建 full 作用域令牌，明文只显示这一次
```

令牌有两条获取路径：

| 方式 | 作用域 | 适用 |
|---|---|---|
| `serverpanel --agent-token`（CLI） | `full` | 快速接入；等同 root |
| 面板「安全中心 → Agent 令牌」 | `full` / `readonly`，可**限定命令前缀**、设**有效期**、随时单独吊销 | 长期运行的自动化，按最小权限发 |

两种方式都**只存 SHA-256 哈希**：明文仅在创建那一瞬间显示，丢了只能重建。想知道有哪些令牌，用 `serverpanel --show-agent-token` 或面板列表（只有 id / 名称 / 作用域 / 过期时间）。

**调用契约**

```
POST /api/terminal/exec
X-Agent-Token: <令牌>            # 也支持 Authorization: Bearer <令牌>
                                 # 注意：HTTP 接口不接受 ?token= 查询参数（仅 WebSocket 兼容保留）
Content-Type: application/json

{"command": "systemctl restart nginx", "cwd": "/opt", "timeout": 60}

→ {"code": 0, "stdout": "...", "stderr": "..."}
```

`command` 必填，`timeout` 取值 1~600 秒（默认 60），`code` 为命令退出码；**负数表示被信号终止**（`-15` = SIGTERM，通常是超时后进程组被收走，或命令自己被 `pkill` 误伤）。

**示例**

```bash
# curl
curl -sS -X POST 'http://192.168.1.10:8787/api/terminal/exec' \
  -H 'X-Agent-Token: <令牌>' -H 'Content-Type: application/json' \
  -d '{"command":"uname -a && df -h"}'

# bash：包装成命令行工具，像 SSH 一样用（需要 jq）
export SP_URL='http://192.168.1.10:8787/api/terminal/exec'
export SP_TOKEN='<令牌>'
sp() {
  jq -n --arg c "$*" '{command:$c, timeout:600}' \
    | curl -sS -X POST "$SP_URL" -H "X-Agent-Token: $SP_TOKEN" \
        -H 'Content-Type: application/json' --data @- \
    | jq -r '.stdout, .stderr'
}
sp systemctl status nginx
```

**调用纪律（都是踩过的坑）**

- **一次 exec 不是原子操作**：`serverpanel --restart` / `--update` 会 TERM 面板，通道断 5~15 秒。客户端要「重试 + 退避」，别把一串有顺序依赖的动作塞进同一个请求。
- **长任务不要占着 exec**：`timeout` 到点会向进程组发 TERM，连带杀掉这次请求 fork 出来的子进程。真·长任务用 `setsid nohup <cmd> > /tmp/x.log 2>&1 &` 后台化，再按日志轮询——面板重启也打断不了它。
- **输出会被截断**：`stdout` / `stderr` 各最多回传 512KB（超出部分边读边丢，不会把面板撑爆）。需要全量就先落盘，再用 `tail` / `read_log` 分段取。
- **要保活的东西交给托管应用**：`serverpanel --apps start <名称>` 拉起的进程独立成组、有 pidfile、面板升级时不中断，比在 exec 里 `nohup` 更可控（面板能看到状态、能重启它、能收走它 fork 的子进程）。
- **命令按 shell 执行**（`sh -c`），需要指定目录用 `cwd`，不传则继承面板进程的 cwd。
- 别用 `pkill -f <关键字>` 清理进程：exec 的 shell 自身命令行就含这个关键字，会把自己也杀掉（`code=-15`）。按 `/proc/*/cmdline` 精确匹配 argv 更稳。

**判定服务活着 / 当前版本**

```bash
curl -sS http://<服务器IP>:8787/healthz    # {"ok":true} —— 远端不返回版本，避免暴露指纹
curl -sS http://127.0.0.1:8787/healthz     # 服务器本机上才有 version 字段
serverpanel --show-version                 # 面板版本 + 部署来源（设备侧代码版本）
```

**安全约束**

- 令牌仅在内网模式下有效：一旦 `--disable-internal`，所有 Agent 请求立即 403
- 令牌以 **SHA-256 哈希**存在 0600 的配置文件里，可随时新建、单独吊销或设有效期；吊销 / 过期后立即 401
- `readonly` 作用域的令牌跑不了写操作、`sudo`，也读不到 `/proc/<pid>/root|cwd|fd` 这类魔法链接指向的文件
- 令牌请放环境变量或 0600 文件，别写进命令行历史、更不要提交进仓库（面板自己也只在创建时显示一次）
- 所有经由此接口执行的命令都会记入审计（来源标记为 Agent、来源 IP、命令、退出码、耗时），可在「Agent 接入」页面查看

---

## 七、HTTP 接口一览

除 `/`, `/healthz`, `/static/*` 外，全部接口在 `/api` 下，默认要求登录。标记 🔒 的接口额外要求内网模式。

| 模块 | 接口 | 说明 |
|---|---|---|
| 认证 | `GET /api/auth/status`、`POST /api/auth/setup`、`POST /api/auth/login`、`POST /api/auth/logout`、`POST /api/auth/password` | 会话与密码 |
| 系统 | `GET /api/system/info`、`/metrics`、`/history`、`/processes`、`/network`、`/capabilities` | 信息、指标、能力探测 |
| 系统 | `POST /api/system/power` 🔒 | 重启 / 关机（需 `confirm=CONFIRM`） |
| 存储 | `GET /api/storage/overview`、`/dirsize`、`/mounts`、`/smart` | 磁盘与挂载信息 |
| 存储 | `POST /api/storage/mount`、`/unmount` 🔒 | 挂载管理 |
| 进程 | `GET /api/processes`、`GET /api/processes/{pid}` | 列表与详情 |
| 进程 | `POST /api/processes/{pid}/signal`、`/nice` 🔒 | 信号与优先级 |
| 服务 | `GET /api/services`、`/{name}`、`/{name}/logs` | 服务列表、详情、日志 |
| 服务 | `POST /api/services/{name}/action` 🔒 | 启停 / 自启 / mask |
| 日志 | `GET /api/logs/sources`、`/journal`、`/dmesg`、`/tail`、`/file` | 日志读取 |
| 文件 | `GET /api/files/roots`、`/list`、`/stat`、`/read`、`/download`、`/search`、`/usage` 🔒 | 浏览、读取、下载 |
| 文件 | `POST /api/files/write`、`/mkdir`、`/rename`、`/copy`、`/delete`、`/upload`、`/move`、`/archive` 🔒 | 写入与变更（含批量移动 / 打包） |
| 终端 | `GET /api/terminal/info` 🔒 | 终端与运行环境信息 |
| 终端 | `POST /api/terminal/exec` 🔒 | 一次性命令执行（面板会话或 Agent 令牌） |
| 终端 | `WS /api/terminal/ws` 🔒 | 交互式 PTY 终端 |
| 应用 | `GET /api/apps` 🔒 | 监听端口 → 应用与访问链接（只读发现） |
| 常驻应用 | `GET/POST /api/panel/apps` 🔒 | 托管应用列表 / 注册（注册不自动启动） |
| 常驻应用 | `GET/PUT/DELETE /api/panel/apps/{id}` 🔒 | 详情 / 改配置 / 删除（运行中需先停止） |
| 常驻应用 | `POST /api/panel/apps/{id}/start\|stop\|restart` 🔒 | 生命周期控制 |
| 常驻应用 | `POST /api/panel/apps/{id}/probe` 🔒 | 试运行若干秒抓输出（校验配置） |
| 常驻应用 | `GET /api/panel/apps/{id}/logs`、`DELETE …/logs` 🔒 | 增量读日志（`offset`/`lines`）/ 清空 |
| 常驻应用 | `GET /api/panel/apps/{id}/check-port` 🔒 | 端口占用提示（仅提示，不阻断） |
| 常用操作 | `GET /api/panel/tasks` 🔒 | 内置任务清单 + 最近执行记录 |
| 常用操作 | `POST /api/panel/tasks/{id}/run` 🔒 | 执行任务（参数白名单校验） |
| 安全中心 | `GET /api/panel/security`、`/security/checkup`、`/audit/log`、`/sessions`、`POST /audit/export`、`/sessions/revoke`、`/sessions/revoke-others` 🔒 | 安全摘要、一键巡检、审计查询/导出、会话管理 |
| 安全中心 | `GET/POST/DELETE /api/agent/tokens` 🔒 | Agent 多令牌管理（作用域 / 过期） |
| 安全中心 | `GET /api/auth/totp/status`、`POST /api/auth/totp/setup\|enable\|disable\|recovery-codes` | TOTP 二次认证（登录态） |
| 文件 | `GET /api/files/trash`、`POST /trash/restore\|purge\|purge-all` 🔒 | 回收站（覆盖写 / 删除的自动备份） |
| 常用操作 | `GET/DELETE /api/panel/tasks/recent` 🔒 | 执行记录查询 / 清空 |
| 代码片段 | `GET /api/snippets`、`/{id}` 🔒 | 按当前地址渲染片段；`reveal_token=1` 才回填令牌 |
| 快捷设置 | `GET /api/panel/boot` 🔒 | 自启链路体检（只读，含平台/容器/Termux 判定） |
| 快捷设置 | `POST/DELETE /api/panel/boot/cron` 🔒 | 容器 crontab `@reboot` 写入 / 移除（备份 + 去重 + 读回校验 + 回滚） |
| 快捷设置 | `GET /api/panel/boot/guardian`、`POST …/restart`、`POST …/repair` 🔒 | 守护状态 / 重启面板 / 重装守护 |
| 快捷设置 | `GET/PUT /api/panel/prefs` 🔒 | 可调参数的说明与读写（越界拒绝） |
| 快捷设置 | `POST /api/panel/logs/trim` 🔒 | 面板与应用日志按上限截断 |
| 快捷设置 | `GET/POST /api/panel/timezone` 🔒 | 时区查询与切换（含 NTP） |
| 快捷设置 | `GET/POST /api/panel/listen` 🔒 | 监听地址查询与变更（重建守护 + 回滚） |
| 快捷设置 | `GET /api/panel/config/export`、`POST /import`、`POST /backup`、`GET /config/backups` 🔒 | 配置导出 / 导入 / 就地备份 |
| 快捷设置 | `GET /api/panel/audit` 🔒 | 设置类、常驻应用与常用操作的合并审计时间线 |
| Agent | `GET /api/agent/info` 🔒 | 令牌状态、接入信息、执行审计 |
| Agent | `POST /api/agent/token`、`DELETE /api/agent/token` 🔒 | 生成 / 轮换、吊销令牌 |
| 运维 · 定时任务 | `GET/POST /api/panel/maintenance/cron` 🔒 | 读 / 写面板管理的 crontab 区块 |
| 运维 · 备份 | `GET/POST /api/panel/maintenance/backups`、`GET …/remotes`、`POST …/{name}/upload`、`DELETE …/{name}` 🔒 | 本地备份、远端列表、rclone 上传、删除 |
| 运维 · 系统更新 | `GET /api/panel/maintenance/updates`、`POST …/updates/apply` 🔒 | 可升级包列表 / 执行升级（需确认令牌） |
| 运维 · Docker | `GET /api/panel/infra/docker/containers`、`/images`、`/containers/{cid}/logs`、`POST …/action`、`DELETE /containers/{cid}` 🔒 | 列表、日志、生命周期（删除需确认令牌） |
| 运维 · 防火墙 | `GET /api/panel/infra/firewall`、`POST /firewall/{action}` 🔒 | 规则只读 / 放开收紧（需确认令牌） |
| 运维 · 反代 | `GET /api/panel/infra/proxy`、`/proxy/certificates`、`POST /proxy/reload` 🔒 | 站点、证书到期、测试并重载 |
| 运维 · 数据库 | `GET /api/panel/infra/databases`、`POST /databases/probe` 🔒 | 只读探测 |
| 运维 · SSH | `GET/POST/DELETE /api/panel/infra/ssh/keys` 🔒 | 公钥增删 |
| 运维 · 网络工具 | `POST /api/panel/infra/net/tool` 🔒 | ping / traceroute / dig / curl -I |
| 会话录制 | `GET /api/panel/recordings`、`GET/DELETE /api/panel/recordings/{name}` 🔒 | 列表、回放数据、删除 |
| 平台 · 用户 | `GET/POST /api/panel/users`、`PUT/DELETE /api/panel/users/{id}` 🔒 | 多用户 RBAC（admin） |
| 平台 · 市场 | `GET /api/panel/market`、`POST /market/{id}/install` 🔒 | 模板列表 / 安装（生成常驻应用） |
| 平台 · 诊断 | `GET /api/panel/diagnostics` 🔒 | 自诊断包 |
| 平台 · 文档 | `GET /api/docs`、`GET /api/openapi.json` 🔒 | 自包含 API 文档 |

---

## 八、配置与数据

- 配置文件：root 运行时为 `/etc/serverpanel/config.json`，普通用户为 `~/.config/serverpanel/config.json`，权限固定 `0600`
- 可用 `SERVERPANEL_CONFIG` 环境变量或 `--config` 指定路径；它在**启动前**解析，审计目录、指标库、应用注册表等状态都跟随配置文件所在目录（回收站例外：root 部署固定在 `/var/lib/serverpanel/trash`，要改就用 `SERVERPANEL_TRASH_DIR`）
- 内容包含：密码哈希与盐、会话签名密钥、当前模式与切换时间、Agent 令牌（只存 SHA-256 哈希，明文仅在创建时显示一次）
- 常驻应用注册表：与配置文件同目录的 `apps.json`（权限 `0600`，原子替换写盘）；可用
  `SERVERPANEL_APPS_DIR` 指定独立目录（测试与多实例部署用）
- 进程交接凭据：`<注册表目录>/logs/apps/<应用名>.pid`（原子替换写盘）。面板升级后，新实例靠它认领上一个实例拉起的进程
- 常驻应用日志：`<注册表目录>/logs/apps/<应用名>.log`。输出由子进程**直接追加**，超过 `logs.app_max_bytes` 时**就地截断**保留尾部，不再生成 `.log.1`（rename 轮转会切断子进程正在写的 inode）
- 快捷设置写在 `config.json` 的 `prefs` 命名空间（在「设置 → 快捷设置」里改即写入）：

  ```jsonc
  {
    "prefs": {
      "autostart": { "apps_enabled": true },              // 常驻应用全局自启开关
      "logs": { "app_max_bytes": 4194304, "panel_max_bytes": 10485760 },
      "session": { "ttl_hours": 12 },                     // 登录会话有效期
      "security": {
        "max_failures": 5, "lockout_seconds": 60,         // 防爆破
        "trust_proxy": false, "allowed_origins": [],      // 同时写回顶层同名键
        "log_dirs": ["/var/log"],
        "trash_max_bytes": 1073741824                    // 回收站水位（64MiB–10GiB）
      },
      "notify": {
        "webhook_url": "",                                // http/https，留空关闭
        "on_task_fail": false, "on_lockout": false        // 任务失败 / 登录锁定推送
      },
      "power": { "save_mode": false },                     // 低功耗：指标采样 2s → 10s
      "alerts": {                                          // M2 阈值告警（超阈值推 Webhook）
        "enabled": false, "cpu_percent": 90, "mem_percent": 90, "disk_percent": 90,
        "temp_c": 85, "load1": 8.0,                        // 0 = 关闭该项
        "for_seconds": 60, "silence_minutes": 30           // 持续多久才告警 / 告警后静默
      },
      "terminal": {
        "idle_timeout_minutes": 30,                        // 0 = 不限制
        "record_sessions": false, "record_max_mb": 50      // asciinema v2 会话录制
      },
      "backup": { "dir": "" },                             // 运维备份目录，空 = 配置目录下 backups/
      "ui": { "locale": "zh-CN" },                         // zh-CN / en-US
      "listen": { "host": "0.0.0.0", "port": 8787 }       // 以 install.json 为准，需重启生效
    }
  }
  ```

  这些值全部按配置文件指纹热加载：改完立即生效，不需要重启面板（`listen.*` 除外）；
  手工写坏的值会回落到默认值而不是让面板起不来。就地备份在 `<配置目录>/backups/*.zip`（保留最近 10 份）

启用 HTTPS（自行准备证书）：

```bash
serverpanel --host 0.0.0.0 --port 8787 --ssl-certfile /path/cert.pem --ssl-keyfile /path/key.pem
```

---

## 九、安全说明

这个面板等价于把 root shell 挂到网络上，请务必只在可信网络中使用。

- **不要暴露到公网**。默认监听 `0.0.0.0:8787` 且使用 HTTP；如需外网访问，请放在反向代理 + HTTPS + 鉴权之后（反向代理后请在配置文件设置 `"trust_proxy": true`，同时通过 `allowed_origins` 放行代理域名，否则日志页与终端的来源判定会失真）
- **确认令牌（2.0）**：重启 / 关机、删除容器、防火墙写、反代重载、系统升级、配置导入、常驻应用删除等破坏性操作要求一次性 `X-Confirm-Token`（2 分钟有效、动作绑定、进程级密钥），误点或跨站构造的请求不会直接生效
- **写盘符号链接防护（2.0）**：文件写入用 `O_NOFOLLOW` 打开，拒绝经由符号链接写到保护目录之外
- **升级完整性（2.0）**：`SHA256SUMS` 覆盖全部发布文件；升级前校验，`python3 tools/gen_sha256sums.py --check` 可在 CI 或本地复核
- **会话录制（2.0）**：文件权限 `0600`、目录 `0700`，默认关闭；API 只接受 `YYYYmmdd-HHMMSS-xxxxxx.cast` 形式的文件名，不能穿越目录
- **依赖审计（2.0）**：CI 执行 `pip-audit`，Dependabot 每周检查 Python 与 GitHub Actions 依赖
- **限制来源**，例如只放行内网网段：
  ```bash
  ufw allow from 192.168.0.0/16 to any port 8787 proto tcp
  ```
- **用完就关**：内网模式是临时授权，操作完执行 `serverpanel --disable-internal`
- **妥善保管 Agent 令牌**，不要提交进版本库或粘贴到公开场合；1.4.0 起令牌按「名称 + 作用域」管理，请按最小权限签发（只读令牌只能执行查看类命令），可疑令牌在「安全中心」单独吊销，不必全场轮换
- **custom 作用域不支持 shell 元字符**：创建「自定义前缀白名单」令牌时请注意，命令中若含 `$()`、反引号、`>`、`>>`、`<`、`*`、`?`、单个 `&`、换行等元字符会被直接拒绝（返回 403）。这是有意的收紧（元字符会改变命令结构，静态分析不出真实语义），不是故障；含元字符的命令请改用 full 作用域令牌或改写成不含元字符的形式
- **事件通知是可选的外发通道**：配置 `notify.webhook_url` 后，任务失败 / 登录锁定会把事件 POST 到该地址。地址必须是 http/https，并与「从 URL 拉取」共用同一套 SSRF 校验（默认拒绝回环/私网；内网 Webhook 需显式设置 `fetch_allow_private`）。发送失败只写审计 `notify_failed`，不影响正常操作
- **回收站水位可调**：`security.trash_max_bytes` 默认 1GiB（范围 64MiB–10GiB），超过后在安全中心与概览页提示清理
- **开启二次认证**：公网部署建议在「安全中心」启用 TOTP（密码 + 6 位动态码），并妥善保管恢复码
- **从 1.3.1 及更早版本升级**：会话令牌改为哈希存储，**浏览器需要重新登录一次**；既有 Agent 令牌会被自动迁移为一条 full 作用域的「默认令牌（迁移自旧版）」，无需重签（迁移后 `serverpanel --show-agent-token` 只能看到元数据，看不到明文）
- **配置备份不含凭据**：密码哈希、Agent 令牌、TOTP 密钥与 2FA 启用状态都不在导出包里（`include_secrets=1` 也只带本机既有的那部分）。换机恢复后需要重新签发令牌、重新绑定二次认证
- **审计查询只回溯文件尾部**：单日 JSONL 超过 8MB 时，面板查询不会翻更早的记录（可用 `q`/`action` 缩小范围，或直接在服务器上看 `/etc/serverpanel/audit/` 下的 JSONL）
- **日志白名单**：日志接口只能读取白名单目录（默认 `/var/log`，可在配置文件用 `log_dirs` 数组扩展）。无论服务是否以 root 运行，白名单外一律拒绝
- 日志白名单**不接受**敏感目录（`/etc`、`/root`、`/proc`、`/sys`、`/dev`、`/run`、`/boot`、`/var/lib`、`/var/backups` 及其包含关系）与隐藏目录（`.ssh`、`.config` 等）。这条判定在「写参数 / 导入配置 / 读日志」三处都生效，无法绕过
- 已内置的防护：无 API 文档暴露、`nosniff` / `DENY` / `no-referrer` / 加固 CSP / `Permissions-Policy` / HSTS、接口响应 `no-store`、WebSocket 跨站 Origin 校验、状态变更请求同源校验、系统关键目录删除与下载保护、命令执行超时与输出截断、HTTPS 部署时 Cookie 自动加 `Secure`、登录失败指数退避锁定（持久化）、远程拉取 SSRF 防护、会话与令牌哈希化存储、统一审计日志
- 已知取舍：WebSocket 的 `?token=` 查询参数方式便于脚本调用，但令牌可能进入中间层日志，敏感环境请只用请求头传令牌（HTTP 接口已不再接受查询参数传令牌）；首次部署密码未设置时，局域网内先到者可完成初始化，装完请立即设置强密码并启用二次认证

---

## 十、更新记录

### 2.1 性能与可靠性（2026-12，未发布）

版本号仍记 `2.0`，这一轮的目标是**长期运行**：跑一年不慢、不瞎、不被拖死。

- **采集与查询分离**：`/api/system/metrics`、`/api/processes`、网络接口不再"每个请求现场采样"，改由后台采集器按周期发布快照，读接口只做过滤/排序/拷贝。同时修复了"请求节奏污染历史曲线"（5 个标签页 ≈ 每秒 2.5 次重复采样，速率出现 0 或翻倍）。快照过期时响应带 `stale` + `age`，**前端顶栏会显示「⚠ 数据延迟 Ns」**，进程页同时禁用「结束/强制」——过期这么久的 PID 可能已被系统复用，按旧行发信号会杀错进程。
- **执行闸门**：`shell.run` 分级（cheap 8 并发 / heavy 2 并发，排队 15 秒超时），同一命令在多个标签页间 single-flight 复用；`du`/`find`/打包不再是"多点几次就把 CPU 占满"。
- **指标分层存储**：1h 用原始采样、30d 用 1 分钟汇总、400d/2y 用 1 小时汇总（存和与计数，不丢精度口径）；分层保留 + `incremental_vacuum`，库体积不再只涨不落。
- **能力矩阵**（`app/capabilities.py`）：151 个端点的「权限/角色/是否需确认令牌」收敛成一份声明，启动时自检——**加了新端点却忘了声明会告警**（设 `SERVERPANEL_STRICT_CAPABILITIES=1` 直接拒绝启动）。此前同一语义散落在 4 处，已经漂移过（operator 能读 `/etc/shadow`）。
- **读根守卫补齐**：非 admin 只能读 `files.read_roots` 之内（默认空 = 一律拒绝）。这一轮补上了最后一条漏网路径 `/api/storage/dirsize`（原先只要求登录，且 `path` 默认 `/`，一句话就能全盘 `du`），并改为必填 + 仅内网模式可用。
- **会话生命周期**：绝对 TTL（默认 168h，滑动续期不能突破）+ 单账号并发上限（默认 10）；撤销/禁用账号后会话立即失效（不再回退到顶层密码哈希）。
- **保留策略与自检**：审计 200MB/180d、回收站配额、临时文件 24h、终端录制；新增 `/readyz`、`/api/panel/selfcheck`（设置页「运行面板自检」按钮）、事件循环卡顿监控、**自我看门狗**（采集器停转/卡顿 >2s 写 `self_health` 审计，同类问题 10 分钟一条）、`scripts/soak.py` 长跑脚本（RSS/fd/子进程曲线 + 稳定/疑似泄漏判定）。
- **单实例保护**：用 `flock` 锁住配置目录——**`uvicorn --workers N` 或手工起第二个实例会被拒绝启动**并说明原因。面板的会话、限流计数、配置与常驻应用状态都在进程内存里，两个实例同时跑会互相踢人、互相清零限流、重复拉起应用。要横向扩请等状态外置（SQLite）。
- **前端**：轮询统一走总线（切后台暂停、失败退避、回前台补拉）；`core/api.js`（超时/401/断网/确认令牌 + 同 URL 并发合并）、`core/table.js`（键控渲染，只更新变化的单元格）；**手机窄屏自动隐藏表格次要列**（10 列的进程表不再需要横拖半屏才摸到「结束」）；审计事件显示中文名。
- **传输与体积**：响应启用 gzip（`app.js` 305KB → 81KB，`style.css` 37KB → 9KB）；下载/打包响应显式跳过压缩（zip 压不动，1GB 能把单核烧满）。
- **磁盘安全**：临时目录迁到数据盘（容器里 `/tmp` 是 tmpfs 时，一次大上传能先把面板杀掉）；上传单文件上限（默认 1GiB，`files.upload_max_bytes` 可调），流式落盘、超限即删半成品；日志读取与 `dmesg` 都有上限与缓存。

### 2.0 审查修复（2026-10-26，未发布）

对第三方审查报告（基线 `16776ad`）逐条核验后落地的修复，版本号仍记 `2.0`：

- **P0 数据丢失**：`shell.run(stdin=...)` 从未建立 stdin 管道 → `crontab -` 在 systemd 下读到 EOF，可能安装空 crontab（随后"读回校验失败→恢复"也走同一坏路径）。已补 `stdin=PIPE`，并加真实子进程回归（不再只靠 fake shell）。
- **只读作用域提权**：`/proc/<pid>/root|cwd|fd` 是魔法链接，`cat /proc/self/root/etc/shadow` 能读真实根目录文件；`scopes._path_denied` 现在无条件拒绝（cat 与 wc/stat/file/du 共用）。
- **升级不打断托管应用**：应用输出改为**直写日志文件**（管道读端随面板消失会让应用下次写日志就 EPIPE 被杀，此前"只 TERM 面板进程"实际保不住）；新增 `logs/apps/<名称>.pid` + `adopt_all()` 接管（校验命令行防 PID 复用）+ `.apps-survive` 交接标记（TTL 180s）；`--stop` 仍连带结束应用。日志上限改为就地截断（rename 会切断子进程正在写的 inode）。
- **`--config` 真正隔离**：在创建 config 单例**之前**解析 argv —— 审计 / 指标 / 应用注册表全部跟随（此前只有主配置跟着走，多实例会混写状态）。回收站是有意的例外：root 部署固定在 `/var/lib/serverpanel/trash`（可能几个 GB，不塞 `/etc`），非 root 才退到配置目录旁；要单独指定用 `SERVERPANEL_TRASH_DIR`。
- **前端资源回收**：`res.own()` 登记的资源在**正常切视图**与掉登录时也会 dispose（此前只在渲染失败/渲染期切走时回收，日志页的 `tail` WebSocket 与安全中心 30s 轮询会残留）。
- **覆盖写原子化**：临时文件 + `fsync` + `os.replace`，并保留原文件权限位；写到一半被 SIGKILL 不再留下半截文件。
- **并发启动**：每个应用一把 `asyncio.Lock`，双击 / 客户端重试 / 自启并发只拉起一个进程。
- **长连接鉴权**：终端 WebSocket 每 2 秒复核会话与角色（`auth.session_still_valid`），踢出会话 / 降权立即断开并回 4403。
- **SSRF 收口**：「常用操作 → HTTP 探测」的 URL 执行前过 `ssrf.assert_url_allowed`；网络工具目标拒绝 `-` 开头（`-x…` 对 curl 是 `--proxy`），curl 追加 `--` 终止选项。
- **viewer 读权限白名单**：只读账号的 GET 也按白名单（fail-closed），只放监控类；配置导出（含密码哈希 / TOTP）、任意文件读写、终端录制原文、审计、会话、用户、常驻应用、常用操作、Agent 令牌一律 403。进程详情的 `environ` 只对 admin 返回。
- **TOTP 防重放**：登录改用 `totp.verify_once()`，同一个 30 秒窗口内的同一个动态码只能用一次（启用 / 重生成恢复码这类已登录操作仍用 `verify`）。
- **前端**：命令面板对 `danger` 任务补上任务页同一道确认（此前 Ctrl+K 可直接执行「重启面板」）；nginx 站点名补 `esc()`；文件管理 / 安全中心按角色隐藏，快捷设置 tab 仅 admin。
- **Service Worker 作用域**：`/static/sw.js` 响应补 `Service-Worker-Allowed: /` —— 否则 SW 最大作用域被限在 `/static/`，PWA 的离线壳与根页面 fetch 处理完全不生效。
- **阻塞调用下线程池**：关闭 2FA 的 PBKDF2 校验、时区查询（`timedatectl` 10s 超时）、监听端口探测。
- **审计排空**：lifespan 退出调用 `audit.drain()`（刷盘但**不停**线程）——用 `close()` 会让本进程后续审计被静默丢弃。
- **升级校验真正生效**：`/healthz` 只对**本机回环**请求附带 `version`（远端仍是 `{"ok": true}`，指纹不外泄），`manage.health_check` 版本不符一律判失败。此前 `expect_version` 永远匹配不上，旧进程还在响应就被当成"升级成功"，也无法证明回滚后跑的是哪一版。
- **依赖**：`opentelemetry-api` 1.45.0 → 1.45.1（CVE-2026-114603）。
- **文档**：部署教程新增「从压缩包 / 内网直传部署」（含影子预检与 `git write-tree` 落盘校验、回滚步骤）；「升级」改写为如实描述交互——升级不中断托管应用、exec 通道会断 5~15 秒、首次从旧版升级仍会停一次；冒烟补上 `SERVERPANEL_SMOKE_WORK` 的坑；Agent 说明书补「调用纪律」（重试 / 长任务后台化 / 512KB 输出上限 / `pkill` 自杀陷阱）与令牌作用域说明。
- **验证**：`pytest` 全绿（Windows 开发机，含本轮新增回归）；`gen_sha256sums.py --check` 88 文件通过；`node --check static/app.js` 通过。

### 2.0（本仓库合入版：外包 1.6.0 + 2.0.0 + 2.0.1）

- **合入外包平台化三条线**：1.6.0（安全巡检 + 通知出口 + 文件批量操作）、2.0.0（监控备份 / 运维扩展 / 多用户 RBAC / 平台化 / 会话录制）、2.0.1（operator 权限收口补丁），一次性并到本仓库
- **保留本仓库自己的东西**：1.5.0 的工业战术风界面（碳黑 + 单一点缀色 + 切角几何）与前端视图资源回收修复、1.4.1 的四个验收修复，全部原样保留（逐条已核对：`makeViewResources` 块逐字节相同，1.4.1 的 10 个回归测试函数名一个不少）
- **版本号归一**：内容等同外包 `2.0.1`，但本仓库版本号记为 `2.0`（便于和外包的 2.0.1 区分来源）；下方 2.0.1 / 2.0.0 / 1.6.0 小节是外包方的原始记录，保留作来源说明
- **零新增运行时依赖**：`requirements.txt` / `constraints.txt` 与 1.5.0 逐字节相同，离线 wheel 包无需重做
- **RBAC 能力级收口（本仓库加固，针对外包 2.0.1 遗留的 4 条 P0）**：
  - 判定口径从「operator 路径黑名单」改为**能力分级**：能执行任意命令（常驻应用、市场安装、网页终端）、能以 root 持久化（SSH 公钥、开机/守护任务）、能把 root 文件带出去（备份打包）、能改系统级状态（挂载、容器删除、防火墙、反代）一律 admin-only，集中在 `app/auth.py` 的 `_ADMIN_ONLY_ROUTES`
  - **WebSocket 也过 RBAC**：`authenticate_ws()` 新增 `min_role`，`/api/terminal/ws` 要求 admin（WS 不走 HTTP 中间件，上一版正是这样被绕过的）
  - **文件管理写根白名单**：`files.write_roots`（默认空 = 只有 admin 能写）；面板配置目录、代码根、`.ssh`/`.gnupg` 对**任何角色**无条件禁写
  - **多用户 2FA 展示/巡检**改按当前会话用户判定（不再误报「未启用二次认证」）
  - 新增 `tests/test_rbac_capabilities.py`：能力矩阵 + **写端点覆盖率闸门**（新增写接口没登记就红），防止下一轮再漏

### 2.0.1（operator 权限收口补丁）

- **operator 禁止访问等同 root 的能力**：修复多用户模式下 operator 角色可经网页终端拿到 root shell 的缺口——`/api/terminal`（`info` / `exec` / `ws`）、`/api/panel/maintenance/cron`（写 crontab = root 计划任务）、`/api/panel/maintenance/updates`（apt 应用更新 = 任意新代码以 root 落地）整体纳入 `OPERATOR_FORBIDDEN_PREFIXES`，与电源 / 自更新 / 用户管理同级，仅 admin 可达；备份管理仍归 operator
- **前端同步隐藏**：终端导航项与两处「打开终端」快捷按钮增加 `adminOnly` 过滤（沿用既有 NAV 机制），命令面板随 `visibleNav()` 一并过滤；action 层加兜底判断，operator 直达调用也不再进入终端视图
- **回归测试**：`test_operator_scope` 覆盖终端 / crontab / 更新的 operator 403 与 admin 可达；备份路径断言不受影响
- **升级注意**：仅改动 `app/auth.py`、`static/app.js`、`tests/test_platform.py`、版本号与文档，配置结构零变化，直接覆盖 `app/` 与 `static/` 即可；`SHA256SUMS` 已同步重新生成

### 2.0.0（安全收口 + 监控备份 + 运维扩展 + 平台化）

**零新增运行时依赖**：`requirements.txt` 与 1.6.0 完全一致；Docker / 防火墙 / 备份 / 数据库等能力全部调用宿主机 CLI，缺命令就降级隐藏。

- **安全收口**（M1）：破坏性操作一次性确认令牌（`X-Confirm-Token`，动作绑定 + 2 分钟时效）、文件写入 `O_NOFOLLOW` 符号链接防护、升级校验 `SHA256SUMS`、`SECURITY.md`、Dependabot、CI `pip-audit`、终端空闲超时（`terminal.idle_timeout_minutes`）
- **可观测与能耗**（M2）：指标落 SQLite（1h / 1d / 30d / 365d，内存保留最近 2 分钟）、阈值告警（CPU / 内存 / 磁盘 / 温度 / 负载，持续时长 + 静默窗口，走 Webhook）、低功耗模式（采样 2s → 10s）、RAPL 功耗读数、日志实时跟随 WS（`tail -F`，前端跟随开关）
- **运维扩展**（M3）：定时任务、备份（本地 tar.gz + rclone 远程）、apt 系统更新、Docker、防火墙、反代 / 证书、数据库只读探测、SSH 公钥、网络工具；「运维」页统一承载，能力探测失败即隐藏
- **平台化**（M4）：可选多用户 RBAC（兼容模式：`users` 为空时单密码 = admin）、应用市场（`app/market.json`）、PWA（manifest + service worker）、i18n（zh-CN / en-US，`ui.locale`）、命令面板（`Ctrl / ⌘ + K`）、自诊断包、自包含 API 文档（`/api/docs`）
- **会话录制**（M5）：asciinema v2（JSONL）录制终端输入与输出，面板内按时间回放、可删除；默认关闭（`terminal.record_sessions`），单文件上限 `terminal.record_max_mb`，录制目录自动保留 30 天 / 总计 2GB（超出按最旧优先清理）
- **审查修复**（2.0.0 发布前）：配置损坏不再降级为「未初始化」（保留旧配置并拒绝重新设密）；终端大段粘贴不再因 PTY 缓冲满断开会话（含输出反压）；`shell.run` 超时改为整组清理并限制输出内存（防 `find /` / `cat` 大文件打爆面板）；目录列举/日志读取/配置导入/解压增加体积与条数上限并移出事件循环；SSRF 拦截 IPv4-mapped IPv6；确认令牌改为一次性并绑定会话；登录 PBKDF2 与用户写入下线程池；crontab 环境变量行（`PATH=` / `MAILTO=`）可正常保存；录制目录自动清理；Service Worker 改 network-first（升级后不再固化旧前端）
- **质量**：`pytest` 198 用例通过（0 失败）；`pylama` 无新增规则（历史 E501 / C901 计数未恶化）；`node --check static/app.js` 通过；`tools/gen_sha256sums.py --check` 与发布清单一致

### 1.6.0（安全巡检 + 通知出口 + 文件批量操作）

- **只读作用域白名单补充**（S1）：新增 `pwd`、`readlink`、`realpath`、`basename`、`dirname`、`arch`、`nproc`、`lsb_release`、`getconf`、`which`；`env` / `printenv` / `set` / `history` 明确不收（输出可能含敏感环境变量或命令历史）
- **文件类命令敏感路径排除**（S2）：`wc` / `stat` / `file` / `du` 的位置参数统一过敏感名单（`shadow`、`gshadow`、`sudoers`、私钥、`.ssh` 等），与 `cat` 共用同一套归一化判定（`/etc/ssh_config` 这类同前缀名不会被误伤）；`ls` 保持放行
- **短选项粘连写法兼容**（S3）：`ping -c1`、`lsof -i:80`、`top -bn1` 与带空格写法等价；未登记选项与双连字符长选项仍拒绝
- **custom 作用域提示**（S4）：创建令牌时在自定义前缀输入框下方明示不支持的 shell 元字符（后端 403 语义不变）
- **一键安全巡检**（U1）：新增 `GET /api/panel/security/checkup` 与安全中心顶部「安全巡检」卡片，汇总 2FA 未启用、密码强度偏弱、完整权限/闲置令牌、回收站超水位、当前 IP 锁定等待办，点击条目跳到对应卡片
- **审计日志导出 CSV**（U2）：导出当前筛选结果（时间/动作/来源/IP/执行者/目标/摘要/结果/退出码/耗时），以 `= + - @`、TAB、CR 开头的单元格前置单引号防公式注入；导出动作记 `audit_export`
- **回收站水位告警**（U3）：新配置项 `security.trash_max_bytes`（默认 1GiB，范围 64MiB–10GiB，热加载）；`/api/panel/security` 增加 `trash.over_limit`，安全中心与概览页超限显示徽章
- **事件通知 Webhook**（F1）：新配置项 `notify.webhook_url` / `notify.on_task_fail` / `notify.on_lockout`；任务失败与登录锁定触发 POST（5 秒超时），失败只记 `notify_failed`、不影响主流程；SSRF 判定抽到 `app/ssrf.py`，与文件远程拉取共用同一套校验
- **文件批量移动 / 打包**（F2）：`POST /api/files/move`（部分成功语义，逐条明细）、`POST /api/files/archive`（zip，单次 1GiB 上限、不跟随符号链接、系统关键目录拒绝）；批量操作栏新增「移动到…」「打包下载」
- **最近登录卡片**（F3）：安全中心展示最近 7 天成功/失败登录（复用审计查询，30 秒刷新，定时器按 `res.own()` 登记）
- **CI**（E2）：新增 `.github/workflows/ci.yml`（Ubuntu + Python 3.11，`pytest -q` 与 `node --check`；Playwright 冒烟依赖真实浏览器，不进 CI）
- **质量**：全量 pytest 通过（0 失败）；S1–S3 与 Webhook SSRF 均附绕过向量用例；`pylama` 零新增告警

### 1.5.0（界面重构 + 前端视图资源回收修复）

全站界面按「工业战术风（工业 25 / 战术 35 / 终端 30 / 二游 10）」重做，并在验收过程中定位并修掉一个真实的前端定时器泄漏。

- **界面全量重写**（`static/style.css` 482 → 1020 行）：碳黑基底 + **单一点缀色**（警示黄承担全部交互：链接、选中、主按钮、进度），酸绿/橙/红/蓝只做状态语义；圆角全站 ≤2px，改用 `clip-path` 切角（卡片右下 10px、模态框左上+右下 12px）；等宽字体承载数据/编号/表头，标题走窄体；纹理全部纯 CSS（48px 网格 4% + SVG data-URI 噪点 4%），终端面板加极淡扫描线，警戒斜纹只保留登录卡顶边与内网模式横幅底边两处
- **零外部资源**：不引 CDN、不引字体文件、不加图片，断网双击/离线部署都能完整打开
- **配色令牌化并贯通到 JS**：图表 series（CPU 黄 / 内存 蓝 / 磁盘 黄+紫 / 网络 酸绿+蓝）、画布网格与轴标签、xterm 主题（含 16 色 ANSI）、断网横幅全部改为新令牌；性能页图例文案同步
- **侧栏与标签页图标统一为几何字形**（文件 `▦`、安全 `◈`），消除 emoji 在标签页里的豆腐块
- **修前端视图资源泄漏（真实缺陷）**：切视图时 `navigate()` 会先清空容器，而视图的首屏请求可能仍在途——此时视图已建好的定时器既没返回 cleanup、也没人回收，下一个 tick 就在**已卸载 DOM** 上取 `#ps-search` 抛 `TypeError`；若该请求最终失败（或在脱离文档后才返回），`load()` 的 catch 自己再取已卸载节点而抛错，render reject → 路由拿不到 cleanup → 定时器**永久存活**。实测 1.4.x 在对抗场景下 3 个桶持续抛错、`setInterval` 存活到页面结束
  - 现在 render 期间创建的定时器/订阅/观察器一律先登记（视图拿到 `res` 资源表，`res.own(fn)`），路由在**三条路径**上回收：正常销毁、render 抛错、渲染期间被切走（seq 过期）；上一次导航仍在渲染的资源在新导航开始时也会被回收，不必等它结算
  - 视图内同时收紧首屏失败路径，避免 catch 自己再抛；两层防御缺一不可（只加 `if (!el) return` 属掩盖）
- **验证**：`pytest` 88 用例（**81 通过 / 7 项 POSIX-only 跳过 / 0 失败**）；CDP 真实浏览器全视图巡检 13 个视图 + 移动端窄屏 **0 控制台错误/警告**；A/B 对抗实验（扣住首屏请求 → 切视图 → 判定失败）旧版仍复现同一栈、当前修订 s1/s3/s4/s5 四场景全部 0 异常且无存活定时器

### 1.4.1（1.4.0 安全版的验收修复）

对 1.4.0 交付物做独立对抗性验收后，修掉 2 个 P0、2 个 P1、4 个 P2 与若干小问题（`pytest` 81 用例：81 通过 / 7 项 POSIX-only 跳过）。

- **只读 / 自定义作用域真正关进笼子**（P0）：原实现只按分隔符拆段且只看段首 token，`ls & rm -rf /`、`ls $(...)`、反引号、换行拼接、`df -h > /etc/x` 全部被放行（等于只读令牌可执行任意命令）。现在先拒 shell 元字符（含单个 `&`、换行、`$()`、反引号、重定向、通配），再按 `&&`/`||`/`;`/`|` 拆段逐段校验
- **只读白名单收紧**（P0）：移出 `mount`、改名用 `hostname`、`ifconfig`、`ip addr/route/link` 的非 show 形式、`dmesg -C`、`journalctl --vacuum-*`、`date -s`；`cat` 只允许 `/proc`、`/sys` 下的虚拟文件并排除 `/proc/*/mem`、`/proc/*/environ`、`kcore` 等
- **升级迁移不再断令牌**（P0）：原实现先判断 `config.agent_token` 是否为真，而旧配置下该属性为空（迁移恰恰发生在 `find_agent_token` 内部），导致 1.3.1 的旧令牌升级后立刻 401、自动迁移永不执行。现在鉴权无条件调用 `find_agent_token`，`agent_tokens` 读取即触发迁移
- **`/api/auth/totp/setup` 不得静默关闭 2FA**（P1）：原实现只要求登录态，且 `set_totp_secret` 会把 `totp_enabled` 置回 False —— 任何有效会话一个 POST 就能拆掉二次认证、绕过 `/totp/disable` 的密码校验。现在已启用时直接 400，且设置密钥不再改动启用状态
- **修掉两处恒真的"安全检查"**（P1）：`upload` / `fetch` 里的 `_within(x, x)` 自比较按定义永远为真（死代码），改为真正校验"最终目标是否逃逸符号链接"；SSRF 侧删除"已防住 DNS rebinding"的不实声明，改为**重定向逐跳复核**（禁用 urllib 自动跳转），并如实标注残余 TOCTOU 窗口
- **前端列不再空白**（P2）：接口从内存 deque 改为审计事件后，`/api/agent/info.recent` 与 `/api/panel/tasks/recent` 丢了 `kind`/`command`/`task_id`/`title` 字段，导致 Agent 页命令列空白、来源徽章恒显示"面板"、任务卡片"上次执行"永不显示。现在审计事件带上这些兼容字段
- **移除哨兵令牌**（P2）：`config.agent_token` 在有多令牌时返回 `"configured"`，被 `/api/agent/info` 与代码片段库当令牌消费（"显示令牌"复制出去必然 401）。该属性已删除，片段库永远只渲染 `YOUR_TOKEN` 占位符，Agent 页改为引导去「安全中心」按最小权限签发
- **审计查询不再全量读盘**（P2）：`readlines()` 改为从文件尾部按块倒读（单文件上限 8MB，实测 44.6MB 文件峰值内存 51.2MB → 1.1MB、232ms → 11ms）；`/api/panel/security`、`/api/panel/audit/log`、`/api/panel/audit`、`/api/panel/prefs`、`/api/panel/apps`、`/api/agent/info`、`/api/panel/tasks*` 的审计读取全部下线程池，不再阻塞事件循环
- **锁定阶梯按文档生效**（P2）：原实现用"档位时长 − 最早一次失败的年龄"算剩余时间，慢速爆破实测 5 次/10 分钟、10 次/2 小时都算成 **0 秒**（永远不锁）。现在跨档那一刻起算并落盘 `locked_until`，重启仍锁
- **小问题**：会话踢出要求 12 位十六进制短标识（空串/前缀不再能踢掉任意会话）；升级时旧明文会话键从 `sessions.json` 清除（并明确"升级需重新登录一次"）；审计 JSONL 文件补 `chmod 0600`；`totp.verify` 拒绝空密钥（空 HMAC key 会产出可预测的"动态码"）；空/缺失 TOTP 密钥的异常配置不再把管理员挡在门外（记审计并跳过第二因素）
- **文档勘误**：`/var/lib` 笔误、`?token=` 与"HTTP 不再接受查询参数"的自相矛盾、升级后需重新登录、备份不含 2FA/令牌、审计只回溯尾部 8MB

### 1.4.0（安全版）

面向「把面板暴露在公网」场景的集中安全加固，后端 16 项 + 前端安全中心，`pytest` 78 用例全绿，浏览器端到端冒烟（登录 / 2FA / 令牌作用域 / 回收站）通过。

- **统一审计管道**（P0）：登录/登出/改密、命令执行、文件读写删除、令牌与会话管理、模式切换等全部敏感操作写入 JSONL 审计日志（按天滚动、保留 90 天、不可删除），面板「安全中心 → 审计日志」支持按天数/来源/关键字过滤
- **回收站**（P0）：覆盖写、删除、上传覆盖前自动把原文件移入回收站（跨盘退化 copytree），支持还原 / 彻底删除 / 清空；还原时目标已存在则拒绝（不猜测合并）。删除不再是立即抹除
- **TOTP 二次认证**（P0）：零依赖 RFC 6238 实现（HMAC-SHA1、6 位、30 秒、±1 步漂移）。启用后登录需「密码 + 动态码」，动态码错误同样计入失败锁定；10 个一次性恢复码兜底，可重新生成
- **Agent 多令牌 + 作用域**（P0）：令牌改为「名称 + 作用域（full / readonly / custom 前缀白名单）+ 可选过期」的多令牌模型；磁盘只存 SHA-256 哈希，明文仅在创建时展示一次；shell 命令按 `&&`/`||`/`;`/`|` 拆段**逐段校验**，`df -h && rm -rf /` 这类尾挂被拒
- **登录锁定增强**（P0）：失败计数持久化（重启不清零）、指数升级（5 次→1 分钟、10 次→1 小时、20 次→24 小时）、IP + 全局双维度，全局超限时按 60 秒节流
- **SSRF 防护**（P0）：「从 URL 拉取」默认拦截回环/私网/CGNAT/链路本地目标，重定向逐跳复核；`fetch_allow_private` 可显式放行（内网运维场景）
- **令牌哈希化**：Web 会话与 Agent 令牌落盘均只存 SHA-256 摘要；HTTP 场景不再接受 `?token=` 查询参数传令牌（仅 WebSocket 兼容保留）
- **密码策略**：PBKDF2 迭代 260k→600k，最短 12 位，弱口令黑名单 + 键盘序列 + 字符种类校验
- **安全响应头与同源校验**：CSP 补齐 `object-src`/`base-uri`/`form-action`/`frame-ancestors`，新增 `Permissions-Policy`、TLS 下 HSTS；所有状态变更请求做 Origin 同源校验（跨站直接 403）
- **健康端点最小化**：`/healthz` 只返回 `{"ok": true}`（不再泄露版本/构建/初始化状态），版本信息改走登录后的 `/api/system/version`；升级流程轮询同步改造，会话失效时引导重新登录
- **前端「安全中心」**（内网模式）：2FA 设置（密钥/配置链接/恢复码）、Agent 令牌管理（创建/吊销/作用域）、活跃会话管理（踢出/踢出其他）、审计日志查询；登录页按需展示动态码输入框；文件管理器工具栏新增「回收站」入口
- **CLI**：`--agent-token` / `--show-agent-token` / `--revoke-agent-token` 适配多令牌模型；模式切换记入审计（source=cli）
- **测试基建修复**：测试配置改放每进程独立临时目录——`sessions.json`/`failures.json` 紧邻配置存放，此前裸 `mktemp` 落在 `/tmp` 根下会导致状态文件跨运行累积污染
- **验证**：`pytest` 78 用例（65 原有 + 13 新增：TOTP 全生命周期、令牌作用域逐段校验、回收站还原/冲突/清理、审计过滤、锁定持久化、会话踢出、健康端点契约）+ Playwright 端到端冒烟（真实浏览器走登录→2FA→令牌→回收站全流程）

### 1.3.1

- **修 Android / PRoot 平台成片的 500**：这类环境会屏蔽 `/proc/net/dev`、`/proc/net/tcp`、`/sys/block`、`/proc/filesystems`、`/sys/class/power_supply`，而 psutil 对它们是**直接抛裸 `PermissionError`（不是 `psutil.Error`）**，原来只会捕获 `psutil.Error` 的写法一律漏掉 → 「概览-网络」「存储」「应用与端口」「进程详情」整片 500。现在统一按 `(psutil.Error, OSError)` 兜底：能读的照读，读不到的给 0 并把原因带回来，视图继续可用
- 「网络」「存储」视图会把降级原因显示出来，避免把"读不到"误读成"真的没流量/没分区"
- `metrics.basic_info()`（首屏依赖）逐项加固，任何一项读不到都不再让首页崩
- 回归测试 `test_views_survive_psutil_permission_errors`：monkeypatch psutil 抛 `PermissionError`，断言四个接口仍 200 且 `degraded` 有内容

### 1.3.0

- **架构**：面板内 17 处同步慢操作（体检探测、crontab、守护重装、改时区、切监听、日志清理、大目录读写/复制/删除、全进程表扫描、大日志读盘）全部下线程池 —— 单个慢请求不再冻结整个面板
- **安全**：
  - 配置热加载改用**指纹**（`mtime_ns` / 大小 / inode），修掉 PRoot / 容器上「同一秒内 `--disable-internal`、`--revoke-agent-token` 不生效」
  - tar 解压的 `FilterError` 转 400 并清理半解压现场；Python < 3.12 分支不再还原符号链接（两段式链接逃逸）
  - 日志白名单的敏感/隐藏目录判定抽成**唯一判定处**，写参数、**导入配置**、读日志三处共用（此前配置导入是绕过口）
  - `apps.json` 结构被写坏（含合法 JSON 但类型不对）时保留上一份注册表，不再把托管应用变孤儿
  - `/api/files/read` 的 `max_bytes` 服务端钳制到 2MB（原来一个查询参数就能让面板 OOM）
  - 进程详情在公网模式不再返回 `environ`；`/setup` 抢注原子化；登录失败锁定覆盖改密码；`trust_proxy` 时 Cookie 加 `Secure`；`mount`/`umount` 加 `--` 防参数注入；`exec` 超时校验链式化 + 命令限长 64KB
- **前端**：补齐缺失的 `api.put`（此前「保存快捷设置 / 编辑常驻应用」必然报错）；视图代际 token + slot 隔离消除切换竞态；11 处轮询改可见性感知（后台标签页不再打接口）；`fetch` 超时兜底与断网横幅；终端 WebSocket 指数退避；日志过滤防抖 + 渲染上限；对话框 ESC 会正确 resolve；保存按钮防连点
- **破坏性变更**：`/api/files/read` 返回的 `mtime` 由秒改为**纳秒**；`POST /api/files/write` 的 `expected_mtime` **同时接受纳秒与秒级**（小于 10¹² 视作秒），旧前端与外部脚本无需改动
- **验证**：`python -m pytest`（64 用例；开发机 57 passed / 7 skipped）+ `python3 scripts/smoke_optimizations.py`（起真服务走 HTTP，21 项，**部署机 aarch64/PRoot 实测 21/21**）+ `bash scripts/verify-apps.sh`（常驻应用生命周期，**部署机 6/6**）+ `node --check static/app.js`
  > 注意：完整 pytest 请放在开发机或 Linux CI 上跑。在 Android + PRoot 这类设备上跑容易卡在任务执行路径并把面板拖慢（详见 `SERVER_ACCESS.md`）。

### 1.2.0

- 文件管理体验重做：批量操作、上传进度、解压（zip/tar）、远程直链拉取、权限修改、编辑防丢失
- 文件搜索重做：超时不再丢结果、元数据真实、给出反馈与引导
- `--restart` 在守护缺失时自愈；快照安装后守护脚本缺失自动补生成

### 1.1.0

- 快捷设置：开机自启体检（5 截链路）、可调运行参数、安全开关、配置备份与迁移

### 1.0.0

- 双模式安全模型 + 网页终端 + Agent 接入 + 文件管理 + 服务/进程/存储监控
- 常驻应用（持久化进程托管）、常用操作、代码片段库

---

## 十一、已知限制

- 面向 Ubuntu / Debian 系，依赖 systemd；容器内（无 systemd 作为 PID 1）时服务、电源、journal 相关功能会自动置灰，进程守护改用内置 `panel-supervisor.sh`
- 服务、电源、S.M.A.R.T.、`dmesg` 等功能需要 root 权限，非 root 运行时部分能力不可用
- 网页终端依赖 PTY（POSIX），非 POSIX 平台终端接口返回 501 并优雅降级
- 「应用与端口」只覆盖 TCP 监听端口，UDP 服务不列出
- 端口是否为 Web 服务使用内置端口表判断，非常规端口可能误判（仍会给出链接，可自行验证）
- 常驻应用**不做资源隔离**（暂无 cgroup / 内存上限）：托管进程与面板同为 root，命令写错同样能搞坏系统——注册前先用「试运行」确认，并优先使用绝对路径
- 常驻应用的重启上限按「5 分钟窗口内重启次数」计算，窗口外的历史崩溃不计入；`failed` 状态只表示已放弃自动拉起，手动启动仍可用
- 「常用操作」内置任务以 Ubuntu / Debian 的命令集为准（`ss`、`du`、`journalctl`、`find -printf` 等），在 Alpine / BusyBox 上部分任务会失败并原样回显错误，不会静默成功
- 多用户 RBAC 是**可选的第二道收口**（2.0 起）：`users` 为空时仍是「单密码 = admin」；建了用户后按 admin / operator / viewer 三档限制。
  - **viewer 的读权限也是白名单**（2026-10-26 起）：只放监控类数据——系统信息 / 指标 / 进程列表（不含 environ）/ 服务与日志 / 存储只读 / 应用端口发现 / 自身账号。文件管理、配置导出、终端录制、审计、会话、用户、常驻应用、常用操作、Agent 令牌一律 403。
  - 因此 viewer 前端只能看到「概览 / 性能 / 控制台日志 / 存储 / 进程 / 服务 / 应用与端口 / 设置（一般）」；用 viewer 做运维请改用 operator
- **同一份配置只允许一个实例**（2.1 起）：`uvicorn --workers N` 与手工起第二个面板都会被文件锁拒绝。会话、限流计数、配置与常驻应用状态都在进程内存里，多实例会互相覆盖（随机登出、限流失效、应用被重复拉起）。真要多 worker，先等状态外置（SQLite）
- 常驻应用的日志上限是**就地截断**（保留尾部）而非 rename 轮转：托管进程直接持有日志文件句柄，rename 会让它继续写旧 inode。代价是截断瞬间可能丢几行，与 logrotate 的 copytruncate 同样的取舍

---

## License

[MIT](LICENSE) © 2026 DataBaseC
