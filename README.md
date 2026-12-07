# 泰语视频 → 中文硬字幕流水线（thui_subtitle）

一条「**泰语视频 → 中文硬字幕**」的完整处理流水线，基于 faster-whisper 做泰语语音识别（ASR），本地 Ollama 大模型做泰译中，配合 ffmpeg 烧录成硬字幕。

所有脚本都是**独立 CLI 脚本**，彼此之间没有 import 关系，靠命令行参数和文件路径串联，可按步骤逐步执行。

---

## 一、目录结构

```
thui_subtitle/
├── download_thaipbs.py   # 从 ThaiPBS 剧集页面一键下载视频
├── asr_whisper.py        # 泰语语音识别（faster-whisper large-v3）→ 泰语 SRT
├── clean_asr.py          # 清洗 ASR 输出（去英文/乱码）
├── ollama_translate.py   # 泰语 → 简体中文（本地 Ollama qwen3-8b）
├── refine_thai.py        # 二次精修：强制重译残留泰文
├── resync_subtitle.py    # 字幕时间轴同步诊断 + 对齐
├── translate_srt.py      # 旧版翻译（Google 免费接口 + ClashX 代理）
├── assets/
│   ├── audio/            # 16kHz 单声道 WAV（ASR 输入）
│   ├── video/            # 原始视频 + 烧录成品 mp4
│   ├── subtitle/         # 已有/中间字幕（.srt / .ass）
│   └── screenshots/      # 验证用视频帧截图
├── models/
│   ├── Modelfile         # Ollama 自定义模型构建文件
│   └── Qwen3-8B-Q4_K_M.gguf  # 模型权重
├── docs/                 # （空）
└── .venv/                # 虚拟环境（含 yt-dlp、faster-whisper 等）
```

---

## 二、整体流水线（原始视频 → 中文硬字幕）

```
[视频来源: ThaiPBS 网页]
        │
        ▼
download_thaipbs.py  "https://.../episodes/XXXX"  →  xxx.mp4     （下载原始视频）
        │
        ▼
ffmpeg  (外部命令)   xxx.mp4 → 16kHz 单声道 WAV
        │   ffmpeg -i xxx.mp4 -ar 16000 -ac 1 thui_ep1_16k.wav
        ▼
asr_whisper.py   thui_ep1_16k.wav → thui_audio.v2.srt        （泰语 ASR）
        ▼
clean_asr.py     thui_audio.v2.srt → thui_audio.v2.clean.srt （去英文/乱码）
        ▼
ollama_translate.py  thui_audio.v2.clean.srt → thui_audio.zh.qwen.srt  （泰→简中）
        ▼
refine_thai.py   thui_audio.zh.qwen.srt (+ --src 原始泰语) → 覆盖写回   （精修残留泰文）
        ▼
resync_subtitle.py --apply --mode safe  thui_audio.zh.qwen.srt + WAV → thui_audio.zh.qwen.sync.srt
        ▼                                   （时间轴对齐）
ffmpeg  把 sync.srt 转 .ass 或直接烧录进 mp4 → 硬字幕成品.mp4
        ▼
[最终: 中文硬字幕视频]
```

**推荐运行顺序**：下载 → ffmpeg 抽音频转 WAV → asr_whisper → clean_asr → ollama_translate → refine_thai（可选）→ resync_subtitle（--apply）→ ffmpeg 烧录。

> ⚠️ **关键约束**：`asr_whisper.py` 的 `load_audio()` 要求输入为 **16kHz、单声道、16-bit WAV**，否则 assert 失败。必须先用 ffmpeg 转换。

---

## 三、逐步详解

### 1. 下载视频（download_thaipbs.py）

从 ThaiPBS 剧集页面链接下载视频 MP4，作为整个流水线的素材来源。

```bash
# 先激活虚拟环境（脚本内 yt-dlp 用相对路径 .venv/bin/yt-dlp）
source .venv/bin/activate

python download_thaipbs.py "https://www.thaipbs.or.th/program/Thui/episodes/108338"
python download_thaipbs.py "<页面URL>" --quality 720p     # 指定清晰度
python download_thaipbs.py "<页面URL>" --list              # 只列出可用清晰度，不下载
```

| 参数 | 说明 |
|------|------|
| `--quality` | `1080p`（默认）/ `720p` / `480p` / `240p`，不在列表则回退到最高可用 |
| `--out` | 输出文件名，默认自动用页面标题 |
| `--list` | 只列出格式不下载 |

> 若 URL 不是 `.m3u8`，脚本先让 yt-dlp `-F` 探测；失败则回退用正则找页面里的 `.m3u8`/`.mp4` 源再探测。

### 2. 抽音频转 WAV（ffmpeg，外部命令）

```bash
ffmpeg -i 下载的视频.mp4 -ar 16000 -ac 1 -c:a pcm_s16le assets/audio/thui_ep1_16k.wav
```

必须输出 **16kHz、单声道、16-bit** WAV，否则下一步 `asr_whisper.py` 的 assert 会失败。

### 3. 泰语语音识别（asr_whisper.py）

用 faster-whisper 的 `large-v3` 模型把 WAV 识别成**泰语 SRT**。

```bash
source .venv/bin/activate
python asr_whisper.py --audio assets/audio/thui_ep1_16k.wav --output thui_audio.v2.srt
```

| 参数 | 默认 | 说明 |
|------|------|------|
| `--audio` | `thui_ep1_16k.wav` | 输入 WAV（16kHz 单声道 16-bit） |
| `--output` | `thui_audio.v2.srt` | 输出泰语 SRT |
| `--model` | `large-v3` | Whisper 模型 |
| `--chunk` | `300` | 分块秒数（长音频避免 MPS 卡死） |
| `--overlap` | `1.0` | 块间重叠秒数 |
| `--min-gap` | `0.4` | 词间合并阈值 |
| `--max-dur` | `6.0` | 单条字幕最大时长 |
| `--min-words` | `2` | 最少词数 |
| `--device` | `cpu` | `cpu`/`mps`（MPS 可能不稳） |
| `--compute` | `int8` | 计算类型 |

> 长音频在 MPS 后端可能卡死，默认用 `cpu`。

### 4. 清洗 ASR 输出（clean_asr.py）

清理泰语字幕：删除 whisper 幻觉出的英文单词和乱码，只保留泰语文本；泰文字符数低于阈值（默认 3）的条目整条删除。

```bash
python clean_asr.py --input thui_audio.v2.srt --output thui_audio.v2.clean.srt --min-thai 3
```

运行结束打印「保留 N 条, 删除 M 条」。

### 5. 泰语 → 简体中文（ollama_translate.py）

调用本地 Ollama 的 `qwen3-8b` 模型，把泰语 SRT 批量翻译成简体中文。**这是主翻译步骤**。

```bash
python ollama_translate.py --input thui_audio.v2.clean.srt --output thui_audio.zh.qwen.srt
python ollama_translate.py --input xx.srt --output yy.srt --batch 20 --limit 10   # 测试只翻前10条
python ollama_translate.py --input xx.srt --output yy.srt --resume               # 断点续传
```

| 参数 | 默认 | 说明 |
|------|------|------|
| `--input` | `thui_audio.srt` | 输入泰语 SRT |
| `--output` | `thui_audio.zh.qwen.srt` | 输出中文 SRT |
| `--batch` | `20` | 每批条数 |
| `--limit` | `0` | 只翻前 N 条（0=全部） |
| `--offset` | `0` | 跳过前 N 条 |
| `--resume` | — | 输出已存在则从已有条数续传 |

> **前置条件**：本地 Ollama 正在运行，且已 `ollama create` 好 `qwen3-8b` 模型（来源 `models/Qwen3-8B-Q4_K_M.gguf`）。
> 输出 JSON 长度必须等于本批条数才被接受，否则重试（最多 3 次），失败批次写原文兜底。

### 6. 二次精修残留泰文（refine_thai.py，可选）

检查翻译结果，凡是仍含泰文字符的条目，强制用 Ollama 重新翻译成简体中文。

```bash
python refine_thai.py --input thui_audio.zh.qwen.srt --src thui_audio.v2.clean.srt --batch 12
```

> ⚠️ 默认 `--input` 与 `--output` 相同（**原地覆盖**），建议先备份。源文本优先用原始泰语转写，为空则用当前文本。

### 7. 时间轴同步（resync_subtitle.py）

对音频做语音能量检测（VAD 式阈值），得到真实语音段；把每条字幕起始时间与最近语音段匹配，计算偏移。`--dry-run` 只诊断输出统计，`--apply` 才写修正版。

```bash
# 先诊断（默认 dry-run，不写文件）
python resync_subtitle.py --sub thui_audio.zh.qwen.srt --audio assets/audio/thui_ep1_16k.wav

# 再应用（--apply 才落盘）
python resync_subtitle.py --sub thui_audio.zh.qwen.srt --audio assets/audio/thui_ep1_16k.wav \
                          --apply --mode safe --out thui_audio.zh.qwen.sync.srt
```

| 参数 | 默认 | 说明 |
|------|------|------|
| `--sub` | `thui_audio.zh.qwen.srt` | 输入 SRT |
| `--audio` | `thui_ep1_16k.wav` | 输入 WAV（做语音检测） |
| `--mode` | `shift` | `shift`=整体平移中位数 / `align`=逐条对齐 / `safe`=保守对齐 |
| `--out` | `thui_audio.zh.qwen.sync.srt` | 输出 SRT |
| `--thr` | `0.02` | 语音能量阈值 |
| `--max-drift` | `1.5` | 最大漂移（safe 模式） |
| `--apply` | — | 需加才写文件；默认 dry-run 只打印统计 |

### 8. 烧录硬字幕（ffmpeg，外部命令）

把最终 SRT 转成 `.ass`（可用样式）并烧录进视频：

```bash
# 示例：直接用 SRT 烧录
ffmpeg -i 视频.mp4 -vf "subtitles=thui_audio.zh.qwen.sync.srt" -c:a copy 硬字幕成品.mp4
```

也可先转 `.ass` 再烧录（assets/subtitle/ 下有 `.ass` 示例）。

---

## 四、旧版替代方案（translate_srt.py）

泰语 → 简体中文批量翻译，使用 **Google Translate 免费接口**，走本地 ClashX 代理。**不建议作为主流程**，是较旧的替代方案（相对 `ollama_translate.py`）。

```bash
python translate_srt.py   # 无参数，路径在 main() 内硬编码
```

- 输入 `thui_audio.srt`，输出 `thui_audio.zh.srt`。
- 需要 ClashX 代理监听 `127.0.0.1:7890`；免费接口可能限流，靠重试和 0.4s 间隔缓解。
- 若翻译行数与原文不一致，拆分会错位。

---

## 五、依赖准备

### 5.1 虚拟环境

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install faster-whisper requests numpy
# 下载用
pip install yt-dlp
```

> `download_thaipbs.py` 内 yt-dlp 路径硬编码为 `.venv/bin/yt-dlp`，必须在项目根目录下运行且 `.venv` 已装好 yt-dlp。

### 5.2 Ollama 模型（qwen3-8b）

`models/` 下有 `Modelfile` 和 `Qwen3-8B-Q4_K_M.gguf`，用它构建 Ollama 模型：

```bash
cd models
ollama create qwen3-8b -f Modelfile
ollama run qwen3-8b   # 验证
```

需要本地 Ollama 服务在 `http://localhost:11434` 运行。

---

## 六、注意事项

- **WAV 格式强约束**：ASR 输入必须 16kHz、单声道、16-bit，否则 `load_audio()` assert 失败。
- **模型权重**：`Qwen3-8B-Q4_K_M.gguf` 较大，首次 `ollama create` 需导入。
- **长视频**：`asr_whisper.py` 分块处理（默认 300s/块、1s 重叠），避免 MPS 卡死。
- **精修会原地覆盖**：`refine_thai.py` 默认覆盖输出，建议备份。
- **时间轴**：`resync_subtitle.py` 默认 `--dry-run` 只诊断，必须加 `--apply` 才写文件。
