#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
二次精修：对含泰文残留的字幕条目强制重新翻译成简体中文。
用法: python refine_thai.py [--input xxx.zh.qwen.srt] [--output xxx.zh.qwen.srt] [--src xxx.srt]
"""
import argparse
import json
import re
import time

import requests

OLLAMA_URL = "http://localhost:11434/api/chat"
MODEL = "qwen3-8b"

SYSTEM_PROMPT = (
    "你是一位专业的影视字幕翻译，精通泰语和简体中文。"
    "你收到一批泰语字幕，其中部分条目可能因语音识别噪声而不完整或含乱码。"
    "你的任务是：把每一条泰语字幕都翻译成简体中文，不得保留任何泰语原文。"
    "即使某条原文不完整、含噪声或乱码，也要结合语境和上下文推断其含义，译成通顺自然的中文。"
    "人名、地名、专有名词采用常见音译。"
    "只输出 JSON 数组，不要输出任何解释、注释或 markdown 代码块。"
)

USER_PROMPT_TEMPLATE = (
    "以下是需要翻译的泰语字幕，以 JSON 对象给出（key=编号，value=泰语文本）。\n"
    "请把每一条都翻译成简体中文，输出一个 JSON 数组，第 i 个元素对应第 i 条译文。\n"
    "严格要求：任何一条都不得保留泰语或泰文字符；即使原文模糊，也要尽力译成合理中文。\n"
    "只输出 JSON 数组本身，例如：[\"译文1\",\"译文2\"]。\n\n"
    "字幕：{subs_json}"
)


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


def call_ollama(prompt, temperature=0.1):
    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        "stream": False,
        "think": False,
        "options": {"temperature": temperature},
    }
    resp = requests.post(OLLAMA_URL, json=payload, timeout=600)
    resp.raise_for_status()
    return resp.json().get("message", {}).get("content", "")


def extract_json_array(text):
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    try:
        arr = json.loads(text)
        if isinstance(arr, list):
            return arr
    except Exception:
        pass
    start, end = text.find("["), text.rfind("]")
    if start != -1 and end != -1 and end > start:
        try:
            arr = json.loads(text[start : end + 1])
            if isinstance(arr, list):
                return arr
        except Exception:
            pass
    return None


def has_thai(text):
    return bool(re.search(r"[\u0e00-\u0e7f]", text))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="thui_audio.zh.qwen.srt")
    ap.add_argument("--output", default="thui_audio.zh.qwen.srt")
    ap.add_argument("--src", default="thui_audio.srt", help="原始泰语字幕源")
    ap.add_argument("--batch", type=int, default=12)
    args = ap.parse_args()

    cur_entries = parse_srt(args.input)
    src_map = {idx: text for idx, _, text in parse_srt(args.src)}

    # 找出含泰文的条目
    target = [(idx, tc, text) for idx, tc, text in cur_entries if has_thai(text)]
    if not target:
        print("没有需要精修的条目", flush=True)
        return

    print(f"需要精修 {len(target)} 条", flush=True)

    # 构建替换映射
    replacements = {}
    total = len(target)
    for start in range(0, total, args.batch):
        chunk = target[start : start + args.batch]
        subs = {}
        for idx, _, _ in chunk:
            # 优先用原始泰语转写作为源，若为空用当前文本
            src_text = src_map.get(idx) or ""
            subs[str(idx)] = src_text if src_text else ""
        prompt = USER_PROMPT_TEMPLATE.format(
            subs_json=json.dumps(subs, ensure_ascii=False)
        )
        ok = False
        for attempt in range(4):
            try:
                content = call_ollama(prompt)
                arr = extract_json_array(content)
                if arr is not None and len(arr) == len(chunk):
                    ok = True
                    for (idx, tc, _), trans in zip(chunk, arr):
                        replacements[idx] = str(trans).strip()
                    break
                print(f"  批次 {start//args.batch+1} 格式异常, 重试 {attempt+1}/4", flush=True)
            except Exception as e:
                print(f"  批次 {start//args.batch+1} 异常: {e}, 重试 {attempt+1}/4", flush=True)
            time.sleep(5)
        if not ok:
            print(f"  批次 {start//args.batch+1} 最终失败，保留原文", flush=True)
        print(f"进度: {start+len(chunk)}/{total}", flush=True)

    # 应用替换，写回
    out_lines = []
    for idx, tc, text in cur_entries:
        out_lines.append(str(idx))
        out_lines.append(tc)
        out_lines.append(replacements.get(idx, text))
        out_lines.append("")
    with open(args.output, "w", encoding="utf-8") as f:
        f.write("\n".join(out_lines) + "\n")

    # 报告
    remaining = sum(1 for idx, tc, text in cur_entries if replacements.get(idx, text) and has_thai(replacements.get(idx, text)))
    print(f"完成! 精修 {len(replacements)} 条，剩余泰文残留: {remaining}", flush=True)


if __name__ == "__main__":
    main()
