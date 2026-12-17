#!/usr/bin/env python3
"""把 live / live-mobile 里的「港澳台」分组替换成 extras/universal_hmt.txt 的新清单。

只动港澳台分组，其他分组原样保留。用于修复组播/失效源后立即上线。
"""

import json
import os
import urllib.request

BASE = "/vol1/live-rotate"
API = "https://api.github.com/gists"
RAW = "https://gist.githubusercontent.com/checi1997/e392572891c90ac33e6557e08473f618/raw/"


def load_env():
    env = {}
    with open(os.path.join(BASE, ".env"), encoding="utf-8") as fp:
        for line in fp:
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def get_raw(name):
    req = urllib.request.Request(RAW + name, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=45) as r:
        return r.read().decode("utf-8", "replace")


def replace_group(text, group_name, new_lines):
    """把 group_name 分组整体替换为 new_lines（保持该分组原位置）。"""
    lines = text.splitlines()
    out = []
    i = 0
    replaced = False
    while i < len(lines):
        line = lines[i]
        if line.strip() == f"{group_name},#genre#":
            out.append(line)
            out.extend(new_lines)
            i += 1
            while i < len(lines) and "#genre#" not in lines[i]:
                i += 1
            replaced = True
            continue
        out.append(line)
        i += 1
    if not replaced:
        out.append(f"{group_name},#genre#")
        out.extend(new_lines)
    return "\n".join(out) + "\n"


def main():
    env = load_env()
    token, gist_id = env["GITHUB_TOKEN"], env["GIST_ID"]
    state = json.load(open(os.path.join(BASE, "state.json"), encoding="utf-8"))
    nonce = state["nonce"]

    with open(os.path.join(BASE, "extras", "universal_hmt.txt"), encoding="utf-8") as fp:
        hmt = [l.strip() for l in fp if l.strip() and "," in l]

    ov = []
    ov_path = os.path.join(BASE, "extras", "universal_overseas.txt")
    if os.path.exists(ov_path):
        with open(ov_path, encoding="utf-8") as fp:
            ov = [l.strip() for l in fp if l.strip() and "," in l]

    files = {}
    for name in (f"live-{nonce}.txt", f"live-mobile-{nonce}.txt"):
        try:
            text = get_raw(name)
        except Exception as exc:
            print(f"  {name}: 拉取失败 {exc}")
            continue
        new = replace_group(text, "港澳台", hmt)
        if ov:
            new = replace_group(new, "海外补充", ov)
        files[name] = {"content": new}
        print(f"  {name}: 港澳台 {len(hmt)} 条, 海外补充 {len(ov)} 条")

    if not files:
        raise SystemExit("没有可更新的文件")

    body = json.dumps({"files": files}).encode("utf-8")
    req = urllib.request.Request(
        f"{API}/{gist_id}", data=body,
        headers={"Authorization": f"token {token}",
                 "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json",
                 "User-Agent": "tvbox-pool"},
        method="PATCH")
    with urllib.request.urlopen(req, timeout=60) as r:
        json.loads(r.read().decode("utf-8"))
    print(f"已更新 {len(files)} 个文件")


if __name__ == "__main__":
    main()
