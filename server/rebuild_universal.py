#!/usr/bin/env python3
"""只重建通用源（universal-<nonce>.txt），不轮换联通/移动。

用途：港澳台清单（extras/universal_hmt.txt）更新后，立即让线上生效。
"""

import json
import os
import re
import urllib.request

BASE = "/vol1/live-rotate"
BESTFAN_URLS = [
    "https://raw.githubusercontent.com/best-fan/iptv-sources/master/cn_all.m3u8",
    "https://cdn.jsdelivr.net/gh/best-fan/iptv-sources@master/cn_all.m3u8",
]
API = "https://api.github.com/gists"


def load_env():
    env = {}
    with open(os.path.join(BASE, ".env"), encoding="utf-8") as fp:
        for line in fp:
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def fetch(url, timeout=45):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def main():
    state = json.load(open(os.path.join(BASE, "state.json"), encoding="utf-8"))
    nonce = state["nonce"]
    env = load_env()
    token, gist_id = env["GITHUB_TOKEN"], env["GIST_ID"]

    bf = ""
    for u in BESTFAN_URLS:
        try:
            bf = fetch(u)
            if bf:
                break
        except Exception:
            continue
    if not bf:
        raise SystemExit("best-fan 全部拉取失败")

    rows = []
    nm = ""
    for line in bf.splitlines():
        line = line.strip()
        if line.startswith("#EXTINF"):
            m = re.search(r",([^,]*)$", line)
            nm = m.group(1).strip() if m else ""
        elif line.startswith("http"):
            rows.append((nm or "未命名", line))

    buckets = {"央视频道": [], "卫视频道": [], "其他频道": []}
    seen = set()
    for n, u in rows:
        if u in seen:
            continue
        seen.add(u)
        if re.match(r"(CCTV|央视)", n, re.I):
            buckets["央视频道"].append((n, u))
        elif "卫视" in n:
            buckets["卫视频道"].append((n, u))
        else:
            buckets["其他频道"].append((n, u))

    out = ["# 通用源：央视 + 卫视 + 港澳台（央视卫视来自 best-fan，每日验活）"]
    for g in ("央视频道", "卫视频道", "其他频道"):
        if buckets[g]:
            out.append(f"{g},#genre#")
            out += [f"{n},{u}" for n, u in buckets[g]]

    hmt_path = os.path.join(BASE, "extras", "universal_hmt.txt")
    hmt = []
    if os.path.exists(hmt_path):
        with open(hmt_path, encoding="utf-8") as fp:
            hmt = [l.strip() for l in fp if l.strip() and "," in l]
    if hmt:
        out.append("港澳台,#genre#")
        out += hmt

    ov_path = os.path.join(BASE, "extras", "universal_overseas.txt")
    if os.path.exists(ov_path):
        with open(ov_path, encoding="utf-8") as fp:
            ov = [l.strip() for l in fp if l.strip() and "," in l]
        if ov:
            out.append("海外补充,#genre#")
            out += ov

    content = "\n".join(out) + "\n"
    uname = f"universal-{nonce}.txt"

    body = json.dumps({"files": {uname: {"content": content}}}).encode("utf-8")
    req = urllib.request.Request(
        f"{API}/{gist_id}", data=body,
        headers={"Authorization": f"token {token}",
                 "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json",
                 "User-Agent": "tvbox-pool"},
        method="PATCH")
    with urllib.request.urlopen(req, timeout=60) as r:
        json.loads(r.read().decode("utf-8"))
    print(f"已更新 {uname}：共 {len(out)-1} 行，港澳台 {len(hmt)} 条")


if __name__ == "__main__":
    main()
