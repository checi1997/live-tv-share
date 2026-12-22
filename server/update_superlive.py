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
import hashlib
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

# 已实测失效、暂时下架的组合（等本省用户重新扫描后再放回）
EXCLUDE = {
    ("hunan", "mobile"),    # 2026-12-21 湖南移动用户实测 0 命中
    ("sichuan", "unicom"),  # 2026-12-21 四川联通用户实测 0 命中
}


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


def content_tag(text):
    """内容哈希前 8 位：内容变了文件名就变，避开 gist CDN 同名的缓存混用。"""
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]


def build(out_dir):
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)

    zdata = fetch(IPTV_PACK)
    zf = zipfile.ZipFile(io.BytesIO(zdata))

    lists = {}   # "省中文-运营商" -> slug
    meta = {}    # slug -> {k4, note}
    written = []
    contents = {}  # slug -> 文件内容

    for name in zf.namelist():
        m = re.match(r"Unicast/([a-z]+)/(mobile|telecom|unicom)\.txt$", name)
        if not m:
            continue
        prov_dir, isp = m.group(1), m.group(2)
        if prov_dir not in PROV:
            continue
        if (prov_dir, isp) in EXCLUDE:
            print(f"  跳过 {prov_dir}_{isp}（已实测失效）")
            continue
        prov_cn = PROV[prov_dir]

        rows = clean(zf.read(name).decode("utf-8", "replace"))
        if not rows:
            continue

        slug = f"{prov_dir}_{isp}"
        contents[slug] = "\n".join(rows) + "\n"
        k4 = sum(1 for l in rows if re.search(r"4K|8K|超高", l, re.I))
        lists[f"{prov_cn}-{isp}"] = slug
        meta[slug] = {"k4": k4} if k4 else {}

    # 公网兜底：本省源单条失效时，用户可切到这些（不分运营商）
    PUBLIC_FALLBACK = {
        "CCTV5": [
            "http://113.90.154.189:9901/tsfile/live/0005_1.m3u8?key=txiptv&playlive=1&authid=0",
            "http://221.7.175.154:8445/tsfile/live/1018_1.m3u8?key=txiptv&playlive=1&authid=0",
        ],
    }
    if "zhejiang_mobile" in contents:
        body = contents["zhejiang_mobile"]
        have = {l.split(",", 1)[1].strip() for l in body.splitlines() if "," in l}
        extra = [f"{n},{u}" for n, us in PUBLIC_FALLBACK.items() for u in us if u not in have]
        if extra:
            contents["zhejiang_mobile"] = body + "\n".join(extra) + "\n"

    # 保留旧的组播兜底（超级直播只有 rtsp 的组合）
    OLD = {
        "广东-telecom": ("guangdong_telecom", 20, "组播中转源，依赖第三方服务器，可能失效"),
        "河南-unicom": ("henan_unicom", 21, "经 udpxy 中转，依赖中转服务器，可能失效"),
        "山西-unicom": ("shanxi_unicom", 9, "组播中转源，依赖第三方服务器，可能失效"),
        "重庆-unicom": ("chongqing_unicom", 10, "组播中转源，依赖第三方服务器，可能失效"),
        "天津-unicom": ("tianjin_unicom", 3, "组播中转源，依赖第三方服务器，可能失效"),
        "青海-telecom": ("qinghai_telecom", 10, "组播中转源，依赖第三方服务器，可能失效"),
        "湖北-telecom": ("hubei_telecom", 17, "裸 rtp 组播，需要家里有 IPTV 专网并搭 udpxy 才能播"),
        "甘肃-telecom": ("gansu_telecom", 10, "裸 rtp 组播，需要家里有 IPTV 专网并搭 udpxy 才能播"),
    }
    for k, (slug, k4, note) in OLD.items():
        if k not in lists and slug not in contents:
            p = os.path.join(out_dir, f"{slug}.txt")
            if os.path.exists(p):
                with open(p, encoding="utf-8") as fp:
                    contents[slug] = fp.read()
        if k not in lists and slug in contents:
            lists[k] = slug
            meta[slug] = {"k4": k4, "note": note}

    # 带哈希的文件名；清理本地旧版本
    keep = set()
    for slug, body in contents.items():
        tag = content_tag(body)
        fname = f"{slug}_{tag}"
        keep.add(fname + ".txt")
        with open(os.path.join(out_dir, fname + ".txt"), "w", encoding="utf-8") as fp:
            fp.write(body)
        written.append(fname)

    old_versions = [f for f in os.listdir(out_dir)
                    if re.match(r"^[a-z]+_(mobile|telecom|unicom)_[0-9a-f]{8}\.txt$", f)
                    and f not in keep]
    for f in old_versions:
        os.remove(os.path.join(out_dir, f))

    # lists.json 与 meta 都用带哈希的 slug
    versioned_lists = {k: f"{v}_{content_tag(contents[v])}" for k, v in lists.items()}
    versioned_meta = {f"{s}_{content_tag(contents[s])}": m for s, m in meta.items() if s in contents}

    payload = {"lists": versioned_lists, "meta": versioned_meta}
    with open(os.path.join(out_dir, "lists.json"), "w", encoding="utf-8") as fp:
        json.dump(payload, fp, ensure_ascii=False, indent=1)

    return written, versioned_lists, versioned_meta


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
    """把 lists.json + 各 lists txt 上传到 gist；删除上一版的旧哈希清单文件。"""
    headers = {"Authorization": f"token {token}",
               "Accept": "application/vnd.github+json",
               "Content-Type": "application/json",
               "User-Agent": "tvbox-pool"}

    # 现有 gist 文件（用于求交集，删除不存在的会 422）
    req = urllib.request.Request(f"{API}/{gist_id}", headers=headers)
    with urllib.request.urlopen(req, timeout=60) as resp:
        existing = set(json.loads(resp.read().decode("utf-8")).get("files", {}))

    payload = {}
    new_names = set()
    for name in [os.path.join(files_dir, "lists.json")] + sorted(glob.glob(os.path.join(files_dir, "*.txt"))):
        base = os.path.basename(name)
        new_names.add(base)
        with open(name, encoding="utf-8") as fp:
            payload[base] = {"content": fp.read()}

    # 旧版带哈希的清单文件 → 设为 null 删除
    for old in existing:
        if re.match(r"^[a-z]+_(mobile|telecom|unicom)_[0-9a-f]{8}\.txt$", old) and old not in new_names:
            payload[old] = None

    body = json.dumps({"files": payload}).encode("utf-8")
    req = urllib.request.Request(f"{API}/{gist_id}", data=body, headers=headers, method="PATCH")
    with urllib.request.urlopen(req, timeout=60) as resp:
        json.loads(resp.read().decode("utf-8"))
    return len(new_names)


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
