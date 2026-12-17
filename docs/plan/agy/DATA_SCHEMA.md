# 数据契约与工程生命周期

[返回实施计划](implementation_plan.md) · [运行时](RUNTIME_BEHAVIOR.md) · [验收](ACCEPTANCE.md)

本文定义 V1 落盘格式和跨模块边界。示例中的哈希仅演示字段格式，不对应可下载的文件。

## 存储与版本

```text
data/
  settings.json
  characters/<character_id>/
    character.json
    model/
    voices/<sha256>.wav
  projects/<project_id>/
    project.json
    imports/<sha256>.wav
    audio_cache/<cache_key>/{audio.wav,meta.json}
    builds/<build_id>/{timeline.json,dialogue.wav}
  jobs/<job_id>/{status.json,snapshot.json,inputs/}
  exports/<job_id>/{manifest.json,video.<ext>}
  tts_engines/<engine_id>/
```

- 独立持久化 JSON 文档使用 UTF-8、整数 `schema_version: 1`。可编辑文档另有递增的 `revision`。时间戳使用 UTC ISO 8601，时长以整数毫秒或采样点表示，字段名带单位。
- 新建对象生成不可变 ID。导入演示数据可沿用 `guanguan`、`line_01` 等合法 ID。限定为 1–64 个 ASCII 字母、数字、下划线或连字符，拒绝 Windows 保留设备名，按大小写不敏感检查冲突。角色显示名、音色名与情绪别名仅供 UI 和文本解析使用。
- 角色和工程中的文件路径相对于各自目录，统一使用 `/`。后端解析后校验归属，拒绝绝对路径、越界和指向外部的链接。外部路径只保存在本机设置，导入目录时复制选中的资源。开发演示如使用链接，显式登记只读来源，成片快照复制真实内容。
- 写入前校验版本与引用。同目录临时文件写完、刷新并原子替换，保留上一份有效版本。旧格式先备份再逐版迁移，未知新版本只读并提示升级。派生缓存不兼容时可重建。
- `settings.json` 保存网络策略、引擎登记与默认值、渲染默认值、合规提示版本和未启用的 LLM 配置。优先级为本次显式参数、已保存设置、环境默认值、内置默认值。代理密码和 API 密钥由本机凭据存储或本次会话提供，设置只记引用。端口和数据根目录由启动器在读设置前确定。

## 角色与音色

```json
{
  "schema_version": 1,
  "revision": 3,
  "id": "guanguan",
  "name": "关关",
  "model_file": "model/model.model3.json",
  "default_voice_id": "default",
  "mouth_param": "ParamMouthOpenY",
  "mouth_max": 1.55,
  "emotions": {
    "happy": {
      "label": "开心",
      "expression_files": ["model/expressions/Param3.exp3.json", "model/expressions/Param.exp3.json"],
      "params": {"ParamMouthForm": 0.9}
    }
  },
  "voices": {
    "default": {
      "name": "默认",
      "reference_sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
      "prompt_text": "你好，显卡已经完成了这次语音合成。",
      "prompt_lang": "all_zh",
      "consent": {"confirmed": true, "policy_version": 1, "confirmed_at": "2026-12-17T06:00:00Z"}
    }
  }
}
```

- `model_file` 唯一确定入口。发现多个入口时先让用户选择。扫描器列出缺失纹理、MOC、物理文件、未知参数和失效表情。入口和必要依赖不全时禁止预览及导出。
- `expression_files` 顺序有意义。`params` 为最终静态覆写，值必须有限。口型参数可手动指定，幅度按模型范围限制。中性直接用 `null` 表示，不要求存在名为 neutral 的表情。
- 解码参考音频后以采样点验证 3–10 秒，含端点。音频规范化后按 WAV 内容哈希保存，替换音频新建文件并重新确认授权。服务端检查每份参考音频的确认记录，全局弹窗状态不能替代该记录。GPT-SoVITS V5 还要求非空参考文本和参考语言。默认音色由 default_voice_id 引用，可为空。无音色的角色可用手动台词音频。

## 工程与台词

```json
{
  "schema_version": 1,
  "id": "demo",
  "revision": 7,
  "title": "双人演播",
  "engine_id": "gpt_sovits_v5",
  "cast": {
    "left": {"character_id": "guanguan", "x": 0.26, "y": 1.0, "scale": 1.82, "z_index": 0},
    "right": {"character_id": "yingying", "x": 0.74, "y": 1.0, "scale": 1.98, "z_index": 1}
  },
  "stage": {"resolution": "1080p", "fps": 30, "background": "studio", "format": "mp4"},
  "intro_ms": 500,
  "outro_ms": 800,
  "lines": [
    {
      "id": "line_01",
      "speaker": "guanguan",
      "text": "大家好呀！",
      "emotion": "happy",
      "audio_source": "tts",
      "voice_preset": "default",
      "voice_emotion": null,
      "text_lang": "all_zh",
      "seed": 42,
      "inference": {},
      "pause_after_ms": 350
    }
  ]
}
```

| 字段 | 约束和编辑行为 |
| --- | --- |
| `cast` | 双槽各引用一个不同角色，`speaker` 必须属于当前阵容。位置按全幅归一化，锚点为模型中心，缩放相对于画幅高度且大于 0。可追加槽位级 `mouth_max` 覆盖角色默认值。 |
| `engine_id` | 新建时复制当前默认引擎，未配置时使用 manual。允许 `manual` 和 `http_api`。改变系统默认值不改变已有工程。显式更换引擎时提示受影响的台词。 |
| `stage` | 枚举及组合见运行时。纯色另存 `color`，格式为 `#RRGGBB`。 |
| `lines` | 数组顺序为演播顺序。台词 ID 在工程内唯一，重排保持 ID 和 Seed，复制行分配新 ID。片头、片尾和停顿均为非负整数，末句停顿也生效。 |
| `emotion` / `voice_emotion` | 前者是角色内的视觉情绪 ID，后者是引擎支持的语音情绪 ID，均可为 null。未支持语音情绪的引擎禁用该控件，非空输入返回字段错误。 |
| `audio_source` | `tts` 使用工程引擎、音色与合成选项。`manual` 增加 `import_sha256` 指向工程 imports，允许省略 TTS 专属字段。手动文件不受参考音频时长约束，批量合成跳过该行。 |
| `seed` / `inference` | 首次创建 TTS 行时生成并保存非负 31 位整数 Seed，仅主动重抽时更新。推理参数按引擎校验并展开默认值。引擎不支持的选项禁用，不承诺跨硬件逐样本相同。 |

**文本导入导出。** 支持 `关关(默认)[开心]: 台词`，也接受全角括号、【】和中文冒号。以首个标签外的冒号分隔，保留正文内部标点。省略音色时取角色默认音色，省略表情时置 null。名称歧义或缺少说话人时报原始行号，未知表情警告后按中性处理。先预览再提交，解析失败不覆盖原工程。纯文本只交换说话人、音色、视觉情绪和台词，完整往返使用工程 JSON 与对应资产。

**演示迁移。** [六句示例](../../test_script.json) 中的 `characters` 先映射为角色和槽位。将参考文件导入 voices，保留 `reference_prompt`，不写入容器绝对路径。原 `pause_ms` 仅用于句间，末句设为 0。示例若缺少本机素材，列明缺项并允许重新选择，不自动确认声源使用权。

## 缓存与失效

后端按以下对象计算 `cache_key = SHA-256(UTF-8(规范 JSON))`，小写十六进制编码。所有对象键递归排序，数组保持顺序，字符串用 NFC，换行归一到 LF，去掉 JSON 分隔空白，禁止非有限数值。由同一后端函数展开参数和序列化。

| 参与键计算 | 不参与键计算 |
| --- | --- |
| 缓存格式版本、音频转换版本、引擎 ID、适配器版本、源码和权重指纹、有效推理配置 | 工程 ID、台词 ID、顺序、角色显示名 |
| 最终合成文本及语言、参考 WAV 哈希、参考文本及语言、语音情绪、有效 Seed | 视觉情绪、站位、嘴型幅度、停顿、背景、帧率、分辨率 |

- 外部引擎以实际版本与权重指纹标识。HTTP 使用不含密钥的服务配置 ID、模型名和版本，无法标识版本时关闭跨请求复用。手动音频只按来源内容和转换版本寻址。
- 命中前确认授权、音频哈希、采样率、声道和采样数。`meta.json` 记录这些技术字段、引擎指纹和生成时间，不复制密钥或授权凭据。校验失败标为待生成。同键并发只合成一次，失败、取消和空音频均不发布缓存。
- 行状态由当前输入与任务推导为 `missing / stale / queued / running / ready / failed`。任务完成时再次比较当前输入键，过期结果只能入缓存，不可替换用户后来编辑的行。视觉编辑重建舞台状态，停顿及重排重建拼接和时间轴。

## 时间轴、保存与快照

- `timeline.json` 包含 `schema_version, build_id, sample_rate, fps, total_samples, total_frames, segments`。每段包含 `line_id, speaker, start_sample, end_sample, emotion, mouth_curve`，以半开区间表示。口型数组覆盖该段内所有全局帧起点。精确取帧规则见[运行时](RUNTIME_BEHAVIOR.md)。
- 支持新建、打开、显式保存、另存为。编辑停止 1 秒自动保存，导出前等待保存完成。写入带基准 revision，冲突返回 409 并提供重新加载或另存。另存为复制工程及手动音频，角色保持引用。重启时提供上一有效版本恢复。
- 删除角色或音色前展示引用工程，存在引用时要求先替换或移除引用。外部文件丢失时保留工程，标出受影响行，阻止依赖它的操作。拒绝静默换角色、换声音或导出缺音频的成片。
- 导出入队前绑定工程 revision、角色配置、全部模型依赖及表情、已验证的音频、时间轴、渲染参数与资源哈希。将可变文件复制到任务目录，按内容寻址的不可变文件可锁定引用。校验复制前后版本和哈希，若变化则重试或提示重新提交。
- 排队后只读快照，允许继续编辑。完成后原子发布成片和 manifest，记录任务 ID、工程版本、规格、时长、大小、创建时间与文件哈希。终态释放锁和临时输入，失败与取消只保留脱敏状态。清理缓存时跳过活跃引用。
