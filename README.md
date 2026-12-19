# Arknights TTS Reader 2.1（明日方舟剧情配音与剧场工坊）

面向《明日方舟》玩家与剧情创作者的 Windows 桌面应用：提供 **PRTS 剧目获取 / 自定义文本导入 → 极速单音色朗读或沉浸式多角色克隆配音 → 内置 AVG 剧情剧场（离线立绘/背景/CG + 三轨混音）** 的完整体验。

> **2.1 更新亮点**：新增 **CUDA / ROCm / Apple MPS / CPU 通用加速三件套**——① 音色特征（Voice Prompt）本地硬盘持久化缓存（64 槽位 LRU，支持设置页开关与 200–4096 MB 上限，严格隔离 0.6B / 1.7B）；② CUDA / ROCm / MPS 统一优先 `SDPA` 注意力并支持自动回退 `eager`；③ 离线配音支持**跨角色按字数自动分批并行推理**（设置页可开关并调节 `2–12` 句/批，不增加模型权重显存，OOM 自动回退逐句）；同时全面加固长任务暂停/继续/断点续跑、关闭最小化到托盘与 4K 剧场自适应。

## 重要声明与使用礼仪（必读）

1. **关于 PRTS 等网页抓取与资源获取**：
   - 本项目的剧目书架同步、章节剧本获取、干员档案/语音文本拉取以及 AVG 剧场立绘/背景/CG/BGM 素材缓存等功能，依赖对 **[PRTS Wiki](https://prts.wiki)**（`prts.wiki` / `torappu.prts.wiki`）等公开社区站点网页与静态资源的请求与解析。
   - **请勿滥用，尊重他人劳动成果**：请仅按需获取自己阅读所需的章节与素材，切勿进行高并发、全站批量爬取、二次转售或任何可能给目标服务器造成压力的行为。PRTS 等社区站点由爱好者长期无偿维护，请务必友善使用、共同爱护社区资源。
2. **版权与免责声明**：
   - 《明日方舟》相关的剧情文本、角色立绘、背景、CG、音乐及语音等素材版权均归**上海鹰角网络科技有限公司（Hypergryph）**及相关权利方所有。
   - 本项目仅供个人学习、技术研究与同人剧情欣赏使用，**不提供、不打包、不分发**任何游戏资源或第三方 AI 模型权重；严禁用于任何商业用途或违法违规场景。

---

## 核心功能

- **剧目书架（Story Hub）**：专注 PRTS 剧目目录同步、章节勾选下载（自动预缓存演出素材）、本地文本导入与内联剧本预览。
- **剧目配音台（Cast Studio）**：基于已下载章节的统一语音生成入口，支持 5 种生成类型（Windows 自带、Edge-TTS、Qwen3 0.6B/1.7B 单音色克隆、角色音色库多角色沉浸配音），同一章节可叠加生成多种语音包。
- **干员音色库（Voice Bank）**：同步 PRTS 干员档案与语音记录、拉取试听参考音源、管理自定义克隆样本与全局称呼记忆。
- **剧情剧场（Story Theater）**：内置《明日方舟》风格 `1280×720` AVG 演出播放器，仅展示已有语音包章节并标注语音包数量，进章自由切换多种语音包；支持人声/BGM/SFX 三轨混音、打字机吐字、立绘/镜头动画、`LOG` 瞬时回溯、手动/自动/2× 快进、分支选项、隐藏字幕与 `F11` 全屏沉浸。
- **存储与资源管理（Storage）**：SHA-256 去重音频池、语音包分类筛选与导出/删除/补跑，以及 5 大类细化本地资源明细与安全清理。
- **系统设置（Settings）**：CUDA / ROCm / Apple MPS / CPU 算力体检与手动切换、Qwen3 显存空闲自动卸载、剧场混音与播放参数、深浅色主题与左下角多图/动态 GIF 自适应看板。

---

## 快速上手（Windows 携带版，推荐）

前往本仓库的 **[Releases](https://github.com/YuKi-skadi/arknights-tts-reader/releases)** 页面下载最新版携带包（`ArknightsTTSReader2-v2.1.0-portable-nomodels.zip`，不含模型权重）：

1. 解压到**不含中文或特殊符号的纯英文路径**（推荐，可避免部分底层库路径兼容性问题），例如 `D:\Apps\ArknightsTTSReader2\`。
2. 双击目录中的 `ArknightsTTSReader2.exe` 即可直接启动，无需安装 Python 或 Node.js。
3. **开箱即用功能**（无需模型与独立显卡）：
   - **Windows 自带语音（SAPI）**：本地离线即用。
   - **Edge-TTS 在线语音**：联网即用，提供多款高质量中文/外语神经语音。
   - **PRTS 剧目同步 / 本地文本导入 / AVG 剧情剧场**：全部即用。
4. **可选进阶：启用本地 Qwen3-TTS 语音克隆**（支持 NVIDIA CUDA / AMD ROCm）：
   - 携带包不包含模型权重与 GPU Python 运行时，按压缩包内 `models/请阅读-模型放置说明.txt` 的指引将模型与对应运行时放置到同级目录后，在应用内「系统设置」检查通过即可使用。

携带版推荐目录结构：

```text
ArknightsTTSReader2/
├── ArknightsTTSReader2.exe          # 主程序（双击启动）
├── README.md                        # 详细使用说明
├── 使用说明.txt                      # 纯文本速览版
├── data/                            # 自动存放数据库、缓存音频、剧场素材、导出文件与日志
├── models/                          # [可选] Qwen3-TTS 模型目录（不含模型，内附说明）
│   ├── Qwen3-TTS-12Hz-0.6B-Base/    # [可选] 0.6B 语音克隆模型（需含 config.json）
│   ├── Qwen3-TTS-12Hz-1.7B-Base/    # [可选] 1.7B 语音克隆模型（需含 config.json）
│   └── Qwen3-TTS-Tokenizer-12Hz/    # [可选] Tokenizer 目录
├── runtime_cuda/                    # [可选，N卡] 便携 Python（需含 python/python.exe）
├── runtime_rocm/                    # [可选，A卡] 便携 Python（需含 python/python.exe）
└── _internal/                       # 程序核心运行库（请勿删除）
```

---

## 从源码运行与开发

### 环境要求

- Windows 10 / 11（64 位）
- Python `>= 3.12`
- Node.js `>= 18`（用于构建前端界面）

### 安装与启动

```powershell
# 1. 创建并激活虚拟环境
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt

# 2. 构建前端静态资源
cd frontend
npm install
npm run build
cd ..

# 3. 启动桌面端（或直接双击 run_windows.bat）
.\.venv\Scripts\python.exe main.py
```

其他常用命令：

```powershell
# 运行时体检（检查 GPU 后端、CUDA/ROCm/MPS 运行时与 Qwen3 模型权重）
.\.venv\Scripts\python.exe main.py --check

# 开发模式（启动独立后端 127.0.0.1:18765，配合 frontend Vite 热重载）
.\.venv\Scripts\python.exe dev_server.py

# 打包 Windows 携带版
powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1
```

---

## 文档导航

| 文档 | 说明 |
| :--- | :--- |
| **[docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md)** | **项目架构与现状总览（首选必读）**：四层架构、目录清单、核心链路、存储/打包规范与已知技术债 |
| [AGENTS.md](./AGENTS.md) | **协作与执行宪章**：架构红线、依赖边界、交付验收门禁与活体文档同步更新纪律 |
| [docs/DATA_SCHEMA_AND_API_CONTRACTS.md](./docs/DATA_SCHEMA_AND_API_CONTRACTS.md) | **数据模型与通信契约**：SQLite DDL、CAS 资产规范、REST API、WebSocket 事件流、Native Bridge 与 Sidecar IPC |
| [docs/UI_ARCHITECTURE_AND_DESIGN_SPEC.md](./docs/UI_ARCHITECTURE_AND_DESIGN_SPEC.md) | **UI 架构与交互规范**：视觉 Token、扩展机制、工作区布局与交互细节 |

## 架构概览

- **Frontend (`frontend/`)**：`React 18 + TypeScript + Vite + Tailwind CSS + Zustand`，基于插件化 `WorkspaceModuleRegistry` 与声明式 `EngineCapabilitySchema` 表单。
- **Backend (`backend/`)**：纯 Python `FastAPI + SQLite (WAL) + SHA-256 CAS`，零 GUI 耦合、零 PyTorch 直接导入，通过 REST + WebSocket 驱动前端。
- **Desktop Shell (`desktop_shell/`)**：极简 `PySide6` 原生宿主，仅负责主窗口承载、系统托盘、`F11` 全屏、深浅色标题栏同步与原生文件对话框（无需管理员权限）。
- **GPU TTS Sidecar (`sidecar/`)**：独立子进程运行 `Qwen3-TTS (0.6B / 1.7B)`，支持 NVIDIA CUDA、AMD ROCm、Apple Silicon MPS 与纯 CPU 模式隔离运行，支持一键释放与空闲自动卸载显存。

> 详细架构设计与模块说明请直接阅读 [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md)。
