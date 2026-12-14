# ZVP5 平台介绍片

这是一个目标规格为 **90 秒、1920×1080、30fps** 的单画布软件 3D 作品。世界空间几何由 Canvas 2D 投影、深度绘制与定向光着色，不依赖 CDN、WebGL、构建工具或网络。打开 `index.html` 可预览；任意时刻可通过 `window.seek(seconds)` 确定性定位。

## 分镜

- **0–24s · Canary Art**：三一学院式的 3D 图书馆、翻页账本，光点完成
  `ZVMS4 → ZVP5` 的跃迁，并引出四套主题。
- **24–44s · Canary Pro**：玻璃数据廊与 ADB 盘片引擎，表现服务器性能优化、
  Oracle Autonomous Database 和批量操作。
- **44–66s · Canary Astra**：深空行星、OCR 扫描、学海设备轨道和威胁管理光圈。
- **66–90s · Canary**：赛博朋克夜城中加速穿行，GitHub push、CI、Vitest、
  pytest、Release 与健康检查，最后为贡献者署名。

署名信息：`xiaobo2010` 小波和他的鱼（后端）；凌（Canary / Pro / Astra）；
`wzxundesigned` 翁振轩（吉祥物）；`albxy` wxy（Art / 安全测试 / 速度优化）。

## 声音

配乐由 `score.py` 以固定种子原创程序合成，运行 `python3 score.py` 生成 **`score.wav`**（48kHz 双声道、90 秒）。导出时音频从第 0 秒与画面时钟对齐。页面支持确定性画面时钟。

## 播放与逐帧检查

- 普通播放：`index.html`
- 调试拖动：`index.html?debug=1`
- 定格（不会自动播放）：`index.html?clean=1`
- 定格到指定时间：`index.html?clean=1&t=37.5`
- 控制台逐帧：`window.seek(37.5); canvas.toDataURL('image/png')`
- 键盘：`Space` 暂停/继续，`R` 从头播放。

`?clean=1` 是给 `render.cjs` 使用的稳定入口：它不会启动页面时钟，也不会启动
音频；导出器应在每一帧调用 `window.seek(frame / 30)`，然后读取 `#film`。

## CPU 导出建议

本文件使用 Canvas 2D 执行软件 3D 投影、三角面深度绘制、线框和粒子；导出为纯 CPU。`node render.cjs` 默认使用浏览器 JPEG（质量 0.96）串行流式导出，经 `mjpeg` image2pipe 送入 ffmpeg，避免 PNG 编解码瓶颈；设置 `FRAME_FORMAT=png` 可切换无损模式。支持 `PLAYWRIGHT_BROWSERS_PATH`、`FFMPEG_BIN`、`FPS`、`SCALE`、`OUTPUT`、`DURATION`、`AUDIO`、`FRAME_FORMAT` 环境变量。本目录不预置大型 MP4。当前成片已串行导出完整 2700 帧，并以半秒间隔检查全片时间轴与转场。改动镜头、场景或字幕后，应重新导出并检查完整时间线，不能以少数关键帧代替。音视频封装时以 30fps、90 秒为准，并将 `score.wav` 从 0 秒对齐。
