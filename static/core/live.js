/* 轮询总线（2.1 前端迭代 B-1）
 *
 * 为什么单独一层：原来每个视图各自 `setInterval`，虽然有 `document.hidden`
 * 门控，但缺三件事——
 *   1. 失败退避：后端挂了（或重启中）仍按 2 秒节奏猛冲，8 个图表一起打；
 *   2. 单飞：慢请求还没回来，下一个周期又发一个，越慢越堵；
 *   3. 回前台补拉：切回来要等下一个周期才更新，用户看到的是旧数据。
 *
 * 接口刻意与 setInterval 对齐（返回数值 id、clearInterval 可清理），
 * 所以视图侧一行都不用改——迁移成本为零，回滚也只需删掉这个文件。
 */
(function (global) {
  'use strict';

  var pollers = new Map();
  // 从 10 亿起编号：浏览器原生 setInterval 的 timer id 是小整数，两者混用会让
  // clearInterval 的钩子误判（曾把总线的轮询当成原生 timer 清掉）。
  var seq = 1000000000;
  var nativeClearInterval = global.clearInterval.bind(global);

  // 失败几次后额外跳过多久：2s → 4s → 8s → 16s → 30s 封顶
  function backoffMs(failures, base) {
    if (failures < 2) return 0; // 偶发一次失败不降频，避免抖动
    var seconds = Math.min(30, Math.pow(2, Math.min(failures - 1, 5)));
    return Math.max(0, seconds * 1000 - base);
  }

  function every(ms, fn) {
    var id = ++seq;
    var state = {
      id: id,
      base: ms,
      failures: 0,
      running: false,
      skipUntil: 0,
      fn: fn,
      timer: null,
    };
    state.timer = global.setInterval(function () {
      if (document.hidden) return;          // 后台标签零请求（沿用 2.0 的约定）
      if (state.running) return;            // 单飞：上一轮没回来就跳过本轮
      if (Date.now() < state.skipUntil) return; // 失败退避中
      state.running = true;
      Promise.resolve()
        .then(function () { return state.fn(); })
        .then(function () { state.failures = 0; })
        .catch(function () {
          state.failures += 1;
          state.skipUntil = Date.now() + backoffMs(state.failures, state.base);
        })
        .then(function () { state.running = false; });
    }, ms);
    // 立即触发一次？不：调用点自己会先 load 一轮再开定时器（保持原语义）
    pollers.set(id, state);
    return id;
  }

  // 钩住 clearInterval，保证 Map 不会随切换视图无限增长。
  // 传进来的若是真实 timer id（非总线创建），走原逻辑。
  global.clearInterval = function (id) {
    var state = pollers.get(id);
    if (state) {
      nativeClearInterval(state.timer);
      pollers.delete(id);
      return;
    }
    nativeClearInterval(id);
  };

  function resumeNow() {
    // 回到前台立刻补一轮：用户切回来看到的应该是现在，而不是十几秒前
    pollers.forEach(function (state) {
      state.skipUntil = 0;
      if (state.running) return;
      state.running = true;
      Promise.resolve()
        .then(function () { return state.fn(); })
        .then(function () { state.failures = 0; })
        .catch(function () {
          state.failures += 1;
          state.skipUntil = Date.now() + backoffMs(state.failures, state.base);
        })
        .then(function () { state.running = false; });
    });
  }

  document.addEventListener('visibilitychange', function () {
    if (!document.hidden) resumeNow();
  });

  global.SPLive = {
    every: every,
    resume: resumeNow,
    /** 调试/测试用：当前活跃的轮询数量 */
    size: function () { return pollers.size; },
    /** 调试/测试用：某个轮询的退避状态 */
    stateOf: function (id) {
      var s = pollers.get(id);
      return s ? { base: s.base, failures: s.failures, running: s.running } : null;
    },
  };
})(window);
