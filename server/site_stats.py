#!/usr/bin/env python3
"""从 nginx 访问日志统计每日 PV/UV（站级），仅供后台查看。"""

import datetime
import json
import os
import re

LOG = "/var/log/nginx/access.log"
OUT = "/opt/feedback/site_daily.json"

SKIP_EXT = re.compile(r"\.(css|js|png|jpg|jpeg|gif|ico|svg|woff2?|ttf|map|webp)(\?|$)", re.I)
BOT = re.compile(r"bot|crawler|spider|python-requests|curl/|Go-http-client|zgrab|masscan", re.I)
LINE = re.compile(r'^(\S+) .*?\[([^\]]+)\] "(\w+) (\S+)[^"]*" (\d{3})')


def parse(path):
    days = {}
    files = [path]
    for extra in (path + ".1", path + ".gz"):
        if os.path.exists(extra):
            files.append(extra)

    for f in files:
        try:
            if f.endswith(".gz"):
                import gzip
                fh = gzip.open(f, "rt", errors="replace")
            else:
                fh = open(f, "rt", errors="replace")
        except Exception:
            continue

        with fh:
            for line in fh:
                m = LINE.match(line)
                if not m:
                    continue
                ip, ts, method, url, status = m.groups()
                if BOT.search(line):
                    continue
                if SKIP_EXT.search(url):
                    continue
                try:
                    d = datetime.datetime.strptime(ts.split()[0], "%d/%b/%Y:%H:%M:%S")
                except ValueError:
                    continue
                key = d.strftime("%Y-%m-%d")
                rec = days.setdefault(key, {"pv": 0, "ips": set(), "go": 0})
                rec["pv"] += 1
                rec["ips"].add(ip)
                if url.startswith("/go/"):
                    rec["go"] += 1

    return {k: {"pv": v["pv"], "uv": len(v["ips"]), "go": v["go"]} for k, v in days.items()}


DB = "/opt/quark-pan/data/quark-pan.db"


def write_db(data):
    """把 PV/UV 写进应用自己的 stats_daily（resource_id 为空的全站行），
    后台「数据看板」直接就能看到。点击数列由应用自己维护，不动它。"""
    import sqlite3
    if not os.path.exists(DB):
        return
    try:
        conn = sqlite3.connect(DB, timeout=10)
        cur = conn.cursor()
        for day, v in data.items():
            row = cur.execute(
                "SELECT 1 FROM stats_daily WHERE date=? AND resource_id IS NULL", (day,)
            ).fetchone()
            if row:
                cur.execute(
                    "UPDATE stats_daily SET pv=?, uv=? WHERE date=? AND resource_id IS NULL",
                    (v["pv"], v["uv"], day),
                )
            else:
                cur.execute(
                    "INSERT INTO stats_daily (date,resource_id,pv,uv,click_cnt,uniq_click) "
                    "VALUES (?,NULL,?,?,0,0)",
                    (day, v["pv"], v["uv"]),
                )
        conn.commit()
        conn.close()
    except Exception as e:
        print("写库失败（不影响 json）:", e)


def main():
    data = parse(LOG)
    with open(OUT, "w", encoding="utf-8") as fp:
        json.dump(data, fp, ensure_ascii=False, indent=1)
    os.chmod(OUT, 0o644)
    write_db(data)
    tail = {k: data[k] for k in sorted(data)[-3:]}
    print("统计完成:", json.dumps(tail, ensure_ascii=False))


if __name__ == "__main__":
    main()
