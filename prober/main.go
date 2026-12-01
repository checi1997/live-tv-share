// tvsim-prober —— 本地直播源探测工具
//
// 用法：双击运行，或命令行带参数
//   tvsim-prober.exe -p 辽宁 -i 联通
//
// 它会从官方网站拉取该「省份 + 运营商」的候选地址，
// 在你自己的网络上逐条测试，告诉你哪些能连通、哪些有视频数据。
package main

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"time"
)

const (
	UA           = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) tvsim-prober/1.0"
	configURL    = "https://tvsim.oss-cn-beijing.aliyuncs.com/tests.json"
	reportURL    = "https://www.apangmao.top/fb/"
	listBase     = "https://tvsim.oss-cn-beijing.aliyuncs.com/lists/"
	readLimit    = 512 * 1024
	requestLimit = 12 * time.Second
)

var client = &http.Client{
	Timeout: requestLimit,
	CheckRedirect: func(req *http.Request, via []*http.Request) error {
		if len(via) >= 5 {
			return http.ErrUseLastResponse
		}
		return nil
	},
}

var provSlug = map[string]string{
	"湖南": "hunan", "天津": "tianjin", "山西": "shanxi",
	"青海": "qinghai", "广东": "guangdong", "河南": "henan", "重庆": "chongqing",
	"浙江": "zhejiang",
}

type Config struct {
	Pool map[string]map[string][]string `json:"pool"`
}

// Result 一条地址的探测结论
type Result struct {
	URL     string
	Verdict string // 可播放 / 有数据无视频 / 连接失败 / 返回网页 / 未知
	Detail  string
	MS      int
}

func main() {
	prov := flag.String("p", "", "省份，如：辽宁")
	isp := flag.String("i", "", "运营商：联通/移动/电信/广电")
	flag.Parse()

	banner()

	reader := bufio.NewReader(os.Stdin)
	if *prov == "" {
		*prov = ask(reader, "你所在的省份（如 辽宁）：")
	}
	if *isp == "" {
		*isp = ask(reader, "你的宽带运营商（联通/移动/电信/广电）：")
	}

	key := ispKey(*isp)
	if key == "" {
		fmt.Println("运营商只支持：联通 / 移动 / 电信 / 广电")
		pause(reader)
		return
	}

	fmt.Printf("\n正在获取 %s%s 的地址清单…\n", *prov, *isp)

	mode := "候选"
	urls, err := fullList(*prov, key)
	if err != nil || len(urls) == 0 {
		urls, err = candidates(*prov, key)
		if err != nil {
			fmt.Printf("获取失败：%v\n", err)
			fmt.Println("请检查网络能否访问 github.io。")
			pause(reader)
			return
		}
	} else {
		mode = "完整"
	}

	if len(urls) == 0 {
		fmt.Printf("\n%s%s 目前没有地址清单。\n", *prov, *isp)
		pause(reader)
		return
	}

	if mode == "完整" {
		est := len(urls) * 4 / 60
		if est < 1 {
			est = 1
		}
		fmt.Printf("找到完整清单 %d 条，将全部测试（约 %d 分钟）。\n", len(urls), est)
		fmt.Println("中途可以按 Ctrl+C 停止。")
	}

	fmt.Printf("\n拿到 %d 条（%s），开始测试（每条最多 12 秒）…\n\n", len(urls), mode)
	results := make([]Result, 0, len(urls))
	for i, u := range urls {
		fmt.Printf("\r  [%d/%d] 测试中…", i+1, len(urls))
		results = append(results, probe(u))
	}
	fmt.Print("\r                                  \r")

	sort.SliceStable(results, func(i, j int) bool {
		return rank(results[i].Verdict) < rank(results[j].Verdict)
	})

	good := 0
	fmt.Println("=========== 测试结果 ===========")
	for _, r := range results {
		icon := "❌"
		if r.Verdict == "可播放" {
			icon = "✅"
			good++
		} else if r.Verdict == "有数据无视频" {
			icon = "⚠️"
		}
		fmt.Printf("%s %-10s %s\n", icon, r.Verdict, r.URL)
		if r.Detail != "" {
			fmt.Printf("   └─ %s（%dms）\n", r.Detail, r.MS)
		}
	}

	fmt.Printf("\n共 %d 条，其中 %d 条有视频数据。\n", len(results), good)

	if good > 0 {
		fmt.Println("\n把带 ✅ 的那条填进 app 的「直播源」试试。")
		fmt.Println("注意：本工具只能确认「有音视频数据」，最终能否播放还要看你的设备和 app。")
	} else {
		fmt.Println("\n没有测到可用的。可能是这个组合确实没有公开源，")
		fmt.Println("也可能是你的电脑不在 IPTV 网络内（比如只连了普通 Wi-Fi）。")
	}

	if len(results) > 0 {
		fmt.Print("\n正在回传结果…")
		if err := report(*prov, *isp, results); err != nil {
			fmt.Printf(" 失败（不影响使用）：%v\n", err)
		} else {
			fmt.Println(" 完成，谢谢！")
		}
	}

	save(*prov, *isp, results)

	// 若有能播的地址，尝试按频道 ID 规律扩展（同平台 ID 通常连号）
	if good > 0 {
		expand(reader, *prov, *isp, results)
	}

	pause(reader)
}

func banner() {
	fmt.Println("=====================================")
	fmt.Println("   直播源本地探测工具  v1.0")
	fmt.Println("   在你自己的网络上测试，结果最准")
	fmt.Println("=====================================")
	fmt.Println()
}

func ask(r *bufio.Reader, prompt string) string {
	fmt.Print(prompt)
	s, _ := r.ReadString('\n')
	return strings.TrimSpace(s)
}

func pause(r *bufio.Reader) {
	fmt.Print("\n按回车键退出…")
	r.ReadString('\n')
}

func ispKey(s string) string {
	switch {
	case strings.Contains(s, "联通"):
		return "unicom"
	case strings.Contains(s, "移动"), strings.Contains(s, "广电"):
		return "mobile"
	case strings.Contains(s, "电信"):
		return "telecom"
	}
	return ""
}

func candidates(prov, isp string) ([]string, error) {
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	req, _ := http.NewRequestWithContext(ctx, "GET", configURL+"?t="+fmt.Sprint(time.Now().Unix()), nil)
	req.Header.Set("User-Agent", UA)
	resp, err := client.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 {
		return nil, fmt.Errorf("HTTP %d", resp.StatusCode)
	}
	var cfg Config
	if err := json.NewDecoder(resp.Body).Decode(&cfg); err != nil {
		return nil, err
	}
	if m, ok := cfg.Pool[prov]; ok {
		return m[isp], nil
	}
	return nil, nil
}

// fullList 尝试获取该省份的完整频道清单（由用户提供的组播文件整理而来）
func fullList(prov, isp string) ([]string, error) {
	slug, ok := provSlug[prov]
	if !ok {
		return nil, nil
	}
	u := listBase + slug + "_" + isp + ".txt"
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	req, _ := http.NewRequestWithContext(ctx, "GET", u, nil)
	req.Header.Set("User-Agent", UA)
	resp, err := client.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 {
		return nil, fmt.Errorf("HTTP %d", resp.StatusCode)
	}
	body, _ := io.ReadAll(io.LimitReader(resp.Body, 4*1024*1024))
	var out []string
	for _, line := range strings.Split(string(body), "\n") {
		line = strings.TrimSpace(line)
		if line == "" || strings.HasPrefix(line, "#") || !strings.Contains(line, ",") {
			continue
		}
		parts := strings.SplitN(line, ",", 2)
		u := strings.TrimSpace(parts[1])
		if strings.HasPrefix(u, "http") {
			out = append(out, u)
		}
	}
	return out, nil
}

func probe(raw string) Result {
	start := time.Now()
	r := Result{URL: raw}

	body, final, err := fetch(raw)
	if err != nil {
		r.Verdict, r.Detail, r.MS = "连接失败", shortErr(err), int(time.Since(start).Milliseconds())
		return r
	}

	// 播放列表可能是多级的（主列表 → 子列表 → 分片），最多下钻 4 层
	for depth := 0; depth < 4 && bytes.HasPrefix(body, []byte("#EXTM3U")); depth++ {
		seg := firstSegment(body, final)
		if seg == "" {
			r.Verdict, r.Detail = "返回网页", "播放列表里没有分片地址"
			r.MS = int(time.Since(start).Milliseconds())
			return r
		}
		body, final, err = fetch(seg)
		if err != nil {
			r.Verdict, r.Detail, r.MS = "连接失败", "分片 "+shortErr(err), int(time.Since(start).Milliseconds())
			return r
		}
	}

	r.Verdict, r.Detail = analyze(body)
	r.MS = int(time.Since(start).Milliseconds())
	return r
}

func fetch(u string) ([]byte, string, error) {
	ctx, cancel := context.WithTimeout(context.Background(), requestLimit)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, "GET", u, nil)
	if err != nil {
		return nil, "", err
	}
	req.Header.Set("User-Agent", UA)
	resp, err := client.Do(req)
	if err != nil {
		return nil, "", err
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 {
		return nil, "", fmt.Errorf("HTTP %d", resp.StatusCode)
	}
	buf, _ := io.ReadAll(io.LimitReader(resp.Body, readLimit))
	final := u
	if resp.Request != nil && resp.Request.URL != nil {
		final = resp.Request.URL.String()
	}
	return buf, final, nil
}

func firstSegment(body []byte, base string) string {
	for _, line := range strings.Split(string(body), "\n") {
		line = strings.TrimSpace(line)
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		if strings.HasPrefix(line, "http") {
			return line
		}
		if b, err := url.Parse(base); err == nil {
			if ref, err := url.Parse(line); err == nil {
				return b.ResolveReference(ref).String()
			}
		}
	}
	return ""
}

// analyze 根据内容判断这条流的状态
func analyze(buf []byte) (string, string) {
	if bytes.HasPrefix(buf, []byte("#EXTM3U")) {
		return "返回网页", "嵌套播放列表"
	}
	head := buf
	if len(head) > 300 {
		head = head[:300]
	}
	lowHead := bytes.ToLower(head)
	if bytes.Contains(lowHead, []byte("<html")) || bytes.Contains(lowHead, []byte("<!doctype")) {
		return "返回网页", "需要登录或已失效"
	}
	if i := tsAlign(buf); i >= 0 {
		valid, video := tsStats(buf, i)
		if video >= 3 {
			return "可播放", fmt.Sprintf("TS 包 %d，含视频", valid)
		}
		return "有数据无视频", fmt.Sprintf("TS 包 %d，未检测到视频", valid)
	}
	if len(buf) >= 12 && bytes.Contains(buf[:64], []byte("ftyp")) {
		return "可播放", "MP4 流"
	}
	if len(buf) == 0 {
		return "有数据无视频", "收到空响应"
	}
	n := len(buf)
	if n > 8 {
		n = 8
	}
	return "未知", fmt.Sprintf("前 8 字节 %x", buf[:n])
}

func tsAlign(buf []byte) int {
	n := len(buf)
	if n > 2000 {
		n = 2000
	}
	for i := 0; i < n; i++ {
		if buf[i] != 0x47 {
			continue
		}
		if i+188 >= len(buf) || buf[i+188] == 0x47 {
			return i
		}
	}
	return -1
}

func tsStats(buf []byte, off int) (valid, video int) {
	for p := off; p+188 <= len(buf); p += 188 {
		if buf[p] != 0x47 {
			continue
		}
		pid := int(buf[p+1]&0x1F)<<8 | int(buf[p+2])
		if pid == 0x1FFF {
			continue
		}
		valid++
		afc := (buf[p+3] >> 4) & 0x3
		start := 4
		if afc == 3 {
			start = 5 + int(buf[p+4])
		}
		if start+4 <= 188 {
			end := start + 64
			if end > 188 {
				end = 188
			}
			chunk := buf[p+start : p+end]
			if bytes.Contains(chunk, []byte{0, 0, 1, 0xE0}) ||
				bytes.Contains(chunk, []byte{0, 0, 1, 0xE1}) ||
				bytes.Contains(chunk, []byte{0, 0, 1, 0xE2}) {
				video++
			}
		}
	}
	return valid, video
}

func report(prov, isp string, results []Result) error {
	// 明细：把所有测过的地址连结果一起回传，方便后期分析
	type detail struct {
		URL     string `json:"url"`
		Verdict string `json:"verdict"`
		Detail  string `json:"detail"`
		MS      int    `json:"ms"`
	}
	details := make([]detail, 0, len(results))
	for _, r := range results {
		details = append(details, detail{r.URL, r.Verdict, r.Detail, r.MS})
	}
	detailJSON, _ := json.Marshal(details)

	good := make([]string, 0, len(results))
	for _, r := range results {
		if r.Verdict == "可播放" {
			good = append(good, r.URL)
			if len(good) >= 300 {
				break
			}
		}
	}
	body := map[string]any{
		"province": prov,
		"isp":      isp,
		"result":   "本机探测：" + summary(results),
		"url":      strings.Join(good, "\n"),
		"detail":   string(detailJSON),
		"note":     "来自 tvsim-prober",
		"page":     time.Now().Format("2006-01-02"),
		"ts":       time.Now().UTC().Format(time.RFC3339),
	}
	data, _ := json.Marshal(body)
	ctx, cancel := context.WithTimeout(context.Background(), 12*time.Second)
	defer cancel()
	req, _ := http.NewRequestWithContext(ctx, "POST", reportURL, bytes.NewReader(data))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("User-Agent", UA)
	resp, err := client.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 {
		return fmt.Errorf("HTTP %d", resp.StatusCode)
	}
	return nil
}

func summary(results []Result) string {
	good := 0
	for _, r := range results {
		if r.Verdict == "可播放" {
			good++
		}
	}
	return fmt.Sprintf("%d 条中 %d 条可播放", len(results), good)
}

func saveDir() string {
	if home, err := os.UserHomeDir(); err == nil {
		d := filepath.Join(home, "Desktop")
		if st, err := os.Stat(d); err == nil && st.IsDir() {
			return d
		}
		if st, err := os.Stat(home); err == nil && st.IsDir() {
			return home
		}
	}
	return "."
}

func save(prov, isp string, results []Result) {
	name := filepath.Join(saveDir(), fmt.Sprintf("%s_%s_测试结果_%s.txt",
		prov, isp, time.Now().Format("0102_1504")))
	var b strings.Builder
	b.WriteString(fmt.Sprintf("# %s %s 本机测试结果\n", prov, isp))
	b.WriteString(fmt.Sprintf("# 时间：%s\n\n", time.Now().Format("2006-01-02 15:04:05")))
	for _, r := range results {
		if r.Verdict == "可播放" {
			b.WriteString(r.URL + "\n")
		}
	}
	abs, _ := filepath.Abs(name)
	if err := os.WriteFile(name, []byte(b.String()), 0644); err == nil {
		fmt.Printf("\n可用的地址已保存到：\n  %s\n", abs)
		if good := strings.Count(b.String(), "http"); good == 0 {
			fmt.Println("  （这次没有测到可用地址，文件里只有表头）")
		}
	} else {
		fmt.Printf("\n保存失败：%v\n", err)
	}
}

// expand 找出地址里最长的一段数字，往前后各扫 N 个，看是否能发现更多频道
func expand(reader *bufio.Reader, prov, isp string, results []Result) {
	var anchor string
	var id int64
	var tmpl string
	for _, r := range results {
		if r.Verdict != "可播放" {
			continue
		}
		if a, i, tp, ok := longestDigits(r.URL); ok {
			anchor, id, tmpl = a, i, tp
			break
		}
	}
	if anchor == "" {
		return
	}
	// 中国移动的 CDN 对无效 ID 会返回"宣传频道"而不是 404，
	// 靠 ID 扩展会扫出一堆假频道，直接跳过。
	if strings.Contains(strings.ToLower(tmpl), "chinamobile") {
		fmt.Println("\n提示：该运营商对无效 ID 返回宣传频道，无法靠 ID 规律扩展，已跳过。")
		return
	}
	fmt.Printf("\n发现频道 ID 规律：%s（当前 %d）\n", anchor, id)
	fmt.Print("要扫描前后各 80 个 ID，看能不能找到更多台吗？（y=扫 / 回车=跳过）：")
	ans, _ := reader.ReadString('\n')
	if !strings.HasPrefix(strings.ToLower(strings.TrimSpace(ans)), "y") {
		return
	}

	var extra []string
	for d := int64(-80); d <= 80; d++ {
		if d == 0 {
			continue
		}
		u := strings.Replace(tmpl, anchor, fmt.Sprintf("%d", id+d), 1)
		fmt.Printf("\r  扫描中 %d/%d …", d+80, 161)
		if r := probe(u); r.Verdict == "可播放" {
			extra = append(extra, u)
		}
	}
	fmt.Print("\r                        \r")
	if len(extra) == 0 {
		fmt.Println("没有发现更多频道（可能这个平台的 ID 不连续）。")
		return
	}
	fmt.Printf("额外发现 %d 条可播放地址：\n", len(extra))
	for _, u := range extra {
		fmt.Println("  " + u)
	}
	name := filepath.Join(saveDir(), fmt.Sprintf("%s_%s_扩展_%s.txt", prov, isp, time.Now().Format("0102_1504")))
	if err := os.WriteFile(name, []byte(strings.Join(extra, "\n")+"\n"), 0644); err == nil {
		fmt.Printf("\n已保存到：%s\n", name)
	}
	if err := reportExpanded(prov, isp, extra); err == nil {
		fmt.Println("扩展结果已回传。")
	}
}

// longestDigits 找出 URL 中最长的一段连续数字
func longestDigits(u string) (anchor string, val int64, tmpl string, ok bool) {
	best := ""
	start := -1
	for i := 0; i <= len(u); i++ {
		if i < len(u) && u[i] >= '0' && u[i] <= '9' {
			if start < 0 {
				start = i
			}
		} else if start >= 0 {
			if i-start > len(best) {
				best = u[start:i]
			}
			start = -1
		}
	}
	// 频道 ID 一般是 6~12 位；4 位的多半是端口号，排除
	if len(best) < 6 || len(best) > 12 {
		return "", 0, "", false
	}
	v, err := strconv.ParseInt(best, 10, 64)
	if err != nil {
		return "", 0, "", false
	}
	return best, v, strings.Replace(u, best, "{{ID}}", 1), true
}

func reportExpanded(prov, isp string, urls []string) error {
	if len(urls) > 200 {
		urls = urls[:200]
	}
	body := map[string]any{
		"province": prov,
		"isp":      isp,
		"result":   fmt.Sprintf("ID扩展：新增 %d 条", len(urls)),
		"url":      strings.Join(urls, "\n"),
		"note":     "来自 tvsim-prober 扩展扫描",
		"page":     time.Now().Format("2006-01-02"),
		"ts":       time.Now().UTC().Format(time.RFC3339),
	}
	data, _ := json.Marshal(body)
	ctx, cancel := context.WithTimeout(context.Background(), 12*time.Second)
	defer cancel()
	req, _ := http.NewRequestWithContext(ctx, "POST", reportURL, bytes.NewReader(data))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("User-Agent", UA)
	resp, err := client.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	return nil
}

func shortErr(err error) string {
	s := err.Error()
	if len(s) > 50 {
		s = s[:50]
	}
	return s
}

func rank(v string) int {
	switch v {
	case "可播放":
		return 0
	case "有数据无视频":
		return 1
	case "未知":
		return 2
	default:
		return 3
	}
}
