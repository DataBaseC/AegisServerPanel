# 前端分层（static/core）

约束：**保持零构建**。不用 npm / 打包器 / 框架，浏览器直接加载源码。这一条是
项目的立身之本（克隆即可运行、离线可打开），任何"为了工程化"而引入构建链的
方案都不采用。

## 现状

`static/app.js` 是 6300+ 行的单文件，职责混在一起：DOM 工具、API 封装、视图、
弹窗、图表、路由。继续往里堆功能会让改动成本指数上升，但一次性重写风险同样高。
所以采用**渐进式分层**：新能力放进 `core/`，旧代码在原地调用，按视图逐步迁移。

```
static/core/
  live.js    轮询总线：可见性门控 + 失败退避 + 单飞 + 回前台补拉（已落地）
```

`index.html` 按顺序加载：

```html
<script src="/static/core/live.js"></script>
<script src="/static/app.js"></script>
```

`app.js` 内的 `every(ms, fn)` 转调 `SPLive.every`，返回值仍是 `setInterval`
兼容的数值 id —— 视图侧的 `clearInterval(timer)` 一行都不用改。

## 分层原则

1. **单向依赖**：`core/` 不依赖 `app.js`；`app.js` 可以依赖 `core/`。
   （现在 live.js 完全独立，只碰 window/document/setInterval。）
2. **接口与浏览器原生对齐**：能返回 `setInterval` 兼容 id 就不要发明新句柄，
   迁移成本为零，回滚只需删一个 `<script>`。
3. **可测试**：每个 core 模块都必须能在 node 里用假 DOM 驱动
   （见 `tests/js/live.test.js`），不依赖浏览器与网络。
4. **一次只迁一层**：先调度（live），再渲染（table），最后视图与标签。

## 后续迁移路线

| 模块 | 职责 | 收益 | 风险 |
|---|---|---|---|
| `core/api.js` | `request/ApiError/401/断网横幅/确认令牌` | 统一超时与错误语义 | 中（被 40+ 处调用） |
| `core/table.js` | 列定义 → keyed 更新 + 空/错态 + 行数窗口化 | 大表刷新不再整表重建 | 中高（各表结构差异大） |
| `core/ui.js` | toast / modal / confirm / 焦点陷阱 | 弹窗语义统一、可测 | 低 |
| `views/*.js` | 每个视图一个文件 | 单文件从 6300 行降到百行级 | 高（生命周期与全局状态耦合） |
| 真·标签驻留 | 容器移入 DocumentFragment 而非销毁 | 切标签不丢终端会话 | 高（要处理同 id 冲突） |

**顺序建议**：先 `api.js`（收益大、可测），再 `table.js`（挑进程表试点），
最后才是视图与标签。视图拆分在没有 e2e 测试之前不做——收益是"好看"，
风险是"点不动"。

## 已修的两个配套问题

- xterm 从首屏 `<script>` 改为**进终端视图时才加载**（`loadXterm()`），
  只看概览的用户不再为 300KB 付出解析时间；失败时有可操作提示。
- Service Worker 的离线兜底只对**导航请求**回落 index.html。之前对 script
  回落 HTML 会让浏览器报 `Unexpected token '<'`（懒加载后更容易撞上）；
  同时把 `core/live.js` 与 xterm 资源加进壳缓存。
