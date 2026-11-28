# IPTV 直播源查询

按「省份 + 运营商」查询可用 IPTV 直播源地址的静态页面。

- 纯静态，无构建、无后端
- 源清单托管在 GitHub Gist，与页面解耦，可独立更新
- 每 30 天轮换一期

## 本地预览

```bash
python3 -m http.server 8788
```

## 部署

GitHub Pages，自定义域名 `tv.stripchatslive.com`（见 `CNAME`）。
