#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
清洗 ASR 输出：删除英文混入（whisper 幻觉噪音）和乱码，保留泰语文本。
用法: python clean_asr.py [--input thui_audio.v2.srt] [--output thui_audio.v2.clean.srt]
"""
import argparse
import re

# 泰文字符 + 常见标点 + 数字
KEEP = re.compile(r"[\u0e00-\u0e7f\u3000-\u303f\uff00-\uffef0-9。，！？、·…—\s]")
# 泰文字符
THAI = re.compile(r"[\u0e00-\u0e7f]")
# 英文单词
LATIN = re.compile(r"[A-Za-z]+")


def clean_text(text):
    """删除英文单词和乱码，保留泰语及合理标点。"""
    # 删除英文单词
    text = LATIN.sub("", text)
    # 保留泰语字符和常用标点，其余删除
    text = "".join(ch for ch in text if KEEP.match(ch))
    # 压缩空白
    text = re.sub(r"\s+", " ", text).strip()
    return text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="thui_audio.v2.srt")
    ap.add_argument("--output", default="thui_audio.v2.clean.srt")
    ap.add_argument("--min-thai", type=int, default=3, help="清洗后最少保留泰文字符数，不足则删除该条")
    args = ap.parse_args()

    content = open(args.input, encoding="utf-8").read()
    blocks = content.strip().split("\n\n")
    out = []
    removed = 0
    for b in blocks:
        lines = [l.strip() for l in b.splitlines() if l.strip()]
        if len(lines) < 3:
            continue
        idx, tc = lines[0], lines[1]
        text = "\n".join(lines[2:])
        cleaned = clean_text(text)
        n_thai = len(THAI.findall(cleaned))
        if n_thai < args.min_thai:
            removed += 1
            continue
        out.append(f"{idx}\n{tc}\n{cleaned}\n")
    with open(args.output, "w", encoding="utf-8") as f:
        f.write("\n".join(out))
    print(f"清洗完成: 保留 {len(out)} 条, 删除 {removed} 条(纯噪音), 输出 {args.output}", flush=True)


if __name__ == "__main__":
    main()
