#!/usr/bin/env python3
"""每月重抓运营商直播源，以随机文件名发布到 Gist，并输出 sources.json。

部署位置：NAS /opt/live-rotate/rotate.py
定时：每月 1 日 03:00（crontab）

流程：
  1. 拉取 yonsm 的杭州联通/移动/电信列表
  2. 转成群组化的 TXT（分组,#genre# + 频道名,地址）
  3. 以 live-<随机串>.txt 发布，删除上一期
  4. 更新 sources.json（页面动态读取，换期无需重新部署页面）
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import secrets
import sys
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.path.join(BASE, "state.json")
UA = "Mozilla/5.0 (Linux; Android 11) AppleWebKit/537.36 Chrome/124.0 Safari/537.36"
API = "https://api.github.com/gists"

SRC = {
    "live": "https://yonsm.github.io/IPTV/hangzhou/unicom.m3u8",
    "live-mobile": "https://yonsm.github.io/IPTV/hangzhou/mobile.m3u8",
    "live-telecom": "https://yonsm.github.io/IPTV/hangzhou/telecom2.m3u8",
}

LABEL = {
    "live": ("浙江", "联通"),
    "live-mobile": ("浙江", "移动"),
    "live-telecom": ("浙江", "电信"),
}


def load_env() -> dict[str, str]:
    env: dict[str, str] = {}
    with open(os.path.join(BASE, ".env"), encoding="utf-8") as fp:
        for line in fp:
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def fetch(url: str, timeout: int = 30) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def parse_m3u8(text: str) -> list[tuple[str, str, str]]:
    out: list[tuple[str, str, str]] = []
    group = ""
    name = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXTINF"):
            m = re.search(r'group-title="([^"]*)"', line)
            group = m.group(1) if m else ""
            m = re.search(r",([^,]*)$", line)
            name = m.group(1).strip() if m else ""
        elif line.startswith("#"):
            continue
        elif line.startswith(("http://", "https://", "rtp://", "rtsp://")):
            out.append((group, name or "未命名", line))
    return out


def to_txt(items: list[tuple[str, str, str]]) -> str:
    order: list[str] = []
    buckets: dict[str, list[tuple[str, str]]] = {}
    seen: set[str] = set()
    for group, name, url in items:
        g = group or "其他频道"
        if g not in buckets:
            buckets[g] = []
            order.append(g)
        if url in seen:
            continue
        seen.add(url)
        buckets[g].append((name, url))

    lines: list[str] = []
    for g in order:
        lines.append(f"{g},#genre#")
        for name, url in buckets[g]:
            lines.append(f"{name},{url}")
    return "\n".join(lines) + "\n"


def gist_patch(token: str, gist_id: str, files: dict) -> dict:
    body = json.dumps({"files": files}).encode("utf-8")
    req = urllib.request.Request(
        f"{API}/{gist_id}",
        data=body,
        headers={
            "Authorization": f"token {token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "iptv-rotate",
        },
        method="PATCH",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> int:
    env = load_env()
    token = env.get("GITHUB_TOKEN")
    gist_id = env.get("GIST_ID")
    owner = env.get("GIST_OWNER", "checi1997")
    if not token or not gist_id:
        print("缺少 GITHUB_TOKEN 或 GIST_ID")
        return 1

    period = dt.date.today().isoformat()
    nonce = secrets.token_hex(4)

    prev: list[str] = []
    if os.path.exists(STATE_PATH):
        try:
            with open(STATE_PATH, encoding="utf-8") as fp:
                prev = json.load(fp).get("files") or []
        except ValueError:
            prev = []

    files: dict = {}
    sources: dict[str, dict[str, str]] = {}
    published: list[str] = []

    for prefix, url in SRC.items():
        try:
            items = parse_m3u8(fetch(url))
        except Exception as exc:  # noqa: BLE001
            print(f"拉取失败 {prefix}: {exc}")
            continue
        if not items:
            print(f"解析为空，跳过 {prefix}")
            continue
        name = f"{prefix}-{nonce}.txt"
        files[name] = {"content": to_txt(items)}
        published.append(name)
        prov, isp = LABEL[prefix]
        sources.setdefault(prov, {})[isp] = (
            f"https://gist.githubusercontent.com/{owner}/{gist_id}/raw/{name}"
        )
        print(f"准备 {name}（{len(items)} 条）")

    if not published:
        print("本期无任何可用源，保留上一期")
        return 1

    # 删除上一期；首次运行（无 state）时用正则兜底清掉所有旧期文件
    stale = {n for n in prev if n not in published}
    try:
        resp = urllib.request.urlopen(
            urllib.request.Request(
                f"{API}/{gist_id}",
                headers={"Authorization": f"token {token}",
                         "Accept": "application/vnd.github+json",
                         "User-Agent": "iptv-rotate"},
            ),
            timeout=30,
        )
        existing = json.loads(resp.read().decode("utf-8")).get("files", {})
        pattern = re.compile(r"^live(-mobile|-telecom)?-[0-9a-f]{8}\.txt$")
        stale |= {n for n in existing if pattern.match(n) and n not in published}
    except Exception as exc:  # noqa: BLE001
        print(f"读取现有文件失败（跳过兜底清理）: {exc}")

    for name in stale:
        files[name] = None
    if stale:
        print(f"将删除旧期文件: {sorted(stale)}")

    files["sources.json"] = {
        "content": json.dumps(
            {"period": period, "nonce": nonce, "sources": sources},
            ensure_ascii=False,
            indent=1,
        )
    }

    result = gist_patch(token, gist_id, files)
    remaining = list(result.get("files", {}).keys())

    with open(STATE_PATH, "w", encoding="utf-8") as fp:
        json.dump(
            {"period": period, "nonce": nonce, "files": published, "remaining": remaining},
            fp,
            ensure_ascii=False,
            indent=1,
        )

    print(f"完成 期次={period} nonce={nonce} 发布={published} 现存={remaining}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
