// IPTV 扫描后端 · Cloudflare Worker
// 接口：
//   POST /scan/task        {province, isp} → 生成一次性扫描任务
//   GET  /scan/plan?t=     → 候选地址 JSON
//   GET  /scan.sh?t=       → 本机 bash 脚本
//   GET  /scan.ps1?t=      → 本机 PowerShell 脚本
//   POST /scan/report?t=   → 回传命中，自动处理并生成报告
//   GET  /scan?k=KEY       → 后台报告页
//   GET  /api/scan/reports?k=KEY → 报告 JSON

const GIST_OWNER = "checi1997";
const GIST_ID = "e392572891c90ac33e6557e08473f618";
const GIST_BASE = `https://gist.githubusercontent.com/${GIST_OWNER}/${GIST_ID}/raw/`;
const GIST_API = `https://api.github.com/gists/${GIST_ID}`;
const TASK_TTL = 600;             // 任务 10 分钟有效
const BW_4K = 15000000;           // 带宽 >= 15Mbps 视为 4K

const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "POST, GET, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type",
};

function json(obj, status = 200) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", ...CORS },
  });
}

function text(body, ctype = "text/plain; charset=utf-8") {
  return new Response(body, { headers: { "Content-Type": ctype, ...CORS } });
}

function html(body) {
  return new Response(body, {
    headers: { "Content-Type": "text/html; charset=utf-8", ...CORS },
  });
}

function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"]/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;",
  }[c]));
}

function sha1Hex(str) {
  const bytes = new TextEncoder().encode(str);
  const padded = [];
  for (let i = 0; i < bytes.length; i++) padded.push(bytes[i]);
  padded.push(0x80);
  while (padded.length % 64 !== 56) padded.push(0);
  const bitLen = bytes.length * 8;
  const hi = Math.floor(bitLen / 0x100000000);
  const lo = bitLen >>> 0;
  padded.push((hi >>> 24) & 255, (hi >>> 16) & 255, (hi >>> 8) & 255, hi & 255);
  padded.push((lo >>> 24) & 255, (lo >>> 16) & 255, (lo >>> 8) & 255, lo & 255);
  let h0 = 0x67452301, h1 = 0xefcdab89, h2 = 0x98badcfe, h3 = 0x10325476, h4 = 0xc3d2e1f0;
  const rol = (n, k) => ((n << k) | (n >>> (32 - k))) >>> 0;
  for (let off = 0; off < padded.length; off += 64) {
    const w = new Uint32Array(80);
    for (let i = 0; i < 16; i++) {
      w[i] = (padded[off + i * 4] << 24) | (padded[off + i * 4 + 1] << 16) |
             (padded[off + i * 4 + 2] << 8) | padded[off + i * 4 + 3];
    }
    for (let i = 16; i < 80; i++) w[i] = rol(w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16], 1);
    let a = h0, b = h1, c = h2, d = h3, e = h4;
    for (let i = 0; i < 80; i++) {
      let f, k;
      if (i < 20) { f = (b & c) | (~b & d); k = 0x5a827999; }
      else if (i < 40) { f = b ^ c ^ d; k = 0x6ed9eba1; }
      else if (i < 60) { f = (b & c) | (b & d) | (c & d); k = 0x8f1bbcdc; }
      else { f = b ^ c ^ d; k = 0xca62c1d6; }
      const t = (rol(a, 5) + f + e + k + w[i]) >>> 0;
      e = d; d = c; c = rol(b, 30); b = a; a = t;
    }
    h0 = (h0 + a) >>> 0; h1 = (h1 + b) >>> 0; h2 = (h2 + c) >>> 0;
    h3 = (h3 + d) >>> 0; h4 = (h4 + e) >>> 0;
  }
  const hex = n => n.toString(16).padStart(8, "0");
  return (hex(h0) + hex(h1) + hex(h2) + hex(h3) + hex(h4)).slice(0, 40);
}

function contentTag(content) {
  return sha1Hex(content).slice(0, 8);
}

function carrierOf(ip) {
  if (!ip) return "";
  if (/^(39\.|117\.|120\.|111\.1|112\.11|183\.2|183\.16|223\.104|223\.105)/.test(ip)) return "mobile";
  if (/^(124\.90|124\.160|115\.2|115\.23|60\.18|123\.152|221\.12|101\.71|218\.75)/.test(ip)) return "unicom";
  if (/^(115\.19|115\.239|183\.129|122\.225|180\.163|61\.130)/.test(ip)) return "telecom";
  return "";
}

const CARRIER_LABEL = { unicom: "联通", mobile: "移动", telecom: "电信" };

async function getGistRaw(path, env, ttl = 600) {
  const cacheKey = `cache:${path}`;
  const cached = await env.KV.get(cacheKey);
  if (cached) return cached;
  const r = await fetch(GIST_BASE + path);
  if (!r.ok) throw new Error(`gist ${path} HTTP ${r.status}`);
  const body = await r.text();
  await env.KV.put(cacheKey, body, { expirationTtl: Math.min(ttl, 3600) });
  return body;
}

// ---------- 候选计划生成 ----------
function buildPlan(text, cap = 12000) {
  const urls = [];
  for (const line of text.split(/\r?\n/)) {
    const i = line.indexOf(",");
    if (i < 0) continue;
    const u = line.slice(i + 1).trim();
    if (u.startsWith("http://") || u.startsWith("https://")) urls.push(u);
  }
  if (!urls.length) return [];
  const groups = new Map();
  for (const u of urls) {
    const qi = u.indexOf("?");
    const head = qi >= 0 ? u.slice(0, qi) : u;
    const tail = qi >= 0 ? u.slice(qi) : "";
    const runs = head.match(/\d+/g) || [];
    if (!runs.length) continue;
    let best = runs[0];
    for (const r of runs) if (r.length > best.length) best = r;
    if (best.length < 4) continue;
    const idx = head.indexOf(best);
    const tmpl = head.slice(0, idx) + "{ID}" + head.slice(idx + best.length) + tail;
    if (!groups.has(tmpl)) groups.set(tmpl, new Set());
    groups.get(tmpl).add(best);
  }
  const out = new Set(urls);
  for (const [tmpl, ids] of groups) {
    const byLen = new Map();
    for (const i of ids) {
      if (!byLen.has(i.length)) byLen.set(i.length, []);
      byLen.get(i.length).push(i);
    }
    for (const [L, iset] of byLen) {
      if (L < 3) continue;
      const K = L > 4 ? 4 : L - 1;
      const pre = L - K;
      const prefixes = new Map();
      for (const i of iset) {
        const tail = i.slice(pre);
        if (!/^\d+$/.test(tail)) continue;
        const p = i.slice(0, pre);
        if (!prefixes.has(p)) prefixes.set(p, []);
        prefixes.get(p).push(parseInt(tail, 10));
      }
      for (const [p, vals] of prefixes) {
        vals.sort((a, b) => a - b);
        const uniq = [...new Set(vals)];
        const clusters = [];
        let cur = [uniq[0]];
        for (let i = 1; i < uniq.length; i++) {
          if (uniq[i] - cur[cur.length - 1] <= 30) cur.push(uniq[i]);
          else { clusters.push(cur); cur = [uniq[i]]; }
        }
        clusters.push(cur);
        for (const c of clusters) {
          let lo = Math.max(0, c[0] - 60);
          let hi = Math.min(10 ** K - 1, c[c.length - 1] + 60);
          if (hi - lo > 200) hi = lo + 200;
          for (let v = lo; v <= hi; v++) {
            out.add(tmpl.replace("{ID}", p + String(v).padStart(K, "0")));
          }
        }
      }
    }
  }
  const orig = [...new Set(urls)];
  const origSet = new Set(orig);
  const rest = [...out].filter(u => !origSet.has(u)).sort();
  return orig.concat(rest).slice(0, cap);
}

// ---------- 脚本模板 ----------
function scanSh(origin, token) {
  return `#!/bin/bash
# IPTV 4K 扫描（在你自己电脑上运行；只探测，不上传视频）
BASE="${origin}"
TOKEN="${token}"
PLAN=$(curl -s --max-time 20 "$BASE/scan/plan?t=$TOKEN")
URLS=$(echo "$PLAN" | grep -o '"http[^"]*"' | tr -d '"')
TOTAL=$(echo "$URLS" | grep -c '^http')
echo "共 $TOTAL 条候选地址，开始并行探测（约 15~60 秒，带进度条）..."
PROG=$(mktemp); OUT=$(mktemp)
cleanup(){ rm -f "$PROG" "$OUT"; }
trap cleanup EXIT

probe() {
  u="$1"
  body=$(curl -sL --connect-timeout 3 --max-time 8 "$u" 2>/dev/null)
  echo x >> "$PROG"
  case "$body" in
    *'#EXTM3U'*)
      res=$(printf '%s' "$body" | grep -m1 -o 'RESOLUTION=[0-9]*x[0-9]*' | head -1 | cut -d= -f2)
      bw=$(printf '%s' "$body" | grep -m1 -o 'BANDWIDTH=[0-9]*' | head -1 | cut -d= -f2)
      [ -z "$res" ] && res="m3u8"
      echo "$u|$res|bw=\${bw:-0}" >> "$OUT" ;;
  esac
}
export -f probe
export PROG OUT

printf '%s\\n' "$URLS" | xargs -P 8 -I{} bash -c 'probe "$1"' _ {} &
XP=$!

while kill -0 $XP 2>/dev/null; do
  n=$(wc -l < "$PROG" 2>/dev/null | tr -d ' ')
  [ -z "$n" ] && n=0
  [ "$TOTAL" -eq 0 ] && TOTAL=1
  pct=$(( n * 100 / TOTAL ))
  filled=$(( pct / 5 )); empty=$(( 20 - filled ))
  bar=$(printf '%*s' "$filled" '' | tr ' ' '#')
  pad=$(printf '%*s' "$empty" '' | tr ' ' '.')
  printf "\\r  [%s%s] %3d%%  %d/%d" "$bar" "$pad" "$pct" "$n" "$TOTAL"
  sleep 1
done
wait $XP
printf "\\r  [####################] 100%%  %d/%d\\n" "$TOTAL" "$TOTAL"

echo ""
HITS=$(cat "$OUT")
echo "探测完成，发现 $(printf '%s' "$HITS" | grep -c .) 条可用地址，回传中..."
printf '%s' "$HITS" | curl -s --max-time 20 -X POST -H 'Content-Type: text/plain' --data-binary @- "$BASE/scan/report?t=$TOKEN" >/dev/null
echo "已回传。谢谢！可回到网站查看结果。"
`;
}

function scanPs1(origin, token) {
  return `$BASE = "${origin}"
$TOKEN = "${token}"
$plan = (Invoke-WebRequest -UseBasicParsing -Uri "$BASE/scan/plan?t=$TOKEN" -TimeoutSec 20).Content
$urls = @([regex]::Matches($plan, '"http[^"]+"') | ForEach-Object { $_.Value.Trim('"') })
$total = $urls.Count
Write-Host "共 $total 条候选地址，开始并行探测（约 15~60 秒，带进度条）..."
$pool = [runspacefactory]::CreateRunspacePool(1, 8)
$pool.Open()
$jobs = @()
foreach ($u in $urls) {
  $ps = [powershell]::Create()
  $ps.RunspacePool = $pool
  [void]$ps.AddScript({
    param($u)
    try {
      $r = Invoke-WebRequest -UseBasicParsing -Uri $u -TimeoutSec 4
      if ($r.Content -match '#EXTM3U') {
        $bw = "0"
        if ($r.Content -match 'BANDWIDTH=(\\d+)') { $bw = $Matches[1] }
        if ($r.Content -match 'RESOLUTION=(\\d+x\\d+)') { "$u|" + $Matches[1] + "|bw=" + $bw }
        else { "$u|m3u8|bw=" + $bw }
      }
    } catch {}
  }).AddArgument($u)
  $jobs += [pscustomobject]@{ PS = $ps; Handle = $ps.BeginInvoke() }
}
$hits = New-Object System.Collections.Generic.List[string]
$done = 0
foreach ($j in $jobs) {
  $out = $j.PS.EndInvoke($j.Handle)
  $j.PS.Dispose()
  $done++
  if ($out) { foreach ($o in $out) { if ($o) { $hits.Add($o) } } }
  if (($done % 10) -eq 0 -or $done -eq $total) {
    $pct = [int]($done * 100 / [Math]::Max(1,$total))
    $n = [int]($pct / 5)
    $bar = ('#' * $n) + ('.' * (20 - $n))
    Write-Host ("\`r  [{0}] {1,3}%  {2}/{3}" -f $bar, $pct, $done, $total) -NoNewline
  }
}
Write-Host ""
$pool.Close()
Write-Host "探测完成，发现 $($hits.Count) 条可用，回传中..."
Invoke-WebRequest -UseBasicParsing -Method Post -Uri "$BASE/scan/report?t=$TOKEN" -Body ($hits -join "\`n") -ContentType "text/plain" -TimeoutSec 30 | Out-Null
Write-Host "已回传。谢谢！可回到网站查看结果。"
`;
}

// ---------- 命中解析 ----------
function parseHit(line) {
  const parts = line.split("|");
  const url = parts[0];
  const res = parts[1] || "";
  const m = /bw=(\d+)/.exec(parts[2] || "");
  const bw = m ? parseInt(m[1], 10) : 0;
  const is4k = res.includes("3840x2160") || bw >= BW_4K;
  return { url, res, bw, is4k };
}

function idOf(url) {
  const m = /\/224\/(\d+)\//.exec(url) || /\/(\d{6,})\//.exec(url) ||
            /\/(\d+)\/(?:index\.m3u8|1\.m3u8|1000\.m3u8|\d+\.m3u8)/.exec(url);
  if (m) return m[1];
  const runs = (url.match(/\d+/g) || []);
  let best = "";
  for (const r of runs) if (r.length > best.length) best = r;
  return best;
}

function parseList(text) {
  const entries = [];
  for (const line of text.split(/\r?\n/)) {
    const i = line.indexOf(",");
    if (i < 0) continue;
    const name = line.slice(0, i).trim();
    const url = line.slice(i + 1).trim();
    if (!url.startsWith("http://") && !url.startsWith("https://")) continue;
    entries.push({ name, url });
  }
  return entries;
}

function countK4(entries) {
  return entries.filter(e => /4K|8K|超高/i.test(e.name)).length;
}

// ---------- 自动处理 ----------
async function autoProcess(env, task, hitsLines, ip) {
  const report = {
    ts: new Date().toISOString(),
    province: task.province,
    isp: task.isp,
    ip,
    candidates: (task.urls || []).length,
    hits: 0,
    k4Hits: 0,
    newHits: 0,
    failed: 0,
    added: [],
    replaced: [],
    skippedNew: 0,
    updated: false,
    error: "",
  };

  const hits = hitsLines.map(parseHit);
  report.hits = hits.length;
  report.k4Hits = hits.filter(h => h.is4k).length;

  let index, listText, slug;
  try {
    index = JSON.parse(await getGistRaw("lists.json", env, 300));
    slug = (index.lists || {})[`${task.province}-${task.isp}`];
    if (!slug) throw new Error("清单索引里没有这个组合");
    listText = await getGistRaw(slug + ".txt", env, 300);
  } catch (e) {
    report.error = String(e.message || e);
    return report;
  }

  const entries = parseList(listText);
  const byUrl = new Map(entries.map(e => [e.url, e]));
  const hitUrls = new Set(hits.map(h => h.url));

  report.failed = entries.filter(e => !hitUrls.has(e.url)).length;

  const newHits = hits.filter(h => !byUrl.has(h.url));
  report.newHits = newHits.length;

  const isMobile = /chinamobile/i.test(listText);
  const additions = [];
  const replaced = [];
  const newList = entries.slice();

  // 1) 补失效：同 host 同 ID 的另一个 URL 形式命中 → 替换
  const failedEntries = entries.filter(e => !hitUrls.has(e.url));
  for (const fe of failedEntries) {
    const fid = idOf(fe.url);
    if (!fid) continue;
    const host = (() => { try { return new URL(fe.url).host; } catch { return ""; } })();
    const alt = newHits.find(h => idOf(h.url) === fid && (() => { try { return new URL(h.url).host === host; } catch { return false; } })());
    if (alt) {
      const idx = newList.findIndex(e => e.url === fe.url);
      if (idx >= 0) newList[idx] = { name: fe.name, url: alt.url };
      replaced.push({ name: fe.name, from: fe.url, to: alt.url });
    }
  }

  // 2) 新增：4K 命中一定加；非移动平台（无效 ID 会 404）的非 4K 命中也加
  const replacedTo = new Set(replaced.map(r => r.to));
  for (const h of newHits) {
    if (replacedTo.has(h.url)) continue;
    const addIt = h.is4k || !isMobile;
    if (!addIt) { report.skippedNew++; continue; }
    const id = idOf(h.url);
    const name = h.is4k ? `4K新增_${id.slice(-4)}` : `新增_${id.slice(-4)}`;
    newList.push({ name, url: h.url });
    additions.push({ name, url: h.url, res: h.res, bw: h.bw });
  }

  report.added = additions;
  report.replaced = replaced;

  if (additions.length || replaced.length) {
    const newContent = newList.map(e => `${e.name},${e.url}`).join("\n") + "\n";
    const baseSlug = slug.replace(/_[0-9a-f]{8}$/, "");
    const newSlug = `${baseSlug}_${contentTag(newContent)}`;
    const meta = index.meta || {};
    delete meta[slug];
    meta[newSlug] = { ...(meta[newSlug] || {}), k4: countK4(newList) };
    index.lists[`${task.province}-${task.isp}`] = newSlug;

    const patch = { files: {} };
    patch.files[newSlug + ".txt"] = { content: newContent };
    patch.files["lists.json"] = { content: JSON.stringify(index, null, 1) };
    if (slug !== newSlug) patch.files[slug + ".txt"] = null;

    const r = await fetch(GIST_API, {
      method: "PATCH",
      headers: {
        Authorization: `token ${env.GITHUB_TOKEN}`,
        Accept: "application/vnd.github+json",
        "Content-Type": "application/json",
        "User-Agent": "iptv-scan-worker",
      },
      body: JSON.stringify(patch),
    });
    if (!r.ok) {
      report.error = `更新 gist 失败 HTTP ${r.status}: ${(await r.text()).slice(0, 200)}`;
    } else {
      report.updated = true;
      report.newSlug = newSlug;
      report.totalAfter = newList.length;
      await env.KV.delete(`cache:${slug}.txt`);
      await env.KV.delete("cache:lists.json");
    }
  }
  return report;
}

// ---------- 后台报告页 ----------
function renderAdmin(reports, key) {
  const rows = reports.map(r => {
    const changed = r.updated
      ? `<span class="tag g">已自动更新</span> ${r.added.length} 新增 / ${r.replaced.length} 替换`
      : `<span class="tag y">未改动</span>`;
    const addedRows = r.added.map(a =>
      `<div class="mono">+ ${esc(a.name)} ${esc(a.url)} <span class="dim">${esc(a.res)}${a.bw ? " bw=" + a.bw : ""}</span></div>`
    ).join("");
    const replacedRows = r.replaced.map(x =>
      `<div class="mono">~ ${esc(x.name)}\n  - ${esc(x.from)}\n  + ${esc(x.to)}</div>`
    ).join("");
    return `<div class="card">
      <h3>${esc(r.province)} · ${esc(CARRIER_LABEL[r.isp] || r.isp)} <span class="dim">${esc(r.ts)}</span></h3>
      <div class="stats">
        <span>候选 <b>${r.candidates}</b></span>
        <span>命中 <b>${r.hits}</b></span>
        <span>4K <b>${r.k4Hits}</b></span>
        <span>新增 <b>${r.newHits}</b></span>
        <span>失效 <b>${r.failed}</b></span>
        <span>${changed}</span>
      </div>
      ${r.error ? `<div class="err">${esc(r.error)}</div>` : ""}
      ${addedRows || replacedRows ? `<div class="detail">${addedRows}${replacedRows}</div>` : ""}
    </div>`;
  }).join("");
  return `<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>扫描报告 · IPTV Hub</title><style>
body{font-family:-apple-system,"PingFang SC",sans-serif;background:#f5f6f8;color:#12161c;padding:16px;max-width:900px;margin:0 auto}
h1{font-size:20px;margin-bottom:8px}
.card{background:#fff;border:1px solid #e5e8ec;border-radius:12px;padding:14px;margin-bottom:12px}
.card h3{font-size:15px;margin-bottom:8px}
.dim{color:#6b7684;font-size:12.5px;font-weight:400}
.stats{display:flex;flex-wrap:wrap;gap:14px;font-size:13px;color:#6b7684}
.stats b{color:#12161c}
.tag{display:inline-block;padding:1px 8px;border-radius:12px;font-size:11.5px;background:#eef2ff;color:#1f6feb}
.tag.g{background:#e8f6ee;color:#0f9d58}.tag.y{background:#fdf3e3;color:#b9791a}
.err{color:#c0392b;font-size:12.5px;margin-top:6px}
.detail{margin-top:10px;padding-top:8px;border-top:1px solid #eef0f3;font-size:12px}
.mono{font-family:ui-monospace,Menlo,monospace;word-break:break-all;white-space:pre-wrap;padding:2px 0}
</style></head><body>
<h1>扫描报告</h1>
<p class="dim">每收到一次扫描回传就自动生成一份报告；发现 4K 源或可补失效源时已自动更新清单。</p>
${rows || '<div class="card">还没有报告。</div>'}
</body></html>`;
}

// ---------- 路由 ----------
export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const path = url.pathname;

    if (request.method === "OPTIONS") return new Response(null, { status: 204, headers: CORS });

    try {
      if (path === "/scan/task" && request.method === "POST") {
        let body = {};
        try { body = await request.json(); } catch {}
        const province = String(body.province || "").slice(0, 20);
        const isp = String(body.isp || "").slice(0, 20);
        if (!province || !isp) return json({ ok: false, err: "缺少 province/isp" });

        let index, listText, slug;
        try {
          index = JSON.parse(await getGistRaw("lists.json", env, 300));
          slug = (index.lists || {})[`${province}-${isp}`];
          if (!slug) return json({ ok: false, err: "这个省份/运营商还没有清单" });
          listText = await getGistRaw(slug + ".txt", env, 300);
        } catch (e) {
          return json({ ok: false, err: "取清单失败: " + String(e.message || e).slice(0, 80) });
        }
        const urls = buildPlan(listText, 12000);
        if (!urls.length) return json({ ok: false, err: "清单里没有可扫描的 http 地址" });

        const token = [...crypto.getRandomValues(new Uint8Array(8))].map(b => b.toString(16).padStart(2, "0")).join("");
        await env.KV.put(`task:${token}`, JSON.stringify({ province, isp, urls }), { expirationTtl: TASK_TTL });

        const origin = url.origin;
        const clip = request.headers.get("CF-Connecting-IP") || "";
        const ck = carrierOf(clip);
        let ip_warn = "";
        if (ck && ck !== isp) {
          ip_warn = `你当前网络看起来是${CARRIER_LABEL[ck] || ck}，但选的是${CARRIER_LABEL[isp] || isp}——测不通是正常的，建议改选 ${CARRIER_LABEL[ck] || ck} 后重新生成。`;
        }
        return json({
          ok: true, token, count: urls.length,
          ip_carrier: CARRIER_LABEL[ck] || "", ip_warn,
          cmd_mac: `curl -s "${origin}/scan.sh?t=${token}" | bash`,
          cmd_win: `irm "${origin}/scan.ps1?t=${token}" | iex`,
        });
      }

      if (path === "/scan/plan" && request.method === "GET") {
        const t = (url.searchParams.get("t") || "").replace(/[^0-9a-f]/g, "");
        if (!t) return json({ ok: false }, 400);
        const task = await env.KV.get(`task:${t}`, "json");
        if (!task) return json({ ok: false }, 404);
        return json({ ok: true, urls: task.urls });
      }

      if (path === "/scan.sh") {
        const t = (url.searchParams.get("t") || "").replace(/[^0-9a-f]/g, "");
        return text(scanSh(url.origin, t));
      }

      if (path === "/scan.ps1") {
        const t = (url.searchParams.get("t") || "").replace(/[^0-9a-f]/g, "");
        return text(scanPs1(url.origin, t));
      }

      if (path === "/scan/report" && request.method === "POST") {
        const t = (url.searchParams.get("t") || "").replace(/[^0-9a-f]/g, "");
        const body = await request.text();
        const lines = body.split(/\r?\n/).map(s => s.trim()).filter(Boolean).slice(0, 3000);
        const task = await env.KV.get(`task:${t}`, "json");
        if (!task) return json({ ok: false, err: "任务不存在或已过期" }, 404);
        const ip = request.headers.get("CF-Connecting-IP") || "";
        const report = await autoProcess(env, task, lines, ip);

        const rkey = `report:${Date.now()}_${t}`;
        await env.KV.put(rkey, JSON.stringify(report));
        let list = [];
        try { list = await env.KV.get("reports", "json") || []; } catch {}
        list.unshift(rkey);
        if (list.length > 200) list = list.slice(0, 200);
        await env.KV.put("reports", JSON.stringify(list));
        await env.KV.delete(`task:${t}`);

        return json({ ok: true, report });
      }

      if (path === "/scan" || path === "/api/scan/reports") {
        const k = url.searchParams.get("k") || "";
        if (!env.ADMIN_KEY || k !== env.ADMIN_KEY) return json({ ok: false, err: "bad-key" }, 401);
        let list = [];
        try { list = await env.KV.get("reports", "json") || []; } catch {}
        const reports = [];
        for (const key of list.slice(0, 50)) {
          const r = await env.KV.get(key, "json");
          if (r) reports.push(r);
        }
        if (path === "/api/scan/reports") return json({ ok: true, reports });
        return html(renderAdmin(reports, k));
      }

      if (path === "/") {
        return json({ ok: true, service: "iptv-scan", endpoints: ["/scan/task", "/scan/plan", "/scan.sh", "/scan.ps1", "/scan/report", "/scan?k=KEY"] });
      }
      return json({ ok: false, err: "not found" }, 404);
    } catch (e) {
      return json({ ok: false, err: String(e && e.message || e) }, 500);
    }
  },
};
