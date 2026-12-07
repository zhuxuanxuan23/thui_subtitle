#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
使用本地 Ollama Qwen3-8B 将泰语字幕翻译成简体中文。
用法: python ollama_translate.py [--input xxx.srt] [--output xxx.zh.qwen.srt] [--batch N] [--limit N]
"""
import argparse
import json
import re
import sys
import time

import requests

OLLAMA_URL = "http://localhost:11434/api/chat"
MODEL = "qwen3-8b"

SYSTEM_PROMPT = (
    "你是一位专业的影视字幕翻译，精通泰语和简体中文。"
    "你的任务是把泰语字幕逐条翻译成自然、准确、口语化的简体中文，符合中文影视字幕的表达习惯。"
    "翻译要求：\n"
    "1. 准确传达原意，保留剧情语境和人物语气\n"
    "2. 人名、地名、专有名词采用常见音译或约定俗成的译名\n"
    "3. 泰语口语中的语气词、敬语在中文中用合适的对应表达\n"
    "4. 若某条字幕是背景音、歌曲或无法识别的内容，译为最贴近原意的中文\n"
    "5. 只输出 JSON 数组，不要输出解释、注释或 markdown 代码块\n"
)

USER_PROMPT_TEMPLATE = (
    "请将下面的泰语字幕逐条翻译成简体中文。\n"
    "字幕以 JSON 对象形式给出，key 是字幕编号，value 是泰语文本。\n"
    "请按 key 顺序翻译，输出一个 JSON 数组，数组中第 i 个元素对应第 i 条字幕的中文译文。\n"
    "只输出 JSON 数组本身，例如：[\"译文1\",\"译文2\"]，不要包含任何其他文字。\n\n"
    "字幕：{subs_json}"
)


def parse_srt(path):
    """解析 SRT 文件，返回 [(序号, 时间码, 文本列表)]"""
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


def call_ollama(prompt, temperature=0.2):
    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        "stream": False,
        "think": False,  # 禁用 Qwen3 思考模式
        "options": {"temperature": temperature},
    }
    resp = requests.post(OLLAMA_URL, json=payload, timeout=600)
    resp.raise_for_status()
    result = resp.json()
    return result.get("message", {}).get("content", "")


def extract_json_array(text):
    """从模型输出中提取 JSON 数组。"""
    text = text.strip()
    # 去掉可能的 markdown 代码块
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    # 直接尝试解析
    try:
        arr = json.loads(text)
        if isinstance(arr, list):
            return arr
    except Exception:
        pass
    # 尝试提取第一个 [ 到最后一个 ] 之间的内容
    start = text.find("[")
    end = text.rfind("]")
    if start != -1 and end != -1 and end > start:
        try:
            arr = json.loads(text[start : end + 1])
            if isinstance(arr, list):
                return arr
        except Exception:
            pass
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="thui_audio.srt")
    ap.add_argument("--output", default="thui_audio.zh.qwen.srt")
    ap.add_argument("--batch", type=int, default=20)
    ap.add_argument("--limit", type=int, default=0, help="仅翻译前 N 条(测试用)")
    ap.add_argument("--offset", type=int, default=0)
    ap.add_argument("--resume", action="store_true", help="若输出已存在，从已有条数继续")
    args = ap.parse_args()

    entries = parse_srt(args.input)
    print(f"共解析到 {len(entries)} 条字幕", flush=True)

    if args.limit > 0:
        entries = entries[: args.limit]

    start_idx = 0
    if args.resume and args.output:
        try:
            with open(args.output, encoding="utf-8") as f:
                content = f.read().strip()
            existing = len(re.findall(r"\n\s*\d+\s*\n", content))
            start_idx = existing
            print(f"续传: 已有 {existing} 条，从第 {existing} 条继续", flush=True)
        except FileNotFoundError:
            pass

    entries = entries[start_idx + args.offset :]
    if not entries:
        print("无可翻译条目", flush=True)
        return

    out_lines = []
    # 若续传，读取已有内容作为前缀
    if args.resume and args.output:
        try:
            with open(args.output, encoding="utf-8") as f:
                out_lines = f.read().rstrip().splitlines()
        except FileNotFoundError:
            pass

    total = len(entries)
    batch = args.batch
    failed = 0
    for start in range(0, total, batch):
        chunk = entries[start : start + batch]
        subs = {str(idx): text for idx, _, text in chunk}
        prompt = USER_PROMPT_TEMPLATE.format(
            subs_json=json.dumps(subs, ensure_ascii=False)
        )
        ok = False
        for attempt in range(3):
            try:
                content = call_ollama(prompt)
                arr = extract_json_array(content)
                if arr is not None and len(arr) == len(chunk):
                    ok = True
                    failed = 0
                    for (idx, tc, _), trans in zip(chunk, arr):
                        trans = str(trans).strip()
                        out_lines.append(str(idx))
                        out_lines.append(tc)
                        out_lines.append(trans)
                        out_lines.append("")
                    break
                else:
                    print(
                        f"  批次 {start//batch+1} 格式异常(len={None if arr is None else len(arr)}), 重试 {attempt+1}/3",
                        flush=True,
                    )
            except Exception as e:
                print(
                    f"  批次 {start//batch+1} 调用异常: {e}, 重试 {attempt+1}/3",
                    flush=True,
                )
            time.sleep(5)
        if not ok:
            # 本批失败，直接写原始文本作为兜底并继续
            failed += 1
            print(f"  批次 {start//batch+1} 最终失败，写入原文兜底", flush=True)
            for idx, tc, text in chunk:
                out_lines.append(str(idx))
                out_lines.append(tc)
                out_lines.append(text)
                out_lines.append("")
        # 每批后立即写盘，便于断点续传
        with open(args.output, "w", encoding="utf-8") as f:
            f.write("\n".join(out_lines) + "\n")
        pct = (start + len(chunk)) / total * 100
        print(f"进度: {start+len(chunk)}/{total} ({pct:.1f}%)", flush=True)

    print(f"完成! 失败批次: {failed}，输出: {args.output}", flush=True)


if __name__ == "__main__":
    main()
