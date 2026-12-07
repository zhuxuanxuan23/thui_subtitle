#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
字幕时间轴同步诊断 + 自动对齐脚本。

原理：对音频做语音能量检测（VAD 式阈值），得到真实语音段列表；
对每条字幕，在时间轴附近匹配最近的语音段，计算时间偏移。
默认 --dry-run 只诊断输出，不修改文件；--apply 才写修正版。

用法:
  python resync_subtitle.py --sub thui_audio.zh.qwen.srt --audio thui_ep1_16k.wav [--dry-run|--apply] [--mode shift|align]
"""
import argparse
import re
import sys
import wave

import numpy as np


def parse_srt(path):
    entries = []
    with open(path, encoding="utf-8") as f:
        content = f.read().strip()
    blocks = re.split(r"\n\s*\n", content)
    for block in blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        try:
            idx = int(lines[0])
            timecode = lines[1]
            text = "\n".join(lines[2:])
        except (ValueError, IndexError):
            continue
        entries.append((idx, timecode, text))
    return entries


def ts_to_sec(ts):
    """00:01:02,345 -> 62.345"""
    h, m, rest = ts.split(":")
    s, ms = rest.split(",")
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0


def sec_to_ts(sec):
    if sec < 0:
        sec = 0
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def detect_voice(audio, sr, threshold=0.02, min_dur=0.3, merge_gap=0.5):
    """基于能量检测语音段，返回 [(start_sec, end_sec)]。"""
    frame = int(sr * 0.02)  # 20ms 帧
    hop = frame // 2
    n = len(audio)
    if n < frame:
        return []
    # 帧能量
    rms = []
    for i in range(0, n - frame, hop):
        seg = audio[i:i + frame]
        rms.append(float(np.sqrt(np.mean(seg ** 2))))
    times = np.arange(len(rms)) * (hop / sr)
    rms = np.array(rms)
    voiced = rms > threshold
    # 合并语音帧成段
    segs = []
    start = None
    for i, v in enumerate(voiced):
        if v and start is None:
            start = times[i]
        elif not v and start is not None:
            segs.append((start, times[i]))
            start = None
    if start is not None:
        segs.append((start, times[-1] + hop / sr))
    # 合并短间隔，过滤短段
    merged = []
    for st, en in segs:
        if merged and st - merged[-1][1] < merge_gap:
            merged[-1] = (merged[-1][0], en)
        else:
            merged.append((st, en))
    merged = [(st, en) for st, en in merged if en - st >= min_dur]
    return merged


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sub", default="thui_audio.zh.qwen.srt", help="待对齐字幕")
    ap.add_argument("--audio", default="thui_ep1_16k.wav", help="16k 单声道 wav")
    ap.add_argument("--out", default="thui_audio.zh.qwen.sync.srt", help="修正输出")
    ap.add_argument("--mode", choices=["shift", "align", "safe"], default="shift",
                    help="shift=整体平移 align=逐条对齐 safe=保守对齐(限幅+保序)")
    ap.add_argument("--apply", action="store_true", help="实际写文件(默认 dry-run)")
    ap.add_argument("--thr", type=float, default=0.02, help="语音能量阈值")
    ap.add_argument("--max-drift", type=float, default=1.5,
                    help="仅对齐偏移超过该值的条目(秒)，其余保留原时间码")
    args = ap.parse_args()

    entries = parse_srt(args.sub)
    print(f"读取字幕 {len(entries)} 条", flush=True)

    with wave.open(args.audio, "rb") as wf:
        sr = wf.getframerate()
        n = wf.getnframes()
        data = np.frombuffer(wf.readframes(n), dtype=np.int16).astype(np.float32) / 32768.0
    print(f"音频 {n/sr:.1f}s @ {sr}Hz", flush=True)

    voices = detect_voice(data, sr, threshold=args.thr)
    print(f"检测到语音段 {len(voices)} 段", flush=True)

    # 每条字幕: 找最近语音段起点，计算偏移
    deltas = []
    for idx, tc, text in entries:
        m = re.match(r"([\d:,.]+)\s*-->\s*([\d:,.]+)", tc)
        if not m:
            continue
        st = ts_to_sec(m.group(1))
        # 最近的语音段起点
        best = None
        bestd = 1e9
        for vst, ven in voices:
            d = abs(vst - st)
            if d < bestd:
                bestd = d
                best = vst
        if best is not None:
            deltas.append(best - st)

    if not deltas:
        print("无法计算偏移", flush=True)
        return
    deltas = np.array(deltas)
    print("\n=== 偏移统计(秒) ===", flush=True)
    print(f"  均值: {deltas.mean():+.2f}", flush=True)
    print(f"  中位数: {np.median(deltas):+.2f}", flush=True)
    print(f"  标准差: {deltas.std():.2f}", flush=True)
    print(f"  最小: {deltas.min():+.2f}  最大: {deltas.max():+.2f}", flush=True)
    p10, p90 = np.percentile(deltas, 10), np.percentile(deltas, 90)
    print(f"  P10: {p10:+.2f}  P90: {p90:+.2f}", flush=True)

    if not args.apply:
        print("\n[DRY-RUN] 未修改文件。用 --apply 应用。", flush=True)
        return

    # 应用: shift 整体平移 / align 逐条对齐 / safe 保守对齐(限幅+保序)
    shift = float(np.median(deltas))
    # 预解析所有时间码
    parsed = []
    for idx, tc, text in entries:
        m = re.match(r"([\d:,.]+)\s*-->\s*([\d:,.]+)", tc)
        if not m:
            parsed.append((idx, None, None, text))
        else:
            parsed.append((idx, ts_to_sec(m.group(1)), ts_to_sec(m.group(2)), text))

    out_lines = []
    fixed = 0
    kept = 0
    for i, (idx, st, en, text) in enumerate(parsed):
        if st is None:
            out_lines += [str(idx), "", text, ""]
            continue
        # 前一条结束 / 后一条开始（用于保序约束）
        prev_en = parsed[i - 1][2] if i > 0 else None
        next_st = parsed[i + 1][1] if i + 1 < len(parsed) else None
        # 最近语音段
        best = None
        bestd = 1e9
        for vst, ven in voices:
            d = abs(vst - st)
            if d < bestd:
                bestd = d
                best = vst
        nst, nen = st, en
        if args.mode == "shift":
            nst, nen = st + shift, en + shift
            fixed += 1
        elif args.mode == "safe":
            # 只在偏移超阈值时，朝真实语音段方向挪，最多 ±1s，并保序
            if best is not None and bestd > args.max_drift:
                delta = np.clip(best - st, -1.0, 1.0)
                nst = st + delta
                nen = en + delta
                # 保序约束
                if prev_en is not None and nst < prev_en:
                    nst = prev_en
                if next_st is not None and nen > next_st:
                    nen = next_st
                if nst >= nen:
                    nst, nen = st, en
                fixed += 1
            else:
                kept += 1
        elif best is None or bestd <= args.max_drift:
            nst, nen = st, en
            kept += 1
        else:
            nst, nen = best, best + (en - st)
            fixed += 1
        out_lines += [str(idx), f"{sec_to_ts(nst)} --> {sec_to_ts(nen)}", text, ""]
    with open(args.out, "w", encoding="utf-8") as f:
        f.write("\n".join(out_lines) + "\n")
    print(f"\n[APPLIED] 模式={args.mode} 修复={fixed}条 保留={kept}条 输出: {args.out}", flush=True)


if __name__ == "__main__":
    main()
