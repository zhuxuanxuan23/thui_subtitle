#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ThaiPBS 一键下载脚本。

用法（只需粘贴剧集页面链接）:
  python download_thaipbs.py "https://www.thaipbs.or.th/program/Thui/episodes/108338"

可选:
  --quality 720p|480p|240p   指定清晰度(默认1080p)
  --out 文件名.mp4           指定输出文件名(默认自动用标题)
  --list                     只列出可用清晰度，不下载

原理:
  先让 yt-dlp 直接探测页面 URL；若失败，回退到 curl+grep 找 m3u8 源，再用 yt-dlp 下载。
"""
import argparse
import re
import subprocess
import sys
import urllib.request

YT = ".venv/bin/yt-dlp"


def run(cmd, quiet=False):
    """执行命令，返回 (退出码, 输出文本)。"""
    p = subprocess.run(cmd, capture_output=True, text=True)
    out = (p.stdout or "") + (p.stderr or "")
    return p.returncode, out


def find_m3u8(page_url):
    """从页面源码里找 m3u8 链接。"""
    try:
        req = urllib.request.Request(page_url, headers={"User-Agent": "Mozilla/5.0"})
        html = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")
    except Exception as e:
        print(f"  抓取页面失败: {e}", file=sys.stderr)
        return None
    links = re.findall(r"https?://[^\"' ]+\.(?:m3u8|mp4)[^\"' ]*", html)
    links = sorted(set(links))
    return links[0] if links else None


def get_title(page_url):
    """从页面 title 提取标题。"""
    try:
        req = urllib.request.Request(page_url, headers={"User-Agent": "Mozilla/5.0"})
        html = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")
        m = re.search(r"<title>(.*?)</title>", html, re.S)
        if m:
            t = re.sub(r"\s+", " ", m.group(1)).strip()
            # 去掉 "| Thai PBS ..." 后缀
            t = re.split(r"\s*\|\s*", t)[0].strip()
            return re.sub(r'[\\/:*?"<>|]', "_", t)[:60]
    except Exception:
        pass
    return "thaipbs_video"


def main():
    ap = argparse.ArgumentParser(description="ThaiPBS 一键下载")
    ap.add_argument("url", help="剧集页面或 m3u8 链接")
    ap.add_argument("--quality", default="1080p", help="清晰度: 1080p/720p/480p/240p")
    ap.add_argument("--out", default="", help="输出文件名(默认自动)")
    ap.add_argument("--list", action="store_true", help="只列出格式")
    args = ap.parse_args()

    url = args.url
    is_m3u8 = ".m3u8" in url
    if not is_m3u8:
        print(f"[1/3] 探测页面: {url}")
        # 尝试让 yt-dlp 直接处理页面
        code, out = run([YT, "-F", url])
        if code != 0:
            print("  yt-dlp 无法直接处理页面，回退到 curl 找 m3u8...")
            src = find_m3u8(url)
            if not src:
                print("  未找到视频源!", file=sys.stderr)
                sys.exit(1)
            print(f"  找到源: {src}")
            url = src
            code, out = run([YT, "-F", url])
    else:
        code, out = run([YT, "-F", url])

    if args.list:
        print(out)
        return

    # 选择清晰度
    quality = args.quality
    if quality not in out:
        # 回退到最高可用
        for q in ["1080p", "720p", "480p", "240p"]:
            if q in out:
                quality = q
                break

    # 输出文件名
    out_name = args.out or get_title(args.url if not is_m3u8 else url) + f".mp4"

    print(f"[2/3] 下载 {quality} -> {out_name}")
    code, out = run([YT, "-f", quality, "-o", out_name, url])
    print(f"[3/3] 完成" if code == 0 else f"[3/3] 失败:\n{out[-500:]}")
    sys.exit(code if code != 0 else 0)


if __name__ == "__main__":
    main()
