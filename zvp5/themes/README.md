# 接入新主题

每个主题是一套独立构建的完整前端，包含自己的页面、导航和样式。默认主题 `canary` 使用根路径 `/`，新增主题随主站构建统一产出到 `/themes/<id>/`。接入时需要准备前端源码、添加构建清单条目，并同步后端注册表。

## 1. 准备前端源码

- 源码在同一个仓库的远端分支时，使用 `source.kind: "git"`。`ref` 填分支名，`path` 填前端项目相对该分支根目录的路径。
- 源码随当前分支提交时，使用 `source.kind: "local"`。`path` 填前端项目相对仓库根目录的路径，省略 `ref`。
- 前端构建须生成 `dist/index.html`。主题子应用使用 Vue Router 的 hash 路由：`createWebHashHistory(import.meta.env.BASE_URL)`。这样刷新只请求 `/themes/<id>/`，不依赖 nginx 为每个主题做 SPA 回落；旧 history 深链接会由根入口改写到 `#/...`。静态资源仍按 Vite 的子路径输出。对于暂时无法修改源码的既有分支，清单的 `build.patch` 支持按 `file`、`from`、`to` 声明构建前替换。[主题清单](./manifest.json)

## 2. 在清单中登记

将以下对象加入 `manifest.json` 的 `themes` 数组，并替换示例分支、目录和文案。`id` 最长 32 个字符，以小写字母或数字开头，其余字符可以是小写字母、数字或连字符。`id` 和 `base` 在清单中都须唯一，`base` 固定为 `/themes/<id>/`。[主题清单](./manifest.json)

```json
{
  "id": "canary-example",
  "label": "Canary Example",
  "description": "用于预览的新前端",
  "status": "experimental",
  "base": "/themes/canary-example/",
  "source": {
    "kind": "git",
    "ref": "v5-canary-example",
    "path": "zvp5/zvp5-frontend-example"
  },
  "build": {
    "kind": "vite",
    "install": ["pnpm", "install", "--frozen-lockfile"],
    "command": ["pnpm", "exec", "vite", "build"]
  }
}
```

预览构建器会给 `build.command` 追加 `--base=/themes/canary-example/`，将子应用产物并入主站产物，注入主题切换器，并生成供未登录或回落场景读取的静态 `/themes.json`（已登录页面优先读取后端 `/v1/themes` 注册表）。仅限学生的主题额外声明 `"audience": "students"`，构建器会把它们排除在公开的 `/themes.json` 之外，只通过登录后的后端注册表下发。所有主题复用同一套构建流程和静态路由。[构建器](../deployment/build-theme-apps.mjs)

在个人主页或设置中用本应用的样式放一个「切换站点主题」链接，标记 `data-zvms-theme-picker`。同源构建会在原地打开选择器。独立预览站的链接可指向同源主题站中对应应用的入口，并附上 `?choose-theme`。主题选择与切换仅在登录后开放，未登录时只展示默认主题、不弹首次引导，也不能通过公开的 `/themes.json` 切换；首次引导按主题记在当前浏览器中，选择或跳过后可从个人页重新打开。

## 3. 同步后端注册表

在 `services/theme_registry.py` 的 `THEMES` 元组加入对应的 `Theme(...)`。`id`、`label`、`description`、`status` 和条目顺序须与清单一致。注册表负责校验账号的默认主题，并提供管理员统计所需的主题目录。已有 `USERS.THEME` 字段可容纳新主题 ID。仅限学生访问的主题额外设置 `students_only=True`：`GET /themes` 会按当前账号角色过滤，`PUT /themes/me` 会拒绝非学生，历史偏好也会在角色变化后回落到默认主题。[后端主题注册表](../zvp5-backend-python/services/theme_registry.py)

## 4. 校验并发布

从仓库根目录执行轻量校验：

```bash
node zvp5/deployment/build-theme-apps.mjs --validate
(cd zvp5/zvp5-backend-python && .venv/bin/python -m pytest -q tests/test_theme_manifest.py)
```

先推送子应用分支并合入 `main`，随生产发布一起上线。发布后检查 `/themes.json` 中的新条目，打开 `/themes/<id>/` 和一条页面深链接。用新浏览器会话检查首次引导、跳过和刷新后的状态，再从主站个人资料页切入，从子应用个人页切回。

账号默认主题和管理台统计由主站后端提供。验收这两项时，确认该后端已部署新的注册表，并已应用现有主题功能所需的 V055 迁移。
