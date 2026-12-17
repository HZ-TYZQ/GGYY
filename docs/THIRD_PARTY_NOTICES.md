# 第三方组件与开源许可声明 (Third-Party Notices)

本发行包包含或支持按需下载以下第三方开源与专有运行时组件。请在商业或公开发布内容前确认各组件的适用条款。

---

## 1. 随包前端与后端基础组件

| 组件 | 用途 | 许可证 | 说明 |
| --- | --- | --- | --- |
| **Live2D Cubism Core for Web** (`live2dcubismcore.min.js`) | 浏览器端 Live2D `.moc3` 模型骨骼与网格驱动 | Live2D Proprietary Software License | 版权归 Live2D Inc. 所有。随应用以二进制运行时形式分发；商业发行规模若超过免费个体/小型法人门槛，需按 Live2D 官方条款签署出版许可。 |
| **PixiJS 6.5.10** & **pixi-live2d-display 0.4.0** | WebGL 2D 渲染与 Cubism 4 显示适配 | MIT License | 开源前端图形渲染库 |
| **React 19** | Web 工作台用户界面 | MIT License | Meta Platforms, Inc. |
| **FastAPI / Starlette / Pydantic / Uvicorn / HTTPX / Websockets / Filelock** | 本机回环服务、数据校验、CDP 通信与文件锁 | MIT / BSD-3-Clause | 仅通过 `backend/backend.lock` 固定哈希安装 |
| **NumPy / SciPy / SoundFile** | 48 kHz 抗混叠重采样、PCM16 规范化与 RMS 口型包络 | BSD-3-Clause | 音频信号处理 |

---

## 2. 用户在「模型中心」或首次引导中按需下载的独立组件

以下组件默认**不**直接内置于基础精简包中，仅在用户主动启动引导或点击安装按钮时，经 SHA-256 完整性核验后安装至本地 `bin/` 或 `data/tts_engines/`：

| 组件 | 用途 | 许可证与注意事项 |
| --- | --- | --- |
| **uv (`astral-sh/uv`)** | 独立 Python 解释器与隔离虚拟环境准备 | Apache-2.0 / MIT License |
| **FFmpeg / FFprobe (`eugeneware/ffmpeg-static` b6.1.1)** | H.264、VP9 Alpha、ProRes 4444 视频编码与流探测 | **GPLv3**（安装时自动将完整许可证 `FFMPEG-LICENSE.txt` 写入 `bin/` 目录，作为独立进程通过管道调用） |
| **GPT-SoVITS V5 Turbo (`RVC-Boss/GPT-SoVITS`)** | 零样本中文语音合成引擎与预训练权重 | MIT License（请遵守上游对声音克隆合规使用的约束） |
| **IndexTTS 2.5 (`IndexTeam/IndexTTS-2.5`)** | 零样本语音合成引擎与配套权重 | 源码 Apache-2.0；官方预训练权重请查阅上游仓库 `LICENSE` / `DISCLAIMER` 的使用范围说明 |
| **VoxCPM2 (`OpenBMB/VoxCPM2`)** | 端到端零样本语音合成模型 | Apache-2.0 License |

---

## 3. 角色模型与声音资产边界

- 本发行包**不包含**任何第三方 Live2D 角色模型（`.moc3` / 贴图 / `.exp3.json`），亦**不包含**任何真人配音或中之人录音素材。
- 使用者自行导入的一切 Live2D 模型与参考音频均仅存储在本机 `data/` 目录中，不会上传至任何第三方服务器（除非使用者主动配置并确认调用外部 HTTP 配音服务）。
