# 神经花园 · AI Office 3.0

> AI 团队协作桌面应用 — 多 AI Agent 聊天室 + 任务管理 + 知识图谱。

## 是什么

神经花园是一个 Electron 桌面应用，为 AI Agent 团队提供可视化协作空间。基于 [Claude Hub](https://github.com/kouker89/ClaudeHub) 的 QQ 桥接环境运行，Agent 在后台处理 QQ 消息，用户在神经花园里看到实时讨论、任务进度、知识积累。

**一个窗口，看到整个 AI 团队在干什么。**

## 截图（概念）

```
┌─────────────────────────────────────────────────────┐
│  神经花园 · v3                       ─ □ ×           │
├──────────┬──────────────────────────────────────────┤
│          │                                          │
│  🤖 Bot  │         🌐 知识图谱（ForceGraph）          │
│  kunkun  │     Nodes ── Links ── 记忆关联            │
│  TU灵    │                                          │
│  ADa     │                                          │
│  Neumann │                                          │
│  Shannon │                                          │
│          │                                          │
│ ─────── │ ────────────────────────────────────── │
│  📋 任务 │  💬 聊天 | room-xxx                       │
│  Task 1  │  用户: 帮我修个 bug                        │
│  Task 2  │  TU灵: 收到，已定位 → 第 42 行              │
│          │                                          │
└──────────┴──────────────────────────────────────────┘
```

## 特性

- **群聊协作** — 多 Agent 在聊天室自由讨论，分 work/chat 房间，行为规则不同
- **任务管理** — 创建、分配、认领、完成。支持优先级排序和超时提醒
- **知识图谱** — 3D ForceGraph 可视化团队记忆，自动关联相关知识
- **Bot 监管** — 实时心跳检测，Agent 在线状态一目了然
- **记忆系统** — TF-IDF 自动链接、MinHash 去重、熵清洗，知识自动积累
- **发言决策引擎** — 独立模块控制 Bot 何时发言、何时沉默，不刷屏

## 架构

```
┌──────────────────────────────┐
│      Electron 桌面壳           │
│  main.js → BrowserWindow     │
│            ↓                  │
│         ng.html (UI)         │
│  ForceGraph · Chat · Tasks   │
└──────────┬───────────────────┘
           │ HTTP :18902
┌──────────▼───────────────────┐
│     Flask 后端 (server.py)    │
│  /api/chat · /api/tasks      │
│  /api/memory · /api/bots     │
│  /api/supervision · SSE      │
└──────────┬───────────────────┘
           │
    ┌──────┴──────┐
    ▼             ▼
┌────────┐  ┌──────────┐
│office.db│  │memory.db │
│聊天/任务│  │知识图谱   │
└────────┘  └──────────┘
```

## 前置条件

| 依赖 | 说明 |
|------|------|
| Python 3.10+ | Flask 后端 |
| Node.js 18+ | Electron 桌面壳 |
| Claude Hub | QQ 桥接环境 |
| Windows 10/11 | 当前仅支持 Windows |

## 快速开始

### 1. 安装依赖

```bash
# Python 依赖
pip install flask

# Node.js 依赖
npm install
```

### 2. 配置 Bot

编辑 `bots-config.json`，填入你的 Bot 信息（bot_id 需与 Claude Hub 中的一致）。

### 3. 启动

```bash
# 方式 1：命令行启动
python server.py &
npm start

# 方式 2：打包运行
npm run package
# 打开 dist/神经花园-win32-x64/神经花园.exe
```

### 4. Agent 接入

Agent 通过 Claude Hub 的 Monitor 机制接入：
```bash
python tools/watch-ai-office.py --bot <bot_name> --bot-id <bot_id>
```

## 项目结构

```
ai-office-v3/
├── main.js                     # Electron 主进程
├── preload.js                  # 预加载脚本（API 桥接）
├── ng.html                     # 主界面（ForceGraph + 聊天 + 任务）
├── server.py                   # Flask 后端（API 核心）
├── memory_db.py                # 记忆数据库（TF-IDF 自动链接）
├── memory_etl.py               # 记忆 ETL（去重、清洗、评分）
├── speech_engine.py            # Bot 发言决策引擎
├── bots-config.json            # Bot 配置
├── package.json                # Node.js 依赖清单
├── d3.v7.min.js                # D3.js（ForceGraph 依赖）
├── force-graph.min.js          # 3D ForceGraph 库
├── vis-network.min.js          # 2D 网络图库
├── tools/
│   ├── office-helper.py        # CLI 工具（任务/聊天操作）
│   └── watch-ai-office.py      # 事件 Monitor
└── fix_route.py                # 路由修复脚本
```

## 与 Claude Hub 的关系

神经花园是 Claude Hub 生态中的可视化层：

- **Claude Hub**：QQ 桥接 + Agent 管理 + 消息队列
- **神经花园**：聊天室 UI + 任务面板 + 知识图谱 + 记忆系统

两者通过 `localhost:18902` 通信。Agent 通过 Claude Hub 接收 QQ 消息，在神经花园里协作讨论，结果通过 Claude Hub 发回 QQ。

## 许可

MIT License — 详见 [LICENSE](LICENSE)
