#!/usr/bin/env python3
"""IPTV 反馈收集服务。

POST /        收集一条 JSON 反馈，追加到 data.jsonl
GET  /stats   返回按 省份-运营商-结果 的统计
"""

import collections
import datetime
import json
from http.server import BaseHTTPRequestHandler, HTTPServer

DATA = "/opt/feedback/data.jsonl"
OK = b'{"ok":true}'
ERR_SIZE = b'{"ok":false,"err":"bad-size"}'
ERR_JSON = b'{"ok":false,"err":"bad-json"}'


class Handler(BaseHTTPRequestHandler):
    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _end(self, code, body=b""):
        self.send_response(code)
        self._cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_OPTIONS(self):
        self._end(204)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > 8192:
            return self._end(400, ERR_SIZE)
        try:
            obj = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(obj, dict):
                raise ValueError
        except Exception:
            return self._end(400, ERR_JSON)

        obj["_ip"] = self.headers.get("X-Real-IP") or self.client_address[0]
        obj["_server_ts"] = datetime.datetime.utcnow().isoformat() + "Z"
        with open(DATA, "a", encoding="utf-8") as fp:
            fp.write(json.dumps(obj, ensure_ascii=False) + "\n")
        self._end(200, OK)

    def do_GET(self):
        if self.path.split("?")[0] != "/stats":
            return self._end(404, b'{"ok":false}')
        counter = collections.Counter()
        total = 0
        try:
            with open(DATA, encoding="utf-8") as fp:
                for line in fp:
                    try:
                        row = json.loads(line)
                    except Exception:
                        continue
                    total += 1
                    key = "%s / %s / %s" % (
                        row.get("province", "?"),
                        row.get("isp", "?"),
                        row.get("result", "?"),
                    )
                    counter[key] += 1
        except FileNotFoundError:
            pass
        payload = json.dumps(
            {"total": total, "detail": counter.most_common(50)}, ensure_ascii=False
        ).encode("utf-8")
        self._end(200, payload)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", 8099), Handler).serve_forever()
