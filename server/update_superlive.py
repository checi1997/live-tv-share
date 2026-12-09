#!/usr/bin/env python3
"""更新超级直播的 29 省单播清单。

从 iptv-pack.zip 拉最新频道包 → 解压 Unicast → 只留 http 单播 →
按「省拼音_运营商」生成 lists/*.txt，并输出 lists.json（省中文-运营商 → slug + 4K 数）。

部署：NAS /vol1/live-rotate/update_superlive.py，每月由 rotate.py 调用。
"""

import io
import json
import os
import re
import glob
import urllib.request
import zipfile

IPTV_PACK = "https://res.aliiptv.com/static/iptv/iptv-pack.zip"
UA = "Mozilla/5.0 (Linux; Android 11) AppleWebKit/537.36 Chrome/124.0 Safari/537.36"

PROV = {
    "anhui": "安徽", "beijing": "北京", "chongqing": "重庆", "fujian": "福建",
    "gansu": "甘肃", "guangdong": "广东", "guangxi": "广西", "guizhou": "贵州",
    "hainan": "海南", "hebei": "河北", "heilongjiang": "黑龙江", "henan": "河南",
    "hubei": "湖北", "hunan": "湖南", "jiangsu": "江苏", "jiangxi": "江西",
    "liaoning": "辽宁", "neimenggu": "内蒙古", "ningxia": "宁夏", "qinghai": "青海",
    "shaanxi": "陕西", "shandong": "山东", "shanghai": "上海", "shanxi": "山西",
    "sichuan": "四川", "xizang": "西藏", "yunnan": "云南", "zhejiang": "浙江",
}

TEST_RE = re.compile(r"测试|检修|无信号|待确认", re.I)


def fetch(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def clean(txt):
    """只留 http/https 单播，去测试频道，按地址去重。"""
    out = []
    seen = set()
    for line in txt.splitlines():
        line = line.strip()
        if "," not in line:
            continue
        name, url = line.split(",", 1)
        url = url.strip()
        if not url.startswith(("http://", "https://")):
            continue
        if TEST_RE.search(name):
            continue
        if url in seen:
            continue
        seen.add(url)
        name = name.strip()
        # 地址含 4K 特征（G_xxx-4K 等）但频道名没标的，补上 4K
        if re.search(r"-4K|/4K|_4K", url, re.I) and not re.search(r"4K|8K|超高", name, re.I):
            name = name + "4K"
        out.append(f"{name},{url}")
    return out


def build(out_dir):
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)

    zdata = fetch(IPTV_PACK)
    zf = zipfile.ZipFile(io.BytesIO(zdata))

    lists = {}   # "省中文-运营商" -> slug
    meta = {}    # slug -> {k4, note}
    written = []

    for name in zf.namelist():
        m = re.match(r"Unicast/([a-z]+)/(mobile|telecom|unicom)\.txt$", name)
        if not m:
            continue
        prov_dir, isp = m.group(1), m.group(2)
        if prov_dir not in PROV:
            continue
        prov_cn = PROV[prov_dir]

        rows = clean(zf.read(name).decode("utf-8", "replace"))
        if not rows:
            continue

        slug = f"{prov_dir}_{isp}"
        with open(os.path.join(out_dir, f"{slug}.txt"), "w", encoding="utf-8") as fp:
            fp.write("\n".join(rows) + "\n")
        written.append(slug)

        k4 = sum(1 for l in rows if re.search(r"4K|8K|超高", l, re.I))
        lists[f"{prov_cn}-{isp}"] = slug
        meta[slug] = {"k4": k4} if k4 else {}

    # 保留旧的组播兜底（超级直播只有 rtsp 的组合）
    OLD = {
        "广东-telecom": ("guangdong_telecom", 20, "组播中转源，依赖第三方服务器，可能失效"),
        "河南-unicom": ("henan_unicom", 11, "组播中转源，依赖第三方服务器，可能失效"),
        "山西-unicom": ("shanxi_unicom", 9, "组播中转源，依赖第三方服务器，可能失效"),
        "重庆-unicom": ("chongqing_unicom", 10, "组播中转源，依赖第三方服务器，可能失效"),
        "天津-unicom": ("tianjin_unicom", 3, "组播中转源，依赖第三方服务器，可能失效"),
        "青海-telecom": ("qinghai_telecom", 10, "组播中转源，依赖第三方服务器，可能失效"),
        "湖北-telecom": ("hubei_telecom", 5, "裸 rtp 组播，需要自己搭 udpxy 才能播"),
    }
    for k, (slug, k4, note) in OLD.items():
        if k not in lists and os.path.exists(os.path.join(out_dir, f"{slug}.txt")):
            lists[k] = slug
            meta[slug] = {"k4": k4, "note": note}

    payload = {"lists": lists, "meta": meta}
    with open(os.path.join(out_dir, "lists.json"), "w", encoding="utf-8") as fp:
        json.dump(payload, fp, ensure_ascii=False, indent=1)

    return written, lists, meta


API = "https://api.github.com/gists"


def load_env():
    env = {}
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.exists(p):
        # 回退到 live-rotate 目录
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    for line in open(p, encoding="utf-8"):
        line = line.strip()
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def upload_gist(files_dir, token, gist_id):
    """把 lists.json + 各 lists txt 上传到 gist（固定文件名，覆盖更新）。"""
    payload = {}
    for name in [os.path.join(files_dir, "lists.json")] + sorted(glob.glob(os.path.join(files_dir, "*.txt"))):
        base = os.path.basename(name)
        with open(name, encoding="utf-8") as fp:
            payload[base] = {"content": fp.read()}
    body = json.dumps({"files": payload}).encode("utf-8")
    req = urllib.request.Request(
        f"{API}/{gist_id}", data=body,
        headers={"Authorization": f"token {token}",
                 "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json",
                 "User-Agent": "tvbox-pool"},
        method="PATCH")
    with urllib.request.urlopen(req, timeout=60) as resp:
        json.loads(resp.read().decode("utf-8"))
    return len(payload)


if __name__ == "__main__":
    written, lists, meta = build("lists")
    print(f"更新 {len(written)} 个 http 单播文件，{len(lists)} 个组合")
    print(f"含 4K 的文件 {sum(1 for v in meta.values() if v.get('k4'))} 个")

    env = load_env()
    if env.get("GITHUB_TOKEN") and env.get("GIST_ID"):
        n = upload_gist("lists", env["GITHUB_TOKEN"], env["GIST_ID"])
        print(f"已上传 gist {n} 个文件")
    else:
        print("缺少 GITHUB_TOKEN/GIST_ID，跳过上传")
