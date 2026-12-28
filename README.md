<p align="center">
  <img src="assets/logo.png" alt="Hi Story Logo" width="88" height="88" />
</p>

<h1 align="center">Hi Story</h1>

<p align="center">
  <strong>一款运行在本地的中文长篇小说 AI 辅助写作工作台</strong><br />
  面向需要稳定管理大纲、人物设定、伏笔记忆与章节衔接的创作者
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-2b6b4a.svg" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776ab.svg" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/Frontend-React%2019%20%2B%20TypeScript-1f1f1c.svg" alt="React 19" />
  <img src="https://img.shields.io/badge/Storage-Local%20SQLite-55554e.svg" alt="Local SQLite" />
</p>

---

## 项目简介

直接用通用对话窗口写长篇小说，往往很快会遇到三个问题：**前文设定写着写着就忘了、章节之间出现生硬的割裂感、文稿和设定散落在零碎聊天记录里难以维护**。

**Hi Story** 是一个轻量级、完全运行在本地的小说写作工作台。它不试图替代作者思考，而是通过本地数据库、按章推进的记忆投影和可干预的写作流程，帮助你把精力放回故事本身：

- **本地优先，隐私可控**：所有作品、大纲、人物设定与历史版本均以独立 SQLite 数据库保存在本地 `data/` 目录中，无需注册账号，也不依赖第三方云端存储。
- **连贯的跨章衔接**：生成新章节时自动注入上一章收尾语境、未回收伏笔与时间切片状态；编辑区顶部提供可展开的「上一章收尾衔接」参照条，避免每一章像独立短篇一样生硬开场。
- **沉浸式写作体验**：提供「日间暖宣纸 / 夜间灯下暖墨」双主题、可折叠两翼面板、正文字体/字号/行距调节，以及 `Ctrl+\` 一键进入的专注写作模式。
- **角色化协作流程**：将创作拆分为「大纲规划 -> 章节撰写 -> 质量与衔接审稿 -> 章节记忆入库」四个可独立控制的环节，每一步都可以人工修改、跳过或重跑。
- **极简运行依赖**：Python 后端仅依赖 `requests` 与 `python-docx` 两个第三方库，兼容任意 OpenAI 兼容接口（支持 Chat Completions 与 Responses Wire API）及 Anthropic Messages API，可为不同环节分别指定模型。

> **坦诚说明**：AI 模型的输出质量高度依赖所选底层模型与作者的大纲把控。Hi Story 提供的是结构化的创作辅助环境，而非「一键生成成品小说」的黑盒工具——最终的文学判断与定稿权始终属于创作者本人。

---

## 界面预览

> 欢迎在本地构建运行后，将界面截图放入 `docs/screenshots/` 并取消下方注释展示在主页：

<!--
| 写作工作台（日间暖宣纸） | 专注写作模式（夜间暖墨） |
| --- | --- |
| ![写作工作台](docs/screenshots/writing-light.png) | ![专注模式](docs/screenshots/writing-dark.png) |
-->

---

## 核心特性

- **多作品独立管理**：每部作品拥有独立的 SQLite 数据库与导出目录，互不干扰。
- **结构化创作资产**：内置故事总纲、分卷/分章细纲、人物档案、世界观设定与伏笔追踪；支持按当前章节进度自动筛选相关上下文。
- **章节状态与级联失效保护**：回改前面已定稿的章节时，系统会自动标记后续受影响的记忆状态，提醒同步更新，减少前后设定冲突。
- **灵活审稿与候选版本**：支持手动/自动审稿切换、一键将审稿建议填入修改要求，以及候选版本独立预览与对比，避免误覆盖已定稿内容。
- **去模板化中文写作约束**：内置针对中文长篇常见「AI 腔」与强行点题收尾的约束规则，支持按章节节奏弹性组织场景。
- **一键成稿导出**：支持按整本、章节范围或单章导出为排版清晰的 `.txt` 或 `.docx` 文档。

---

## 快速开始

### 环境要求

- **Python 3.10 及以上**
- 一个兼容 OpenAI 或 Anthropic 接口规范的 API Key（可在软件内随时配置与测试连接；也可开启本地模拟模式先体验完整流程）

### 方式一：Windows 一键启动（推荐）

1. 下载或克隆本仓库到本地：
   ```bash
   git clone https://github.com/mofeifeifei/Hi-Story.git
   cd Hi-Story
   ```
2. 双击根目录下的 **`Hi Story.bat`**。
3. 脚本会自动创建本地虚拟环境、安装依赖、启动本地服务，并在浏览器中打开工作台。

### 方式二：跨平台命令行启动（Windows / macOS / Linux）

```bash
git clone https://github.com/mofeifeifei/Hi-Story.git
cd Hi-Story

python3 -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate

pip install -r requirements.txt
python main.py web
```

服务启动后，在浏览器访问终端提示的本地地址（默认 `http://127.0.0.1:8765`）即可开始使用。

### 首次使用配置

1. 打开左侧 **「设置」** 页面，新建或编辑模型渠道，填入你的 `Base URL`、`API Key` 与模型名称。
2. 点击 **「保存并测试」** 确认接口可用。
3. 前往 **「作品设定」** 页面新建一部作品，填写书名、题材与简介，即可依次进入大纲规划与正文写作。

> 你也可以参考根目录下的 [`config.example.json`](config.example.json) 了解本地配置文件结构。实际运行生成的 `config.json` 已被 `.gitignore` 忽略，不会被提交到 Git 仓库。

---

## 命令行工具（CLI）

除了图形化 Web 工作台，项目也提供完整的命令行模式，适合批处理或脚本调用：

```bash
# 查看全部子命令与帮助
python main.py --help

# 启动 Web 工作台（可选 --port 与 --no-browser）
python main.py web

# 使用内置 Mock 跑通一次端到端演示（不消耗 API 额度）
python main.py demo --idea "一个普通程序员意外拿到旧时代遗留的终端密钥"
```

---

## 项目结构

```text
Hi Story/
├── app/                   # Python 后端（工作流、Agent、提示词、SQLite 仓储与 Web API）
├── assets/                # 品牌 Logo 与站点图标
├── frontend/              # React 19 + TypeScript + Vite 前端源码
├── tests/                 # 自动化回归测试套件
├── web/                   # 预构建的前端静态产物（由后端直接托管）
├── config.example.json    # 本地配置结构示例（不含敏感信息）
├── Hi Story.bat           # Windows 一键启动脚本
├── LICENSE                # MIT 开源许可证
├── main.py                # 统一命令行与 Web 服务入口
└── requirements.txt       # 极简 Python 运行依赖（requests, python-docx）
```

---

## 本地开发与测试

如果你希望二次开发或参与贡献：

```bash
# 1. 运行后端语法检查与自动化回归测试
python3 -m compileall -q app main.py
python3 -m unittest discover -s tests -v

# 2. 启动前端开发服务器（需要 Node.js 18+）
cd frontend
npm install
npm run dev

# 3. 类型检查与构建静态产物（输出至 ../web）
npm run build
```

欢迎通过 Issue 反馈 Bug 或提出改进建议，也欢迎直接提交 Pull Request。提交前请尽量确保 `unittest` 与 `npm run typecheck` 通过。

---

## 常见问题

**Q：我的稿件和 API Key 会被上传到作者服务器吗？**  
不会。Hi Story 是纯本地程序，所有作品数据存放在你电脑的 `data/` 目录中，API Key 仅保存在本机 `config.json`，网络请求只发往你自己配置的模型接口地址。

**Q：必须使用某一家特定的大模型吗？**  
不需要。只要服务商提供 OpenAI 兼容的 `/chat/completions`、`/responses` 或 Anthropic Messages API（包括各类云端接口或本地 Ollama / vLLM 等），都可以在设置页面自由接入，并分别为策划、正文、审稿、修订、记忆指定不同模型。

**Q：为什么没有强制要求每次保存都自动审稿？**  
自动审稿会增加单章耗时与 Token 开销。你可以在写作页右侧「审稿修订」面板自由勾选是否「保存最终稿后自动触发 AI 审稿」，或在需要时手动点击「AI 审稿」。

---

## 开源协议与自愿倡议

本项目基于 [**MIT License**](LICENSE) 开源，你可以自由使用、修改、分发及用于商业用途，只需保留原始版权与许可声明。

> **关于公益捐赠的自愿倡议（非协议约束条款）**  
> 如果本项目在你的创作过程中提供了一定帮助，并为你带来了实际的稿酬或版税收入，作者诚挚倡议你在力所能及的范围内，将其中一小部分（例如 5%）捐赠给公开透明的公益慈善机构，帮助有需要的人。此项仅为个人善意倡议，不构成 MIT 协议之外的任何法律义务，是否捐赠及捐赠金额完全由你自行决定。
