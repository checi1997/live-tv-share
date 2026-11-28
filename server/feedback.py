#!/usr/bin/env python3
"""IPTV 反馈收集 + 看板。

POST /            收集一条 JSON 反馈
GET  /stats       计数统计（公开）
GET  /data?k=KEY  原始记录（需口令）
GET  /dash        看板页面（页面内输口令）
"""

import collections
import datetime
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer

DATA = "/opt/feedback/data.jsonl"
KEY = os.environ.get("DASH_KEY", "")

OK = b'{"ok":true}'
ERR_SIZE = b'{"ok":false,"err":"bad-size"}'
ERR_JSON = b'{"ok":false,"err":"bad-json"}'
ERR_AUTH = b'{"ok":false,"err":"bad-key"}'


def load_rows():
    rows = []
    try:
        with open(DATA, encoding="utf-8") as fp:
            for line in fp:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except FileNotFoundError:
        pass
    return rows


DASH_HTML = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>反馈看板</title><style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;background:#f5f6f8;color:#12161c;padding:16px;max-width:860px;margin:0 auto;line-height:1.6}
h1{font-size:20px;margin-bottom:4px}
.sub{color:#6b7684;font-size:13px;margin-bottom:18px}
.card{background:#fff;border:1px solid #e5e8ec;border-radius:12px;padding:16px;margin-bottom:14px}
.card h2{font-size:15px;margin-bottom:12px;display:flex;justify-content:space-between;align-items:center}
.card h2 span{font-size:12px;color:#6b7684;font-weight:400}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:10px}
.stat{background:#f7f8fa;border-radius:10px;padding:12px;text-align:center}
.stat b{display:block;font-size:24px;line-height:1.2}
.stat i{font-style:normal;font-size:12px;color:#6b7684}
table{width:100%;border-collapse:collapse;font-size:13.5px}
th,td{text-align:left;padding:8px 6px;border-bottom:1px solid #eef0f3;vertical-align:top}
th{color:#6b7684;font-weight:500;font-size:12px}
td.url{word-break:break-all;font-family:ui-monospace,Menlo,monospace;font-size:11.5px;color:#1f6feb}
.tag{display:inline-block;padding:1px 8px;border-radius:12px;font-size:11.5px;background:#eef2ff;color:#1f6feb}
.tag.g{background:#e8f6ee;color:#0f9d58}
.tag.y{background:#fdf3e3;color:#b9791a}
.empty{color:#9aa4b0;font-size:13px;padding:8px 0}
#login{text-align:center;padding:60px 20px}
#login input{padding:11px 14px;border:1px solid #e5e8ec;border-radius:9px;font-size:15px;width:220px}
#login button{padding:11px 20px;border:0;border-radius:9px;background:#1f6feb;color:#fff;font-size:15px;margin-left:8px;cursor:pointer}
.bar{height:6px;background:#eef2ff;border-radius:4px;overflow:hidden;margin-top:4px}
.bar i{display:block;height:100%;background:#1f6feb}
</style></head><body>
<h1>IPTV 源站 · 反馈看板</h1>
<p class="sub" id="sub">加载中…</p>
<div id="app"></div>
<script>
const KEY_STORE = "ipTV_dash_key";
function esc(s){return String(s==null?"":s).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]))}
function fmt(t){return (t||"").replace("T"," ").slice(0,16)}
async function load(k){
  const r = await fetch("/fb/data?k=" + encodeURIComponent(k), {cache:"no-store"});
  if(r.status === 401) return null;
  return await r.json();
}
function render(rows, period){
  document.getElementById("sub").textContent = "共 " + rows.length + " 条记录 · 当期 " + (period||"-");
  const need = rows.filter(r=>r.result==="我需要这个源");
  const have = rows.filter(r=>r.result==="我有源可提交");
  const test = rows.filter(r=>(r.result||"").indexOf("测试：")===0);
  const play = rows.filter(r=>["能播，正常","能播但卡顿","不能播"].indexOf(r.result)>=0);

  const needAgg = {};
  need.forEach(r=>{const k=(r.province||"?")+" · "+(r.isp||"?");needAgg[k]=(needAgg[k]||0)+1});
  const needList = Object.entries(needAgg).sort((a,b)=>b[1]-a[1]);
  const maxNeed = needList.length ? needList[0][1] : 1;

  let h = "";
  h += '<div class="card"><h2>概览</h2><div class="stats">'
    + '<div class="stat"><b>'+rows.length+'</b><i>全部反馈</i></div>'
    + '<div class="stat"><b>'+need.length+'</b><i>需求登记</i></div>'
    + '<div class="stat"><b>'+have.length+'</b><i>用户投稿源</i></div>'
    + '<div class="stat"><b>'+test.length+'</b><i>候选源测试</i></div>'
    + '<div class="stat"><b>'+play.length+'</b><i>播放反馈</i></div>'
    + "</div></div>";

  h += '<div class="card"><h2>待你处理 · 用户投稿的源<span>共 '+have.length+' 条</span></h2>';
  if(!have.length) h += '<p class="empty">暂无。有人在页面点「我有源，想提交」后会出现在这里。</p>';
  else {
    h += "<table><tr><th>时间</th><th>省份/运营商</th><th>提交的地址</th><th>联系</th></tr>";
    have.slice().reverse().forEach(r=>{
      h += "<tr><td>"+fmt(r.ts)+"</td><td>"+esc(r.province)+" "+esc(r.isp)+"</td>"
         + '<td class="url">'+esc(r.url||"（没填地址）")+"</td><td>"+esc(r.contact||"—")+"</td></tr>";
    });
    h += "</table>";
  }
  h += "</div>";

  h += '<div class="card"><h2>待你处理 · 用户测出能播的候选<span>共 '+test.length+' 条</span></h2>';
  if(!test.length) h += '<p class="empty">暂无。</p>';
  else {
    h += "<table><tr><th>时间</th><th>省份/运营商</th><th>结果</th><th>地址</th></tr>";
    test.slice().reverse().forEach(r=>{
      const good = (r.result||"").indexOf("能播")>0;
      h += "<tr><td>"+fmt(r.ts)+"</td><td>"+esc(r.province)+" "+esc(r.isp)+"</td>"
         + '<td><span class="tag '+(good?"g":"y")+'">'+esc(r.result)+"</span></td>"
         + '<td class="url">'+esc(r.url||"—")+"</td></tr>";
    });
    h += "</table>";
  }
  h += "</div>";

  h += '<div class="card"><h2>需求排行 · 哪个省最缺<span>按「我需要」计数</span></h2>';
  if(!needList.length) h += '<p class="empty">暂无需求登记。</p>';
  else {
    h += "<table><tr><th>省份 / 运营商</th><th>人数</th><th style=\\"width:45%\\"></th></tr>";
    needList.forEach(([k,v])=>{
      const pct = Math.round(v/maxNeed*100);
      h += "<tr><td>"+esc(k)+"</td><td>"+v+"</td><td><div class=\\"bar\\"><i style=\\"width:"+pct+"%\\"></i></div></td></tr>";
    });
    h += "</table>";
    h += '<p class="sub" style="margin-top:10px">攒够 20 人就可以启动找源。</p>';
  }
  h += "</div>";

  h += '<div class="card"><h2>播放反馈<span>共 '+play.length+' 条</span></h2>';
  if(!play.length) h += '<p class="empty">暂无。</p>';
  else {
    const agg={};
    play.forEach(r=>{const k=(r.province||"?")+" · "+(r.isp||"?")+" · "+r.result;agg[k]=(agg[k]||0)+1});
    h += "<table><tr><th>组合</th><th>次数</th></tr>";
    Object.entries(agg).sort((a,b)=>b[1]-a[1]).forEach(([k,v])=>{h+="<tr><td>"+esc(k)+"</td><td>"+v+"</td></tr>"});
    h += "</table>";
  }
  h += "</div>";

  document.getElementById("app").innerHTML = h;
}

async function boot(){
  const saved = localStorage.getItem(KEY_STORE);
  if(saved){
    const d = await load(saved);
    if(d && d.ok){ render(d.rows, d.period); return; }
  }
  document.getElementById("sub").textContent = "请输入口令";
  document.getElementById("app").innerHTML =
    '<div class="card" id="login"><input id="k" type="password" placeholder="访问口令">'
    + '<button onclick="tryLogin()">查看</button></div>';
}

async function tryLogin(){
  const k = document.getElementById("k").value.trim();
  const d = await load(k);
  if(!d || !d.ok){ alert("口令不对"); return; }
  localStorage.setItem(KEY_STORE, k);
  render(d.rows, d.period);
}
boot();
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _end(self, code, body=b"", ctype="application/json; charset=utf-8"):
        self.send_response(code)
        self._cors()
        self.send_header("Content-Type", ctype)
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
        path, _, query = self.path.partition("?")
        params = {}
        for part in query.split("&"):
            if "=" in part:
                k, v = part.split("=", 1)
                params[k] = v

        if path == "/dash":
            return self._end(200, DASH_HTML.encode("utf-8"), "text/html; charset=utf-8")

        if path == "/data":
            if not KEY or params.get("k") != KEY:
                return self._end(401, ERR_AUTH)
            rows = load_rows()
            period = ""
            env = os.path.join("/opt/live-rotate", "state.json")
            try:
                with open(env, encoding="utf-8") as fp:
                    period = json.load(fp).get("period", "")
            except Exception:
                pass
            payload = json.dumps(
                {"ok": True, "rows": rows[-1000:], "period": period},
                ensure_ascii=False,
            ).encode("utf-8")
            return self._end(200, payload)

        if path == "/stats":
            counter = collections.Counter()
            rows = load_rows()
            for row in rows:
                key = "%s / %s / %s" % (
                    row.get("province", "?"), row.get("isp", "?"), row.get("result", "?")
                )
                counter[key] += 1
            payload = json.dumps(
                {"total": len(rows), "detail": counter.most_common(50)}, ensure_ascii=False
            ).encode("utf-8")
            return self._end(200, payload)

        self._end(404, b'{"ok":false}')

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", 8099), Handler).serve_forever()
