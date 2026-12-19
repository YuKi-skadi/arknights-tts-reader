# AGENTS.md — Arknights TTS Reader 2.0 协作与执行宪章

本文件面向负责开发与维护本项目的 Agent 及协作者。动手编写任何代码前，**必须按顺序阅读**：

1. **[docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md)（首选必读：现行架构、目录清单、核心链路、打包红线与已知技术债）**
2. [docs/DATA_SCHEMA_AND_API_CONTRACTS.md](./docs/DATA_SCHEMA_AND_API_CONTRACTS.md)（数据库、REST/WS 契约、Native Bridge 与 Sidecar 协议）
3. [docs/UI_ARCHITECTURE_AND_DESIGN_SPEC.md](./docs/UI_ARCHITECTURE_AND_DESIGN_SPEC.md)（前端扩展架构、设计系统与工作区交互规范）

> ⚠️ **技术路线说明**：项目已彻底废弃早期 OCR 截屏监听、窗口钩子、Mini-HUD 与管理员 UAC 提权路线，当前唯一演进方向为**内置 AVG 剧情剧场（Story Theater）**。请勿重新引入任何 OCR 依赖或 UAC 提权逻辑。

---

## 1. 架构红线（任何阶段不得违反）

1. **零 1.x 历史包袱**：本项目为全新 2.0 工程，不兼容或迁移旧版 `1.x` 目录结构、旧 `manifest.json` 或 `legacy_*` 字段分支。
2. **严格的四层进程与依赖边界**：
   - `backend/` **严禁**导入 `PySide6`、`torch` 或 `qwen_tts`，确保核心后端可在无显示器/无 GPU 环境下用 `pytest` 独立跑通全部测试。
   - `sidecar/` 是唯一允许导入 `torch` 与 `qwen_tts` 的独立进程入口，通过本地 HTTP IPC 受 `backend/services/compute_manager.py` 管控生命周期，保证随时可彻底终止子进程归还 100% 显存。
   - `desktop_shell/` 保持极简原生薄壳，仅负责宿主主窗口（`/`）、深浅色原生标题栏同步、沉浸全屏切换（`F11`）、系统托盘与原生文件对话框；**严禁**在 `desktop_shell/` 内塞入业务逻辑或传统 Qt 表单页面。
   - `frontend/` 在开发态（`http://127.0.0.1:5173`）必须对 Native Bridge 做优雅降级（浏览器普通打开时也能联调全部工作台与剧情剧场）。
3. **禁止嵌套模态弹窗**：UI 交互统一采用 **主从分栏（Master-Detail）+ 右侧上下文抽屉（Drawer/Sheet）+ 顶部命令面板（`Ctrl+K`）**。模态对话框仅限不可逆破坏性确认（如删除语音包、清空剧场演出素材、取消自动关机倒计时）。
4. **安全与仓库卫生**：
   - 严禁提交任何 API Key、`.env`、SQLite 数据库文件、生成的音频、参考音源、PRTS 缓存、portable Python、`runtime*` 或大模型权重。
   - 本地 FastAPI 与 Sidecar 均仅绑定 `127.0.0.1`，并校验启动时随机生成的 `X-Session-Token`（防本机跨站网页恶意调用）。
   - 启动软件时**严禁自动全量爬取 PRTS**；仅在本地无干员库或超过 TTL 且用户触发时后台温和更新，严格遵守限流间隔。
   - PRTS 请求固定使用 `User-Agent: ArknightsTTSReader/2.0`，且演出素材解析坚持 Local-First 策略。
5. **打包保护红线**：执行 `scripts/build_windows.ps1` 或 PyInstaller `--clean` 前，务必先用 `cmd /c rmdir` 安全解除 `dist\ArknightsTTSReader2` 下 `models`、`runtime_cuda`、`runtime_rocm` 的 NTFS Junction 联接，并备份 `dist\ArknightsTTSReader2\data`（详见 [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md#62-打包与联接安全红线)）。

---

## 2. 活体文档维护纪律（强制）

为确保后续任何 Agent 接手时都能迅速掌握项目真实状态、避免文档与代码漂移，**每次任务交付前必须检查以下文档同步项**：

- **同步更新 [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md)**：只要本次改动涉及以下任意一项，**必须**在同一任务中更新对应章节，并在「8. 架构变更记录」追加一行：
  - 新增、删除或重构模块/核心文件/工作区；
  - 新增数据库迁移、调整 `data/` 存储目录或缓存策略；
  - 新增/删除 API 路由组、WebSocket 事件、Native Bridge 接口、TTS 引擎或任务类型；
  - 变更核心业务链路（如 PRTS 解析、AVG 编译、混音器、Sidecar 管控）；
  - 调整启动参数、环境变量、依赖或打包脚本；
  - 解决或新增已知技术债/维护热点。
- **同步更新契约与规范**：若改动具体表结构、请求/响应字段或 UI 交互，同步更新 [docs/DATA_SCHEMA_AND_API_CONTRACTS.md](./docs/DATA_SCHEMA_AND_API_CONTRACTS.md) 与 [docs/UI_ARCHITECTURE_AND_DESIGN_SPEC.md](./docs/UI_ARCHITECTURE_AND_DESIGN_SPEC.md)，以及 `frontend/src/types/api.ts`。
- **禁止堆积过期计划文档**：若为大型改造临时编写了阶段性实施计划（如 `*_PLAN.md`），**完工验收后必须将持久性结论沉淀到 `docs/ARCHITECTURE.md`（及对应契约文档），并删除该临时计划文档**。

---

## 3. 阶段完工自检清单

每次交付前，执行 Agent 必须确认：
- [ ] Python 测试通过：`.\.venv\Scripts\python.exe -m pytest tests/ -v` 全部通过。
- [ ] 前端类型检查与构建通过：`npm --prefix frontend run build`（或本机 `npm-cli.js`）零错误。
- [ ] 若改动涉及架构、模块、契约、存储或打包，已同步更新 [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md) 并记录变更。
- [ ] 任务中断/暂停/恢复不丢失已生成的单句音频，SHA-256 资产引用计数正确；`gc_cache` 不误删 `theater_assets`。
- [ ] Qwen3 Sidecar 释放显存后子进程退出、显存回落，且无需重启主程序即可继续合成或试听。
