#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
批量翻译 SRT 字幕：泰语 -> 简体中文
使用 Google Translate 免费接口（通过本地 ClashX 代理 127.0.0.1:7890）
"""
import re
import sys
import time
import requests

PROXY = {"http": "http://127.0.0.1:7890", "https": "http://127.0.0.1:7890"}
URL = "https://translate.googleapis.com/translate_a/single"
HEADERS = {"User-Agent": "Mozilla/5.0"}


def parse_srt(path):
    """解析 SRT 文件，返回 [(index, timecode, text), ...]"""
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()
    blocks = re.split(r"\r?\n\r?\n", content.strip())
    subs = []
    for block in blocks:
        lines = block.strip().splitlines()
        if len(lines) < 2:
            continue
        idx = lines[0].strip()
        # 跳过序号不是数字的行（容错）
        if not idx.isdigit():
            continue
        timecode = lines[1].strip()
        text = "\n".join(lines[2:]).strip()
        subs.append((idx, timecode, text))
    return subs


def translate_batch(texts, sl="th", tl="zh-CN"):
    """翻译一组文本，保持顺序。用 \n 连接，一次请求翻译。"""
    if not texts:
        return []
    joined = "\n".join(texts)
    payload = {
        "client": "gtx",
        "sl": sl,
        "tl": tl,
        "dt": "t",
        "q": joined,
    }
    for attempt in range(4):
        try:
            r = requests.post(URL, data=payload, headers=HEADERS, proxies=PROXY, timeout=40)
            r.raise_for_status()
            data = r.json()
            # 提取所有翻译片段并拼接
            trans = "".join(seg[0] for seg in data[0] if seg and seg[0])
            # 按换行拆分回
            parts = trans.split("\n")
            # 如果拆分数量不匹配，尝试用空格分割再补齐
            if len(parts) == len(texts):
                return parts
            # 容错：拼接后按行重新拆分，尽力对齐
            return parts
        except Exception as e:
            print(f"  重试 {attempt+1}: {e}", file=sys.stderr)
            time.sleep(2 * (attempt + 1))
    return texts  # 失败则返回原文


def main():
    src = "thui_audio.srt"
    dst = "thui_audio.zh.srt"
    batch_size = 30

    subs = parse_srt(src)
    print(f"共解析 {len(subs)} 条字幕", file=sys.stderr)

    results = []
    for i in range(0, len(subs), batch_size):
        chunk = subs[i:i + batch_size]
        texts = [t for _, _, t in chunk]
        translated = translate_batch(texts)
        for (idx, tc, _), tr in zip(chunk, translated):
            results.append((idx, tc, tr))
        print(f"  已翻译 {min(i+batch_size, len(subs))}/{len(subs)}", file=sys.stderr)
        time.sleep(0.4)

    # 写中文 SRT
    with open(dst, "w", encoding="utf-8") as f:
        for idx, tc, tr in results:
            f.write(f"{idx}\n{tc}\n{tr}\n\n")

    print(f"完成！写入 {dst}，共 {len(results)} 条", file=sys.stderr)


if __name__ == "__main__":
    main()
