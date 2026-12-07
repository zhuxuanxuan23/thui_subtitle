#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
使用 faster-whisper large-v3 重新识别泰语音频为 SRT（分块处理版）。

分块处理：把音频按 --chunk 秒切块，逐块识别，避免长音频在 experimental
MPS 后端卡死；每块完成打印明确进度，块间留 --overlap 秒重叠并去重。

用法:
  python asr_whisper.py [--audio thui_ep1_16k.wav] [--output thui_audio.v2.srt]
                        [--model large-v3] [--chunk 300] [--overlap 1.0]
                        [--device cpu] [--min-gap 0.4] [--max-dur 6.0]
"""
import argparse
import sys
import time
import wave

import numpy as np
from faster_whisper import WhisperModel


def fmt_ts(sec):
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def load_audio(path):
    """读取 16kHz 单声道 16-bit WAV，返回 float32 numpy 数组。"""
    with wave.open(path, "rb") as wf:
        assert wf.getnchannels() == 1, "需要单声道"
        assert wf.getsampwidth() == 2, "需要 16-bit"
        data = wf.readframes(wf.getnframes())
    return np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0


def build_srt(blocks):
    """blocks: list of (start, end, text)，生成 SRT 文本。"""
    lines = []
    for i, (st, en, text) in enumerate(blocks, 1):
        lines.append(str(i))
        lines.append(f"{fmt_ts(st)} --> {fmt_ts(en)}")
        lines.append(text)
        lines.append("")
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--audio", default="thui_ep1_16k.wav")
    ap.add_argument("--output", default="thui_audio.v2.srt")
    ap.add_argument("--model", default="large-v3")
    ap.add_argument("--chunk", type=float, default=300.0, help="分块时长(秒)")
    ap.add_argument("--overlap", type=float, default=1.0, help="块间重叠(秒)，用于消除边界切词")
    ap.add_argument("--min-gap", type=float, default=0.4, help="词间合并最小间隔(秒)")
    ap.add_argument("--max-dur", type=float, default=6.0, help="块最大时长(秒)")
    ap.add_argument("--min-words", type=int, default=2, help="块最小词数")
    ap.add_argument("--vad-ms", type=int, default=500, help="VAD最小静音时长(ms)")
    ap.add_argument("--device", default="cpu", help="推理设备: cpu/mps")
    ap.add_argument("--compute", default="int8", help="计算精度: int8/int8_float16/float16")
    args = ap.parse_args()

    print(f"加载模型 {args.model} (device={args.device}, compute={args.compute}) ...", flush=True)
    t0 = time.time()
    try:
        model = WhisperModel(args.model, device=args.device, compute_type=args.compute)
    except Exception as e:
        print(f"{args.device} 不可用 ({e})，回退 CPU int8", flush=True)
        model = WhisperModel(args.model, device="cpu", compute_type="int8")
    print(f"模型加载完成 ({time.time()-t0:.1f}s)", flush=True)

    audio = load_audio(args.audio)
    sr = 16000
    total = len(audio) / sr
    print(f"音频: {total:.1f}s, 分块 {args.chunk:.0f}s, 共 {int(total/args.chunk)+1} 块", flush=True)

    all_blocks = []
    chunk_sec = args.chunk
    overlap_sec = args.overlap
    pos = 0.0
    while pos < total:
        start_off = pos
        seg = audio[int(pos * sr): int(min(pos + chunk_sec, total) * sr)]
        seg_sec = len(seg) / sr
        t0 = time.time()
        segments, info = model.transcribe(
            seg,
            language="th",
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": args.vad_ms},
            word_timestamps=True,
            beam_size=5,
            condition_on_previous_text=True,
        )
        # 收集词并加偏移
        words = []
        for s in segments:
            for w in (s.words or []):
                word = (w.word or "").strip()
                if word:
                    words.append((w.start + start_off, w.end + start_off, word))
        # 按 gap 合并成块
        blks = []
        cur = []
        for wst, wen, word in words:
            if cur:
                gap = wst - cur[-1][1]
                dur = wen - cur[0][0]
                if gap > args.min_gap or dur > args.max_dur:
                    if len(cur) >= args.min_words:
                        blks.append(cur)
                    elif blks and (wst - blks[-1][-1][1]) < args.min_gap * 2:
                        blks[-1].extend(cur)
                    else:
                        blks.append(cur)
                    cur = []
            cur.append((wst, wen, word))
        if cur:
            if len(cur) >= args.min_words:
                blks.append(cur)
            elif blks:
                blks[-1].extend(cur)
            else:
                blks.append(cur)
        # 转为 (start, end, text)
        for blk in blks:
            text = "".join(w for _, _, w in blk)
            all_blocks.append((blk[0][0], blk[-1][1], text))
        print(f"  块 {pos:.0f}-{pos+seg_sec:.0f}s 完成: {len(blks)} 条, 用时 {time.time()-t0:.1f}s", flush=True)
        pos += chunk_sec - overlap_sec

    # 去除重叠块的重复（按时间排序，删除与上一块终点过近的条目）
    all_blocks.sort(key=lambda x: x[0])
    merged = []
    for st, en, text in all_blocks:
        if merged and st < merged[-1][1] - 0.05:
            # 与上一块重叠：若文本相同则跳过，否则保留（避免重叠处重复）
            if text == merged[-1][2]:
                continue
        merged.append((st, en, text))
    # 最终时间排序并重新编号
    merged.sort(key=lambda x: x[0])

    with open(args.output, "w", encoding="utf-8") as f:
        f.write(build_srt(merged))
    print(f"写入 {args.output}，共 {len(merged)} 条字幕", flush=True)


if __name__ == "__main__":
    main()
