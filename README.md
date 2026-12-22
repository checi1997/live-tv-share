# IPTV 直播源查询

按「省份 + 运营商」查询可用 IPTV 直播源地址的静态页面。

- 纯静态，无构建、无后端
- 源清单托管在 GitHub Gist，与页面解耦，可独立更新
- 每 30 天轮换一期
- 两个页面共用 `assets/site.css` 一套样式令牌（浅色 / 深色随系统切换）
- 动效写在 `site.css` 末尾的「动效」段：入场错峰、滚动揭示、复制反馈；全部走 `opacity` / `transform`，并遵循系统「减弱动态效果」设置

## 本地预览

```bash
python3 -m http.server 8788
```

## 部署

GitHub Pages，自定义域名 `tv.stripchatslive.com`（见 `CNAME`）。
