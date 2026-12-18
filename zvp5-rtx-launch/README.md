# ZVP5 // BUILT DIFFERENT — 镇海中学义工平台 3D 发布片（Canary Pro 液态玻璃版）

为 **ZVP5 · 镇海中学义工管理平台** 制作的 46 秒全 3D 宣传片。本版在 RTX 式产品发布片运镜语法（产品舞台、数据通道、数据核心特写、节拍硬切与闪光）之上，
将整体视觉重制为 `zvp5-main` 的 **canary-pro（zvp5-frontend-pro）** 配色与材质：浅灰蓝画布、天空蓝主强调、深墨蓝辅助、白/蓝磨砂液态玻璃卡片、拉丝铝边框与
天空/薄荷/奶油/长春花蓝柔光色团；全部 HUD 改为相机空间 0.22 m 处的液态玻璃胶囊卡片，墨色文字始终位于最前层，消除 3D 字穿模、被几何遮挡与面板内图文重叠。

> **状态（2026-12-17，终版）**：按最终要求以 **16 samples + 开启降噪** 完成 720p 验证与 1080p30 全量重渲
> （**Cycles · RTX 4090 OptiX · Blender 5.3.1 · 16 samples · denoise=True · AgX Medium High Contrast**），成片、海报、关键帧、配乐、场景与 README 已全部同步。

成片规格：**1920×1080 · 30 fps · 46.000 s / 1380 帧 · H.264 Main@L4.0（视频 11.12 Mbps）+ AAC-LC 256k 48 kHz 立体声**，65,476,198 字节（约 62.4 MiB），`faststart`；
实测综合响度 **−11.3 LUFS / LRA 2.8 LU / True Peak −2.0 dBFS**；全部镜头、建模、材质、文字、配乐均为原创、可复现。

## 成品与素材

| 文件 | 说明 |
| --- | --- |
| [`zvp5-rtx-launch-1080p30.mp4`](zvp5-rtx-launch-1080p30.mp4) | **终版成片**：1920×1080，30 fps，46.000 s，1380 帧，H.264 Main@L4.0 11.12 Mbps + AAC-LC 256k 48 kHz 立体声，65,476,198 字节，`faststart`；−11.3 LUFS / LRA 2.8 LU / True Peak −2.0 dBFS |
| [`zvp5-rtx-poster.jpg`](zvp5-rtx-poster.jpg) | 终版 1920×1080 海报帧（44.6 s 抽帧：ZVP5 玻璃铭牌 + 终章标语卡片） |
| [`zvp5-score.wav`](zvp5-score.wav) | 本轮更新配乐：48 kHz 立体声 16-bit PCM，120 BPM，46.0 s；0–39 s 与上一版逐 bit 相同，39–46 s 终章重写为温暖回落收束（WAV 实测 −11.2 LUFS / LRA 2.9 LU / True Peak −1.2 dBFS） |
| [`scene.blend`](scene.blend) | 终版实际提交渲染的 Blender 场景（5,983,492 字节，1,535 个对象；Cycles `samples=16`、`use_denoising=True`；本地 Blender 5.0.1 组装，远程 Blender 5.3.1 渲染） |
| `keyframes/phase1-720p/` | 终版 720p 关键帧验证：46 帧 PNG（`frames=1-1380, step=30`，1280×720，**16 samples，开降噪**）+ 6×8 联系表 `contact-720p.jpg` |
| `keyframes/phase2-motion/` | 运动专项验证联系表（同场景几何；第二轮 12 samples、无降噪阶段采集）：Z2 数据通道 48 帧（`391-630, step=5`，6×8，`contact-z2-720p-step5.jpg`）与 Z3 数据库展开 27 帧（`631-900, step=10`，5×6，`contact-z3-720p-step10.jpg`） |
| `keyframes/contact-final-1080p30.jpg` | 终版成片 4×4 抽帧联系表（每 2.875 s 一帧，共 16 帧） |
| `keyframes/phase3-render-log-excerpt.txt` | 终版 Phase 3 渲染日志节选（引擎、GPU、AgX、16 samples、`denoise=True`、1380 帧保存记录与耗时） |
| `src/`、`build.sh` | 场景生成脚本（`common.py` / `zones.py` / `build_scene.py`）、远程渲染客户端、配乐合成器（`music.cpp`）与可复现流程 |

## 第二轮修订（已重渲，终版开降噪）

1. **开场运镜放缓（Z0，帧 1–150，0–5 s）**：原 3 段低位横移/升降切镜改为 **单镜连续缓推**：
   自左前高位 `(-3.2, -15.8, 2.2)` 用 smoothstep 缓缓推向 `(0, -9.8, 2.95)`，目标 `(0, 0.35, 2.94)`，焦段 30→33 mm，最高速度约 **2.05 m/s**；
   保留蓝色扫描线与 HUD 卡片时序，首尾黑场淡入淡出不变。
2. **重做“更快响应”段落（Z2，帧 391–630，13–21 s）**：删除门环、出口大厅、响应圆盘与闪电徽记，改为 **单镜连续滑行穿过一条 6.2 m 宽 × 4.8 m 高的蓝色数据通道**（无内部切镜，约 24 mm 广角，最高 8.48 m/s）：
   - 通道内部 12 条通道铺设 **132 个彩色数据包方块**（边长约 0.27–0.52 m；品牌蓝/天空蓝/靛蓝/青/冰蓝/少量琥珀；彩色正面 + 亮白侧边 + 圆角倒角），以 **18–23 m/s** 沿 +Y 快速流过（79 条细发光速度拖尾）；任意帧镜头前方 45 m 内保持 34–37 个方块；
   - **四周细节**：每 4 m 一组白色/铝色肋框与顶灯、左右墙通长玻璃凹槽灯带与蓝/天蓝墙轨、地面双侧导轨/内车道线与指向 +Y 的箭头、18 块遥测面板（`REQ 200 / PUSH / ASYNC / CACHE / SYNC / STREAM / JWT / ACK / 200 OK` + 进度条 + 三色指示灯）以及对侧墙面 18 条蓝色指示机架（4 条白/天蓝/琥珀灯条）；
   - 材质新增数据通道专用发光主导壳面（`chan_wall / chan_ceil / chan_floor / chan_rib`）与数据包材质（`pkt_*`）；HUD 副题改为 `SPEED · DATA CHANNEL`，其余台词时序保持不变；
   - 本地校验：全部方块/拖尾均在通道内（越界 0），镜头与包体/拖尾最小间距 **0.85 m**，无穿模。
3. **数据库段落改为堆叠数据库展开 + 旋转（Z3，帧 631–900，21–30 s）**：删除斜置芯片与三层玻璃盘，改为 **6 层堆叠数据库圆盘**（半径 2.15 m、厚 0.36 m；陶瓷/霜玻璃/天蓝玻璃交替，拉丝铝腰环、蓝/天蓝/靛蓝/青顶部光环、每层 8 颗 LED 与非对称亮色锁扣作为旋转参照）：
   - 帧 631–650 保持紧凑堆叠（总高 2.56 m）→ 帧 650–865 平滑缓慢展开（总高 5.06 m，层间距 0.44→0.94 m）→ 帧 865–901 保持展开；
   - 631–901 绕 Z 轴匀速旋转 **151.8°**，展开后层间露出中央白色发光芯柱与 4 根 1.42 m 半径的蓝/天蓝/白细光杆；原有两条倾斜轨道环与数据节点继续反向旋转；
   - Z3 摄影机改为 4 段：低角度缓推近 → 环绕上升 → 中景弧线 → 高位拉远（31–40 mm），全程以 `(0,0,3.30)` 为中心，完整纳入 0.77–5.83 m 的展开高度；顶层保留 `ZVP5 / ORACLE ADB` 字样。
4. **配乐终章重写（`src/music.cpp`，39–46 s）**：0–39 s 保持原样（PCM 逐 bit 校验一致），仅替换最后一段原本上扬的铜管齐奏/八度主音与 build：
   - 删除 `leadNote(style=1)` 铜管高音旋律、44.5 s 高音铃声、43–44.5 s riser/反向钹/军鼓滚奏/通鼓与抬升式收束；
   - 改为温暖回落的收束：柔和 pad（Dm–Bb–F–Dm9）、中低音区 8 分拨弦琶音、新写的 `softLead` 下行主题（D5→…→D4 根音）、稀疏暖铃、半拍律动鼓组，最终在 44.5 s 轻落并淡出；
   - 母带沿用上一版峰值增益基准（`PREV_PEAK = 1.218293548f`）避免全局归一化改变 0–39 s；WAV 整体 **−11.2 LUFS / LRA 2.9 LU / True Peak −1.2 dBFS**，39–46 s 响度 −10.3 LUFS（旧 −9.5 LUFS）；混入成片 AAC 256k 后实测 −11.3 LUFS / LRA 2.8 LU / True Peak −2.0 dBFS。
5. **最终渲染参数（2026-12-17）**：按“开降噪，1080p/30/16 samples”重渲终版——`scene.blend` 与渲染任务均启用 `denoise=True` / `use_denoising=True`、`samples=16`、AgX Medium High Contrast；720p 关键帧验证 → 1080p 12 帧速度/画质探针 → 1080p30 全量 1380 帧依次完成；降噪后画面噪点消除、HUD/面板字体保持锐利，编码码率因画面更干净降至 11.12 Mbps。

## 第一轮修改清单（对照 1080p60 黑绿版）

1. **配色对齐 canary-pro**：以 `zvp5/zvp5-frontend-pro/src/styles/tokens.css`、`docs/DESIGN_PRINCIPLES.md`、`docs/DESIGN_BRIEF.md`、
   `src/views/HomeView.vue`、`src/components/AmbientCanvas.vue` 与 `SiteNav.vue` 为准重做整套材质与灯光：
   - 画布/背景：`#f3f6fa` 浅灰蓝 + canary day 环境色团（`#cfe5f8` 天空 / `#d8eee6` 薄荷 / `#f7efdd` 奶油 / `#e0deff` 长春花蓝）；
   - 主强调：品牌蓝 `#0071e3`（hover `#0077ed` / active `#006edb`）、天空蓝 `#59b3ff`、靛蓝 `#3052c9`、深墨蓝 `#175588`；
   - 文字：墨色 `#1d1d1f`、次级 `#6e6e73`、三级 `#636d7b`；语义色仅少量用于图表/状态：绿 `#34c759`、琥珀 `#ff9f0a`、青 `#30b0c7` / `#0d9488`、紫 `#af52de`、玫红 `#ff3b30`；
   - 材质：白/蓝磨砂液态玻璃（`panel_glass` / `portal_disc`）、拉丝铝框（`alu`）、白色陶瓷舞台（`ceramic` / `ceramic_cool`）、品牌蓝金属铭牌字（`logo_blue`）与液态玻璃 HUD 卡片（约 90% 不透明发光白 + 浅蓝边线）；
   - Z1 面板 UI 采用 canary-pro 首页语义：`义工时长` 三栏（校内 28.0h / 标准 25h / 112%、校外 17.0h / 标准 15h / 113%、社会实践 9.5h / 标准 18h / 53%）、
     `最近记录` 列表（校园整理 / 市图书馆 / 社区宣传 / 敬老院陪伴，已确认 / 待确认状态胶囊）、`累计记录 54.5h` 分项（28.0 / 17.0 / 9.5）与顶部横幅；示例数值取自 canary-pro 设计文档与 `HomeView.vue` 折算规则，未编造性能数字。
2. **“义工报名”改为“查看义工”**：Z4 功能玻璃牌中 `义工报名 / SIGNUP` 改为 **`查看义工 / VOLUNTEERS`**（列表图标），并重排转盘相位让
   `查看义工` 位于 30–39 s 近景主位；Z4 HUD 标题同步改为 **`从查看义工到审计，全链路闭环。`**，全场景无“报名”字样。
3. **修复字体与穿模**：
   - 所有面板/玻璃牌文字与图形分层排布（内层 UI 白板前表面 y=−0.052；基础图形层 −0.060；细节图形/进度条 −0.0665 / −0.069；文字层 −0.0745…−0.0695），互不共面、互不穿插；
   - Z1 进度条/徽章/分隔线全部移到卡片表面之前；Z4 玻璃牌为「图标芯片在上、中文、英文在下」的纵向结构；Z3 芯片铭文（第一轮）抬高到走线/焊盘之上；
   - HUD 改为相机空间 **0.22 m** 处的发光玻璃胶囊卡片（缩放 `35/lens × 0.11` 保持版面恒定），永远位于场景几何之前；转场黑幕/闪白位于 0.10 / 0.12 m；全部卡片自动按文字包围盒生成并校验安全框（0 张越界）；
   - 从系统 Noto Sans/Serif CJK SC Bold 子集化 `NotoSansSC-Bold.otf`（318,720 B）与 `NotoSerifSC-Bold.otf`（448,280 B），覆盖源码全部 693 个码位（587 个 CJK，含“查/看/园/刷/新”等），修正第一版子集缺字导致的豆腐块。
4. **时间轴原生 30 fps**：全片 1,380 帧 = 46.000 s，120 BPM → 每拍 15 帧；章节切点 151 / 391 / 631 / 901 / 1171 帧 = 5.0 / 13.0 / 21.0 / 30.0 / 39.0 s，切点闪光峰值透明度 0.10–0.13，首尾 12 帧 / 22 帧淡入淡出黑场。

## 分镜与台词

| 时间 | 段落 | 画面与运镜 | 屏幕台词 / 字幕 |
| --- | --- | --- | --- |
| 0:00–0:05 | **序章**（帧 1–150） | **单镜慢推**（30→33 mm，smoothstep，最高约 2.05 m/s）：自左前高位缓推向白玻铝框 ZVP5 玻璃铭牌，蓝色扫描线横向掠过；无内部切镜 | 镇海中学 · 义工管理平台 / ZHENHAI HIGH SCHOOL · ZVP5；不是迭代。是重构。/ NOT AN UPDATE. A REBUILD. |
| 0:05–0:13 | **01 美术设计大幅提升**（帧 151–390） | 低位横移进入液态玻璃面板阵列 → 弧线横移掠过 `义工时长` 主面板（三栏时长卡、进度条）→ 右侧近景掠过 `累计记录` 与玻璃边缘 → 拉远揭示 `最近记录`、横幅与柔光色团 | 01 美术设计大幅提升 / VISUAL DESIGN · LIQUID GLASS；以光为材 · 以界为形 / LIGHT AS MATERIAL · GLASS AS INTERFACE；液态玻璃设计语言 / 明暗双主题 · 中英双语 · PWA 离线 / 低 GPU 设备可选 流畅 / 精细 渲染档 |
| 0:13–0:21 | **02 更快响应**（帧 391–630） | **单镜连续滑行**穿过 6.2×4.8 m 蓝色数据通道（约 24 mm，最高 8.48 m/s）：132 个彩色数据包方块以 18–23 m/s 沿通道流过并带发光拖尾；四周为每 4 m 的肋框/顶灯、通长玻璃凹槽灯带与墙轨、地面导轨与箭头、18 块遥测面板与 18 条对侧指示机架 | 02 更快响应 / SPEED · DATA CHANNEL；快，是本能。/ FASTER RESPONSE；FASTER. / 每一次交互，都即刻响应；FastAPI 异步内核 / Socket.IO 实时推送 / 可选 Redis 读穿缓存；每一次点击，都即刻抵达。/ INSTANT RESPONSE |
| 0:21–0:30 | **03 全新数据库引擎**（帧 631–900） | **6 层堆叠数据库圆盘**：紧凑堆叠（高 2.56 m）低角度推近 → 环绕上升（层间开始缓慢展开）→ 中景弧线 → 高位拉远（展开至 5.06 m）；全程绕 Z 轴旋转 151.8°，展开后露出中央发光芯柱与 4 根细光杆，轨道环与节点持续旋转 | 03 全新数据库引擎 / DATA · ORACLE AUTONOMOUS DATABASE；数据，是平台的脉搏。/ DATA IS THE PULSE OF THE PLATFORM；Oracle Autonomous Database / 全新数据库引擎；53 个版本化 DDL / MongoDB → Oracle ADB 全量迁移 / SQLAlchemy 2.0 async；STORE MONITOR · RETENTION · BACKUP |
| 0:30–0:39 | **04 更齐全的功能**（帧 901–1170） | 自外围缓推进入环绕蓝色核心的 8 块功能玻璃牌（双人 TOTP / 时长核算 / 统计报表 / 审计留痕 / ZVAgent / 运维台 / **查看义工** / 通知中心）→ 右侧近景掠过 `查看义工` 与 `通知中心` → 38 mm 贴近 `查看义工` 主位 → 广角拉远 | 04 更齐全的功能 / FEATURES · ALL IN ONE；从查看义工到审计，全链路闭环。/ END-TO-END VOLUNTEER WORKFLOW；学生端 · 管理端 · 运维台 · ZVAgent / 四端一体，一站式志愿服务平台 / STUDENT · ADMIN · OPS · AI AGENT；AI 助手 ZVAgent / 持久会话 · 流式回复 · 内容安全 fail-closed；更齐全的功能 / 四大端 · 一站式志愿服务平台 |
| 0:39–0:46 | **终章**（帧 1171–1380） | 侧面低位弧线环绕 ZVP5 玻璃铭牌 → 正面低位缓推（ZVP5 + 镇海中学义工管理平台 + 英文全称）→ 十字拉远定格，蓝/白/天蓝光环、地环与横梁收束；黑场淡出；配乐为温暖回落收束 | 让每一份善意，/ EVERY KINDNESS COUNTS；都有迹可循。/ ZVP5 · BUILT FOR VOLUNTEERS；更美 · 更快 · 更稳 · 更全 / 镇海中学 · ZVP5 项目组 / OPEN SOURCE · MIT · 2026 |

### 文案事实来源

- 功能与架构表述全部来自仓库 `README.md` / canary-pro 界面文案：FastAPI 异步、Socket.IO 实时推送、可选 Redis 读穿缓存、ZVAgent 流式回复与内容安全 fail-closed、Oracle Autonomous Database、53 个版本化 DDL、SQLAlchemy 2.0 async、Web SSH 双人 TOTP、通知中心、MIT 开源等。
- Z1 演示 UI 的 28.0h / 17.0h / 9.5h、标准 25h / 15h / 18h、折算百分比与累计 54.5h 取自 `zvp5-frontend-pro/docs/DESIGN_BRIEF.md` 与 `src/views/HomeView.vue` 的 canary 标准/折算规则；列表名称取自设计文档示例，属概念界面演示数据，不是线上统计。
- Z2 面板标签（`REQ 200 / PUSH / ASYNC / CACHE / SYNC / STREAM / JWT / ACK / 200 OK`）为装饰性遥测符号，取自平台异步/推送/缓存/认证语汇，不是性能指标。
- Z4 功能牌中的 `查看义工` 为指定修正（平台无“义工报名”，对应用户端查看义工列表）。

## 美术与技术设计

- **视觉语言（Canary Pro 液态玻璃）**：浅灰蓝画布 + canary day 四色柔光背景球（`blob_sky / blob_mint / blob_cream / blob_lilac / blob_peach`）；白色陶瓷舞台与拉丝铝边框；磨砂白蓝玻璃（`panel_glass`、`portal_disc`）与发光白/蓝 UI 层；天空蓝与品牌蓝用于光带、圆环、进度条、图标与核心；墨色文字保证对比。
- **16 spp + 开降噪终版设置**：`scene.cycles.samples = 16`，`scene.cycles.use_denoising = True`（提交参数 `denoise=true`），关闭自适应采样；材质保持发光主导的“平涂 UI + 局部金属/玻璃高光”：Z2 数据通道壳面使用专用发光缎面材质（`chan_wall / chan_ceil / chan_floor / chan_rib`），数据包方块为带清漆高光与自发光的 `pkt_*` 材质、拖尾为纯发光细条；其余大面积面板使用 `panel_glass` / `portal_disc`；World 环境光强度 0.46，大面积柔光箱仅保留轮廓与高光；Cycles 反弹上限 3（diffuse 1 / glossy 2 / transmission 0 / transparent 6），关闭焦散，间接钳制 4.0。合成器仅保留轻微 Bloom（阈值 1.15、强度 0.22、尺寸 0.5），去除色散，保持 HUD 字体锐利。
- **6 个独立摄影棚分区**（x = 0 / 120 / 240 / 360 / 480 / 600 m），单台摄影机按帧烘焙位置/朝向/焦距/横滚与 HUD 缩放；硬切全部由逐帧关键帧完成（无 Python 驱动器、无回调脚本，可在 `--disable-autoexec` 沙箱内安全渲染）。
- **场景规模**：1,535 个对象（Z0 56 / Z1 66 / Z2 784 / Z3 181 / Z4 136 / Z5 61 / 其余为 HUD、相机、灯光与转场平面）；文字全部为 3D 挤出网格（Orbitron Black / Rajdhani Bold / JetBrains Mono / Noto Sans SC Bold / Noto Serif SC Bold，6 个字库合计 1,696,428 字节；中文子集覆盖源码全部 693 个码位）。
- **HUD 玻璃卡片**：屏幕空间 3D 字体与圆角玻璃底板绑定摄影机，位于镜头前 0.22 m（缩放系数 `0.11 × 35/lens`，在 2 m 参考版面坐标中设计）；`hud_card` 以约 90% 不透明度发光白 + 浅蓝描边 `hud_border` 实现液态玻璃胶囊；品牌角标、章节题注、顶部主标题/副标题、左下列表与终章标语全部在 Blender 内完成；卡片包围盒在生成时自动校验安全框，0 张越界。
- **运镜**：全部镜头使用 smoothstep 缓动曲线与约 24–40 mm 等效焦段；Z0 单镜 30→33 mm，Z2 单镜 23.9–24.5 mm 零横滚，Z3 四镜 31–40 mm；切点闪光使用摄影机子级透明发光平面关键帧（10–13% 峰值）。
- **配乐（`src/music.cpp`，零采样）**：D 小调 120 BPM；0–39 s 与上一版逐 bit 相同（Sub 长音与钟声 → 四踩 + 8 分 Bass + 拨弦琶音 → 16 分驱动 Bass + 加速琶音 + 军鼓滚奏 → 半拍重鼓 + 数据滴答 + 合唱层 → 大调化推进 F–C–Dm–Bb + 主奏旋律）；**重写 39–46 s 终章**：柔和 pad（Dm–Bb–F–Dm9）+ 中低音区 8 分拨弦 + 新 `softLead` 下行主题（D5→D4）+ 稀疏暖铃 + 半拍鼓组，取消原铜管齐奏/八度上扬/riser/反向钹/军鼓滚奏/通鼓，44.5 s 轻落淡出；Freeverb 式混响、乒乓延迟、侧链泵感、tanh 母带软削波，母带增益基准沿用 `PREV_PEAK = 1.218293548f`。WAV 实测整体 **−11.2 LUFS / LRA 2.9 LU / True Peak −1.2 dBFS**，39–46 s 为 −10.3 LUFS（旧版 −9.5 LUFS）。

## 三阶段渲染流程（2026-12-17 终版 16 spp + 降噪实际执行记录）

渲染通过远程 GPU 网关完成（Cycles · RTX 4090 · OptiX · Blender 5.3.1，强制 AgX）；本机（ARM64，无 GPU）负责本地 Blender 5.0.1 场景组装/数值校验、配乐合成与检查。
终版全程 **16 samples、开启降噪、AgX Medium High Contrast**；本轮（开降噪终版）共消耗 **2,394 GPU 秒**（73 + 28 + 2293）。

| 阶段 | 任务参数 | 结果 |
| --- | --- | --- |
| **Phase 1 · 720p 关键帧验证** | 1280×720，`frames=1-1380, step=30`（46 帧），samples 16，`denoise=true`，PNG，`AgX - Medium High Contrast` | 任务 `bl_98e8de4885d544b5`：73 GPU s，46/46 帧完成；抽检确认降噪后画面干净、HUD/面板文字锐利、Z0–Z5 构图与字库无异常；帧与联系表见 `keyframes/phase1-720p/` |
| **Phase 2 · 1080p 速度/画质探针** | `frames=601-612`（12 帧），1920×1080，samples 16，`denoise=true`，PNG，`AgX - Medium High Contrast` | 任务 `bl_17ce5740572046fa`：28 GPU s，稳态 **1.80–1.83 s/帧**；检查 1080p 去噪后细节与 HUD 清晰度，确认全量预计约 42 分钟、配额充足，设定超时 5400 s |
| **Phase 3 · 1080p30 全量渲染导出** | `frames=1-1380`，1920×1080，30 fps，16 samples，`denoise=true`，H.264（`crf=18`），`AgX - Medium High Contrast`，`timeout_seconds=5400` | 任务 `bl_5621e5bbf2044558`：**2293 GPU s**（日志首帧 00:06.285 保存、末帧 38:06.669 保存，末帧 1.34 s），1380/1380 帧全部完成；日志确认 `Blender 5.3.1`、`RTX 4090 OPTIX`、`samples=16 denoise=True`、`view=AgX look=AgX - Medium High Contrast`。编码输出 `render.mp4`：1920×1080@30，H.264 Main@L4.0，11.12 Mbps，63,971,204 字节，1380 帧 / 46.000 s；混入配乐（AAC-LC 256k，48 kHz）后成片 `zvp5-rtx-launch-1080p30.mp4` **65,476,198 字节**，音视频同为 46.000 s；4×4 联系表、1 fps 抽检表、19.5 s/26.0 s 解码帧与 44.6 s 海报帧均已检查通过 |

> 注：`keyframes/phase2-motion/` 的 Z2/Z3 运动联系表来自 2026-12-16 第二轮同场景几何的 12 spp 无降噪运动验证（任务 `bl_c5aa2f6d57234354` 75 GPU s、`bl_2ac7de68bfc142a6` 45 GPU s）；本轮几何未改动，仅将采样/降噪升级为终版 16 spp + denoise，因此沿用该运动联系表；终版 720p 关键帧与 1080p 成片均为 16 spp + 降噪渲染。

### 提交前本地校验

- Blender 5.0.1 本地构建终版 `scene.blend`：1,535 个对象；`samples=16`、`use_denoising=True`、30 fps、1380 帧、1920×1080；HUD 安全框检查 **0 张越界**；`py_compile` / `bash -n` 通过；中文字库覆盖检查无缺字。
- 相机与动画数值抽检：Z0 单镜最高 2.05 m/s；Z2 单镜最高 8.48 m/s，镜头位于通道内（x ±0.30 m / z 2.21–2.49 m），132 个方块 18–23 m/s，镜头前方 45 m 内稳定 34–37 个方块，与包体/拖尾最小距离 **0.85 m**，全部包体与拖尾通道内越界 0；Z3 堆叠总高 2.56 m（帧 631）→ 5.06 m（帧 865），旋转 0→151.8°。
- 配乐：`g++ -O2` 重建 `zvp5-score.wav` 与工程文件逐字节一致；0–39 s 原始 PCM 与上一版 `cmp` 一致；WAV 整体 −11.2 LUFS / LRA 2.9 LU / True Peak −1.2 dBFS。

### 复现

```bash
# 依赖：本地 Blender 5.x、g++、curl、ffmpeg/ffprobe；GPU 网关 Key（默认 ~/gpu-gateway.key）
# 注意：build.sh 会向 GPU 网关提交 5 个渲染任务（约 2400 GPU s）；请先完成 720p 验证再跑全量
./build.sh          # 0–4 阶段的建模/配乐/提交命令（含 Phase 3 后的下载/混音/抽帧提示）
```

单独生成：

```bash
blender -b --factory-startup --python src/build_scene.py -- /path/to/scene.blend
g++ -O2 -std=c++17 -o "${TMPDIR:-$HOME/tmp}/music" src/music.cpp && "${TMPDIR:-$HOME/tmp}/music" zvp5-score.wav
# 720p 关键帧验证（16 samples，开降噪）
python3 src/render_remote.py submit scene.blend '{"frames":"1-1380","step":30,"samples":16,"resolution":"1280x720","look":"AgX - Medium High Contrast","format":"PNG","denoise":true,"encode":false,"timeout_seconds":900}'
# Z2 / Z3 720p 运动抽帧（可选；16 samples，开降噪）
python3 src/render_remote.py submit scene.blend '{"frames":"391-630","step":5,"samples":16,"resolution":"1280x720","look":"AgX - Medium High Contrast","format":"PNG","denoise":true,"encode":false,"timeout_seconds":900}'
python3 src/render_remote.py submit scene.blend '{"frames":"631-900","step":10,"samples":16,"resolution":"1280x720","look":"AgX - Medium High Contrast","format":"PNG","denoise":true,"encode":false,"timeout_seconds":900}'
# 1080p30 全量渲染（16 samples，开降噪）
python3 src/render_remote.py submit scene.blend '{"frames":"1-1380","samples":16,"resolution":"1920x1080","look":"AgX - Medium High Contrast","format":"PNG","denoise":true,"fps":30,"encode":true,"codec":"h264","crf":18,"timeout_seconds":5400}'
# 下载成片视频后混入原创配乐
ffmpeg -y -i render.mp4 -i zvp5-score.wav -map 0:v:0 -map 1:a:0 -c:v copy -c:a aac -b:a 256k -ar 48000 -movflags +faststart -shortest zvp5-rtx-launch-1080p30.mp4
```

### 说明

- 画面为原创概念视觉片：3D 铭牌、面板与图标均为艺术化产品表达，Z1 数字为 canary-pro 设计文档示例数据，不是真实产品截图或线上统计；Z2 遥测面板文字为装饰性语汇，不代表性能数据。
- 第三方字体均采用 SIL OFL / Apache 许可：Orbitron、Rajdhani、JetBrains Mono（OFL）、Noto Sans/Serif SC（OFL，由系统 Noto CJK Bold 重新子集化）；`src/render_remote.py` 网关地址已更新为当前可用域名。
- 仓库中已有的 `video-intro/`、`zvp5-promo/`、`zvp5-neon-intro/`、`zvp5-tencent-43-20261128/` 均未被修改或复用。上一版 1080p60 黑绿成片与旧关键帧未随本版交付；此前 12 spp 无降噪版（`bl_24d82986100246d9`）与更早的 canary 初版（`bl_683687e50b1c438a`）任务记录仍保留在 GPU 网关。
