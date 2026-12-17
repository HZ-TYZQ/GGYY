# GGYY Live2D Studio V1 完整框架实施计划（v4）

## 阅读与实施顺序

主计划定义交付范围和里程碑。以下四份文档与主计划一起维护。本文描述待实现功能，验收结果由实际测试记录给出。

| 配套文档 | 实施时查阅的内容 |
| --- | --- |
| [DATA_SCHEMA.md](DATA_SCHEMA.md) | 角色、工程、台词、缓存键、版本、快照及示例数据 |
| [ENGINE_REGISTRY.md](ENGINE_REGISTRY.md) | 首次引导、清单、下载校验、镜像、复用和卸载 |
| [RUNTIME_BEHAVIOR.md](RUNTIME_BEHAVIOR.md) | 任务、Worker 协议、时间轴、角色状态、导出组合 |
| [ACCEPTANCE.md](ACCEPTANCE.md) | 环境、用例、通过标准、证据和发布验证 |

| 阶段 | 可交付结果 | 对应验收 |
| --- | --- | --- |
| M1 | 配置、资产导入、角色与工程保存、文本解析 | A01–A05 |
| M2 | 复用 GPT-SoVITS、手动音频、统一音频格式与缓存 | T01–T05 |
| M3 | 采样时间轴、双角色演播、情绪与预览跳转 | R01–R04 |
| M4 | Python CDP、成片快照、三种格式、4K 与透明通道 | V01–V07 |
| M5 | 双平台启动、模型中心、镜像策略、基础发行包与 GPT-SoVITS 托管安装 | I01、I02、I04、I05 |
| M6 | IndexTTS 2.5、VoxCPM2 和 HTTP 适配 | I03、I06，复跑 T02–T05 |
| M7 | 发布包、干净环境及断网回归、交付手册 | I01–I08 和全部发布规格 |

## 目标概述

面向**零技术背景的甲方**，构建一套**“下载解压 -> 双击启动 -> 网页里点按钮全自动配齐环境与配音模型 -> 写剧本导出成片”**的双人 Live2D 演播框架（**GGYY Live2D Studio**）。

### 核心设计原则（零门槛交付）
1. **傻瓜式一键部署（无需懂 Python / `uv` / CUDA / 环境变量）**：
   - 在交付包根目录双击 `start.bat` 或运行 `start.sh`。原生引导准备 uv、Python 3.12 和后端，Web 向导补齐 FFmpeg、FFprobe 与所选引擎。启动性能目标和测量条件见[验收矩阵](ACCEPTANCE.md)。
   - **甲方机器零 Node.js 要求**：前端构建产物由 FastAPI 单进程直接托管，离线视频渲染用 Python 原生 CDP 驱动系统自带的 Microsoft Edge / Chrome。
2. **网络探测与镜像切换**
   - 基础环境缺件时由原生引导处理下载。后续安装按通道并行探测目标文件，单轮预算 3 秒。环境完整时断网直启。
     - **Python 解释器下载 (`uv`)**：直连 GitHub vs `UV_PYTHON_INSTALL_MIRROR`（国内镜像）
     - **PyPI 依赖源**：官方 `pypi.org` vs 清华 / 阿里云 PyPI 镜像
     - **PyTorch CUDA Wheel** 按引擎锁定的 Python、torch、CUDA、平台、驱动与 GPU 能力选择已验证组合，单独处理专用索引。
     - **AI 模型权重源**：HuggingFace 官方 vs **ModelScope 魔搭社区优先 + `hf-mirror.com` 自动回退**
     - **源码** 优先下载固定提交的已校验源码包，无需安装 Git。Web 支持自动、强制国内、强制官方三种来源策略，代理单独设置。
3. **Web「模型中心」一键部署主流 TTS + 独立 CLI 脚本双入口**：
   - 从模型中心完成预检、隔离安装、下载校验和发声测试。仅在用户未选默认引擎时自动采用首个验证通过的引擎。没有测试声源时提示补录，保留已安装文件。
   - 首批内置三大主流模型 + 离线手工方案：
     - **GPT-SoVITS V5 Turbo**（⭐ 首推 · 中文零样本自然度高 · ~2.5GB 显存 · 48kHz）
     - **IndexTTS 2.5**（🎭 B站开源 · 情感表现力强 · ~5GB 显存 · 官方原生 ModelScope/HF 双源）
     - **VoxCPM2**（端到端合成，显存预估约 6 GB，当前部署方案要求原生 BF16）
     - **手动上传音频 / 外部 HTTP API**（无需在本机部署推理模型）
   - 同步提供独立命令行一键脚本 `scripts/install_tts.bat` / `scripts/install_tts.sh`（复用同一套 Python 安装引擎）。
4. **演播核心效果与高规格导出**：
   - 配音一响自动切表情与口型同步；**未指定情绪强制严格重置回默认中性表情，绝不沿用上一句**；
   - 导出分辨率覆盖 `1280×720` (720p)、`1920×1080` (1080p)、**`3840×2160` (4K 16:9)**、`1080×1920` (9:16 竖屏)；
   - 背景支持演播室 / 绿幕 / 纯色 / **Alpha 透明通道**，格式支持 `MP4 (H.264)`、`WebM (VP9 透明)`、`MOV (ProRes 4444 透明)`。
5. **合规资产隔离与 LLM 预留**：
   - 模型与参考声源全部热插拔在 `.gitignore` 忽略的 `data/` 下，网页上传声源强制弹出声音权合规确认（《民法典》第 1023 条 / 《深度合成管理规定》第 14 条）；
   - 保留 LLM 抽象接口与占位路由，V1 暂不接入；旧 PoC 脚本归档至 `src/Legacy/` 并加入 `.gitignore`。

---

## 关键技术加固点

> [!IMPORTANT]
> 1. **双 iframe 隔离**。每个角色独占一个全幅透明槽和 Cubism 运行时。预览、跳转与导出共用固定步长及状态计算，逐帧检查中性基线和口型。
> 2. **4K 渲染**。CDP 使用 `websockets.connect(..., max_size=None)`，仅一个捕获请求在途。等待 FFmpeg 管道背压，监测浏览器、后端、编码器和 GPU 峰值。自动模式先探测硬件 WebGL，再按需回退 SwiftShader。
> 3. **多引擎隔离**。每个托管版本有独立解释器、依赖锁和 Worker。stdout 专用于 UTF-8 JSON-Lines，模型日志走 stderr。外部环境只关联，经验证后使用。
> 4. **跨平台运行**。子进程使用 UTF-8，Windows 管理进程树，Linux 使用独立进程组。只清理本实例创建的进程。开发演示无软链权限时复制文件。

---

## 系统整体架构

```mermaid
flowchart TB
    subgraph Bootstrap["零门槛一键启动层 (双击 start.bat / 运行 start.sh)"]
        NetBoot["原生检查环境，缺件时选择下载源"]
        UvBoot["按需准备 uv、Python 3.12 和锁定的后端"]
        WebBoot["健康检查通过后打开浏览器"]
        NetBoot --> UvBoot --> WebBoot
    end

    subgraph Browser["全图形化 Web 工作台 (http://127.0.0.1:8765)"]
        Guide["首次向导条\n引导装引擎与导入角色"]
        Tab1["Tab 1: 剧本演播台\n纯文本导入 / 卡片精修 / 双人预览 / 导出"]
        Tab2["Tab 2: 角色与表情工坊\nZIP导入扫描 / 表情点击绑定 / 声源合规上传"]
        Tab3["Tab 3: 模型中心 (一键部署)\n网络镜像测速 / 显卡磁盘预检 / 按钮装主流TTS"]
        Tab4["Tab 4: 导出中心\n成片回放 / 规格查看 / 一键下载"]
        Tab5["Tab 5: 系统设置与自检\n路径覆盖 / 显存释放 / LLM预留占位"]
        SlotL["隔离角色槽 Left (slot.html iframe)"]
        SlotR["隔离角色槽 Right (slot.html iframe)"]
        Tab1 --> SlotL
        Tab1 --> SlotR
        Tab2 --> SlotL
    end

    subgraph Server["FastAPI 单进程后端 (Windows / Linux)"]
        Static["静态托管 frontend/dist/\n(甲方无需 Node.js)"]
        API["REST API + SSE 实时进度流"]
        NetProbe["网络与镜像探测器\nPyPI / PyTorch / ModelScope / HF / Git"]
        Installer["统一 TTS 一键安装引擎\n(Web 与 CLI 脚本共用)"]
        Scanner["模型扫描与 ZIP 解压"]
        TTSMgr["TTS 调度 + SHA-256 缓存"]
        TL["48kHz 时间轴 + 严格中性重置"]
        CDP["Python 原生 CDP 渲染器\nEdge/Chrome + ffmpeg (支持4K/透明)"]
        LLM["LLM 预留接口 (V1 dormant)"]
        API --> NetProbe
        API --> Installer
        API --> Scanner
        API --> TTSMgr
        API --> TL
        API --> CDP
        API --> LLM
    end

    subgraph Engines["独立隔离 TTS 引擎池 (data/tts_engines/ 或本机复用)"]
        E1["GPT-SoVITS V5 Turbo\n(.venv Py3.12 | ~2.5GB VRAM)"]
        E2["IndexTTS 2.5\n(.venv Py3.11 | ~5GB VRAM)"]
        E3["VoxCPM2\n(.venv Py3.12 | ~6GB VRAM)"]
        E4["HTTP 外部 API / 手动 WAV"]
    end

    WebBoot --> Server
    Guide -->|"补齐 ffmpeg、ffprobe 与引擎"| Tab3
    Browser <-->|"HTTP / SSE (单端口)"| Server
    Installer -->|"托管安装与外部关联"| E1 & E2 & E3
    TTSMgr -->|"JSON-Lines 子进程 Worker"| E1 & E2 & E3
    TTSMgr -->|"HTTP 或文件适配器"| E4
    CDP -->|"无头步进 render-stage.html"| Static
```

### 网络自动探测与镜像切换矩阵

下表列出候选来源，发布清单确定实际可用的文件与版本。只有自动模式允许跨来源集合回退。具体规则见[引擎登记](ENGINE_REGISTRY.md)。

| 下载通道 | 探测目标（3s HTTPS） | 海外/直连默认 | 国内网络自动切换 | 失败回退 / 手动覆盖 |
| :--- | :--- | :--- | :--- | :--- |
| **uv 工具本体** | 对应平台和版本的发行物 | 随包工具或官方发行物 | 已登记的同摘要镜像 | 可复用匹配版本的本机 uv |
| **独立 Python** | 对应版本发行物 | 官方发布源 | 经验证的 `UV_PYTHON_INSTALL_MIRROR` | 仅复用与锁匹配的解释器 |
| **PyPI 普通包** | `pypi.org` vs 清华源 | `https://pypi.org/simple` | `https://mirrors.tuna.tsinghua.edu.cn/pypi/web/simple` | 回退阿里云 `mirrors.aliyun.com/pypi/simple` |
| **PyTorch CUDA** | `download.pytorch.org` | `https://download.pytorch.org/whl/{cuda}` | `https://mirrors.nju.edu.cn/pytorch/whl/{cuda}` | 回退阿里云 PyTorch 镜像 / 官方源 |
| **TTS 模型权重** | `huggingface.co` vs `modelscope.cn` | HuggingFace Hub | **ModelScope 魔搭优先** | 自动回退 `HF_ENDPOINT=https://hf-mirror.com` |
| **源码归档** | 固定提交的归档文件 | 上游仓库 | 登记的镜像 | 校验提交和摘要，允许离线复用 |
| **FFmpeg / FFprobe** | 对应平台的压缩包 | 清单中的发行源 | 同版本同摘要镜像 | 检查编码器、解码器及探测能力 |

---

## 分模块改动清单

### 1. 仓库整理、旧原型归档与配置基础

#### [MODIFY] `.gitignore`
- 新增忽略规则：
  - `Legacy/`、`src/Legacy/`（旧原型归档目录）
  - `/data/*` 与 `!/data/.gitkeep`（忽略运行数据和托管环境，保留空目录占位文件）
  - `bin/`（自动下载的便携版 `uv` / `ffmpeg` 可执行文件）

#### [MOVE] 旧 PoC 脚本归档至 `src/Legacy/`
- 归档前确认五个原型已存在于可恢复的 Git 基线，记录提交 ID。仅加入忽略规则不会移除已跟踪文件。保留原型与示例的对照记录后，在独立改动中移入 `src/Legacy/` 并核对索引。
- 涉及 `run_tts_batch.py`、`build_timeline.py`、`render_demo_video.mjs`、`probe_stage.mjs`、`verify_llm_live2d.mjs`。

#### [NEW] `.env.example`
- 开发者/高级运维可选环境变量模板（日常均由 Web「系统设置」写入 `data/settings.json` 驱动，无需甲方手改）。

---

### 2. 一键装机与网络探测体系 (`scripts/` + `backend/app/services/`)

#### [NEW] 根目录 `start.bat`、`start.sh` 与 `scripts/` 引导工具
- Windows 使用 PowerShell，Linux 使用 Shell。无 Python、无 Git 时仍可引导。检查安装目录、前端入口、后端版本及端口，仅缺件时联网。
- 校验引导工具后准备独立运行环境，按锁文件安装。启动回环服务，等待 `GET /api/system/health` 就绪，再打开默认浏览器。
- Web 首次向导负责设备检查、详细测速、便携 FFmpeg 与 FFprobe 安装和模型选择。缺件时保留可用功能。启动失败和离线处理遵循[引擎登记](ENGINE_REGISTRY.md)。

#### [NEW] `scripts/dev.bat` & `scripts/dev.sh`
- 开发者双端热重载启动脚本（后端 `uvicorn --reload :8765` + 前端 `pnpm dev :5173`）。

#### [NEW] `scripts/install_tts.py` + `scripts/install_tts.bat` + `scripts/install_tts.sh`
- 独立一键 TTS 模型部署 CLI（底层直接调用 `backend/app/services/tts_installer.py`，与 Web「模型中心」100% 共享同一套逻辑）：
  - 用法示例：`install_tts.bat`（交互式中文菜单选模型与镜像）或 `install_tts.sh --engine gpt_sovits_v5 --mirror auto`；
  - 支持 `--engine gpt_sovits_v5|indextts_25|voxcpm2`、`--mirror auto|cn|global`、`--proxy` 及互斥的 `--list`、`--dry-run`、`--verify`。

#### [NEW] `backend/app/services/network_probe.py`
- Web 启动后的 httpx 并行探测器按具体资源检查各通道，区分普通 PyPI 与 PyTorch 专用源。只向子进程注入所需环境，API 和日志不返回凭据或完整环境字典。

#### [NEW] `backend/app/services/hardware_probe.py`
- 跨平台硬件与环境体检：
  - 检查驱动、GPU 架构与空闲显存，目标解释器复核 CUDA 和原生 BF16 能力。
  - 按卷检查下载、缓存、解压、运行环境与版本切换时的峰值磁盘空间。
  - 检测 uv、浏览器、FFmpeg 和 FFprobe，检查 H.264、VP9、ProRes 的编解码能力。Git 可选。
  - 检测本机是否已有可复用的外部 TTS 目录（如 `/root/workspace/gpt-sovits-v5`、`/root/workspace/voxcpm2`、项目内 `./index-tts`）。

#### [NEW] `backend/engine_registry/` 与 `backend/app/services/tts_installer.py`
- 为三个本地引擎维护发布清单，固定上游提交、依赖版本、平台组合、权重与 SHA-256。安装器按[引擎登记](ENGINE_REGISTRY.md)执行预检、断点下载、校验、隔离构建、测试和原子激活。
- 在峰值实测完成前每个新托管引擎暂估 20 GiB，已知开销更高时上调。复用环境不重复分配整包空间。
- Web 和 CLI 共用跨进程安装锁、任务记录与取消恢复逻辑。保留旧版直至新版验证通过。外部环境只解除关联，卸载显存只停止本实例启动的 Worker。
- FFmpeg 与 FFprobe 作为配套工具安装至 `bin/`。禁止对外部环境自动执行依赖同步或删除文件。

---

### 3. Python FastAPI 跨平台核心后端 (`backend/`)

#### [NEW] `backend/pyproject.toml` & `backend/app/utils/platform_utils.py`
- 轻量依赖清单（`fastapi`, `uvicorn[standard]`, `pydantic>=2.10`, `python-multipart`, `soundfile`, `numpy`, `scipy`, `httpx`, `websockets>=12.0`）。
- 跨平台工具封装：浏览器探测（Chrome / Chromium / Windows 预装 Edge）、`ffmpeg` 探测、UTF-8 子进程环境变量、跨平台进程树终止（`taskkill /F /T` vs `SIGTERM/SIGKILL`）、路径穿越校验。

#### [NEW] `backend/app/services/settings_store.py` & `backend/app/schemas/`
- 按[数据契约](DATA_SCHEMA.md)实现设置、角色、工程和派生文件的版本校验、冲突检测、原子保存和恢复。支持另存为、自动保存及缺失资产定位。
- 分辨率预设：`720p (1280×720)`、`1080p (1920×1080)`、**`4k (3840×2160)`**、`vertical_1080p (1080×1920)`。

#### [NEW] `backend/app/services/character_scanner.py` & `script_parser.py`
- 支持 ZIP 上传和本地目录导入。限制解压资源并校验引用边界，多入口由用户选择。发现 model3、exp3、motion3、vtube、cdi3 文件，读取 Hotkey、口型参数与可用范围。
- 纯文本剧本与结构化 `lines[]` 双向解析（`关关[开心]: xxx` / `关关(音色)[悲伤]: xxx` / `婴婴: xxx`）。

#### [NEW] `backend/app/services/tts_providers/` & `backend/app/workers/`
- 统一进程隔离 Worker 适配器：
  - `gpt_sovits_v5.py` + `workers/gpt_sovits_worker.py`
  - `indextts.py` + `workers/indextts_worker.py`
  - `voxcpm2.py` + `workers/voxcpm2_worker.py`
  - `http_api.py`（兼容外部 TTS 服务）
  - `manual_wav.py`（手动上传 WAV/MP3/FLAC 自动重采样至 48kHz 单声道）
- `tts_manager.py` 校验授权、参考声源时长和必要文本。全部来源统一为 48 kHz 单声道 PCM16。按[缓存键](DATA_SCHEMA.md)去重和失效，严格隔离视觉与语音情绪。
- 本地 Worker 采用请求 ID、超时、完整结果校验和有限重试。HTTP 和手动音频走各自适配器，具体约定见[运行时](RUNTIME_BEHAVIOR.md)。

#### [NEW] `backend/app/services/timeline_builder.py`、`cdp_renderer.py`、`render_service.py`、`llm_advisor.py`
- `timeline_builder.py` 按整数采样点拼接，输出 RMS 口型曲线及分段信息。无情绪时清空表达式，槽位在第一帧恢复模型默认值，保留独立的眨眼、呼吸和倾听动作。
- `cdp_renderer.py`：纯 Python 原生 CDP 渲染器（`websockets max_size=None` + `ffmpeg` 管道），完整支持 720p/1080p/**4K**/9:16 与 MP4/WebM(VP9 Alpha)/MOV(ProRes 4444 Alpha)，SSE 推送实时进度与取消清理。
- `llm_advisor.py`：LLM 抽象接口与占位路由（`GET /api/llm/status` 返回 `reserved_for_v2`，`POST /api/llm/suggest-emotions` 返回 `501`，不发起外网请求）。

#### [NEW] `backend/app/routers/{characters.py, projects.py, render.py, models.py, system.py, llm.py}` & `main.py`
- 只监听回环，校验 Host、写请求来源与会话令牌。生产托管前端三入口，资源按 ID 授权读取。系统接口提供 `GET /api/system/health` 和 `GET /api/system/status`。
- 导出任务通过 `POST /api/render/jobs` 提交工程版本和规格。模型和导出任务均提供 `GET /api/{models|render}/jobs/{job_id}`、其 `/events` SSE 和同一任务地址的 DELETE 取消操作。
- 新增 `models.py` 路由组：
  - `GET /api/models/catalog`（各主流 TTS 引擎状态、显存/磁盘预检结果、是否检测到本机现成环境）
  - `POST /api/models/network/probe`（实时测速并推荐最优镜像）
  - `POST /api/models/ffmpeg/install`（补齐 FFmpeg 与 FFprobe，静态路由先于动态引擎路由注册）
  - `POST /api/models/{engine_id}/install` 和 `POST /api/models/jobs/{job_id}/resume`（恢复已暂停的安装）
  - `POST /api/models/{engine_id}/adopt`（关联）、`POST /api/models/{engine_id}/activate`（默认）、`POST /api/models/{engine_id}/test`（发声）、`DELETE /api/models/{engine_id}`（按归属卸载或解除关联）

---

### 4. 全图形化 5 页 Web 工作台 (`frontend/`)

#### [NEW] `frontend/`（React 19 + TypeScript + Vite 6 + Tailwind 4 + PixiJS 6.5.10 + `pixi-live2d-display@0.4.0`）
- 多入口构建 `index.html`、`render-stage.html`、`slot.html`，随包提供允许分发的本地 Cubism Core。`slotRuntime.ts`、`stageCompositor.ts`、`livePreviewPlayer.ts` 共用[逐帧行为](RUNTIME_BEHAVIOR.md)，在角色槽验证清除表情、听者闭嘴及定位重播。
- 5 大核心页面与首次引导条
  1. **`StudioPage.tsx`** 支持工程新建、打开、保存、另存、恢复，双人预览、进度跳转、背景及站位调节，文本导入与卡片编辑。支持视觉情绪、可选语音情绪、音色、重抽 Seed、手动音频、调序、停顿、合成试听及快照导出。
  2. **`CharactersPage.tsx`** 支持角色和模型导入、表情预览、别名、组合映射、参数微调、恢复中性。音色管理包含参考音频、参考文本、语言、授权确认、试听和删除。
  3. **`ModelHubPage.tsx`（模型中心 / 一键部署商店）** ⭐：
     - 展示显卡、空间、缺件、脱敏测速结果。来源策略与代理分开配置。
     - 卡片按能力显示安装、复用、测试发声、默认、显存释放、解除关联或卸载。展示安装进度、脱敏日志、取消与恢复，手动音频和 HTTP 无需安装 GPU 环境。
     - 缺失 `ffmpeg` 时提供醒目的一键安装卡片。
  4. **`ExportsPage.tsx`** 列出成片规格和历史，支持播放、原片下载与删除。浏览器无法直接播放时生成有标注的 MP4 预览代理。
  5. **`SettingsPage.tsx`（系统设置与环境自检）**：所有底层路径与参数（TTS 路径覆写、Chrome/Edge、`ffmpeg`、默认分辨率/帧率/GPU 模式、音频服务参数）在网页编辑，保存至 `data/settings.json`。合规记录和 LLM 预留状态只读。

---

### 5. 演示初始化、发行包与交付手册 (`scripts/`, `docs/`)

#### [NEW] `scripts/bootstrap_demo.py`
- 仅在开发环境映射本地测试模型、参考 WAV 与 `docs/test_script.json`，保留参考文本，缺件时提示选择。使用[数据契约](DATA_SCHEMA.md)的演示迁移规则。

#### [NEW] `scripts/build_release.py`
- 为 Windows 和 Linux 分别生成发行包及摘要清单，包含根目录启动入口、基础引导脚本、后端及锁文件、引擎清单、前端三入口和本地依赖、手册及第三方声明。采用发布文件白名单，排除用户数据、凭据、虚拟环境、原型、测试模型与私人声源。发包前在干净目录解压执行 M7。

#### [NEW] `docs/DELIVERY_GUIDE.md`
- 面向首次使用者的图文操作手册：
  1. Windows 双击 `start.bat` / Linux 运行 `start.sh` 首次自动装机；
  2. 在模型中心按预检结果安装、关联引擎或选择手动音频。发声测试缺素材时展示待验证状态。
  3. 导入角色、绑定表情，确认授权后上传参考配音并填写参考文本及语言。返回模型中心完成待验证项目。
  4. 打开网页「剧本演播台」：粘贴台词 -> 一键合成试看 -> 导出 1080p/4K/透明通道视频直接拖进剪映或 PR；
  5. 常见问题白话排查（无 N 卡怎么办、下载慢怎么切镜像/填代理、透明视频在剪映/PR 怎么用）+ 声音权合规声明。

---

## 验证与交付

详细通过条件以[验收矩阵](ACCEPTANCE.md)为准。每个里程碑保存用例结果、失败原因和可复查证据。

### 开发环境

以下命令使用容器中的项目挂载路径，供相关模块实现后执行。依赖锁定后使用冻结安装。

```bash
podman exec -w /root/Projects/GGYY_LLMLive2D for-agents /root/workspace/gpt-sovits-v5/.venv/bin/python -m unittest discover -s backend/tests -v
podman exec -w /root/Projects/GGYY_LLMLive2D/frontend for-agents pnpm install --frozen-lockfile
podman exec -w /root/Projects/GGYY_LLMLive2D/frontend for-agents pnpm run build
```

- 后端覆盖路径与导入、数据迁移、工程冲突、Worker、缓存、时间轴、安装恢复、API 和合规门控。生产构建要求 TypeScript 无错误，三入口与本地静态资源齐全。
- 启动生产 FastAPI，复用可用的本地引擎并测试真实发声。CLI 执行 `--list` 和 `--dry-run --engine gpt_sovits_v5 --mirror cn`，不覆盖已有环境。
- 验证六句演播与独立边界剧本，在真实角色槽取值。测试 MP4、WebM、MOV、4K、竖屏及 60 fps，透明度按解码后的 Alpha 像素判定。
- 用浏览器完成五页操作、任务取消和重连，核对原片下载与预览代理。

### 发布环境

从发行包全新安装，分别验证 Windows 和 Linux、手动音频、断网运行、跨进程互斥、失败恢复及卸载。独立记录真实下载与磁盘峰值，回填引擎清单。实测结果未覆盖的组合明确标为待验证。
