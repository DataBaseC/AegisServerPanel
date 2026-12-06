/* 轮询总线的最小行为测试（node 直跑，不引入测试框架）。
 *
 * 覆盖三件"注释里写了但很容易悄悄失效"的事：
 *   - 失败退避：连续失败后要跳过若干轮，而不是继续按原节奏打接口；
 *   - 单飞：上一轮没回来时，下一个 tick 直接跳过；
 *   - 清理：clearInterval 后 Map 不残留（否则切视图就泄漏）。
 *
 * 用假的 setInterval/clearInterval/document 驱动，不依赖浏览器。
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const timers = new Map();
let nextId = 1;
const listeners = {};

const sandbox = {
  console,
  Promise,
  Date,
  Math,
  Map,
  document: {
    hidden: false,
    addEventListener(name, fn) { listeners[name] = fn; },
  },
  setInterval(fn, ms) { const id = nextId++; timers.set(id, { fn, ms }); return id; },
  clearInterval(id) { timers.delete(id); },
};
sandbox.window = sandbox;
vm.createContext(sandbox);

const src = fs.readFileSync(path.join(__dirname, '../../static/core/live.js'), 'utf8');
vm.runInContext(src, sandbox);
const live = sandbox.SPLive;

const tick = () => new Promise((resolve) => setImmediate(resolve));
// live.js 返回的是自己的高位编号（不是原生 timer id），所以按"最后注册的 timer"取
const lastTimer = () => timers.get([...timers.keys()].pop());

function assert(cond, message) {
  if (!cond) { console.error('FAIL: ' + message); process.exit(1); }
}

(async () => {
  // 1. 返回值是"高位"数值 id：与浏览器原生 timer id（小整数）不会撞车
  let calls = 0;
  const id = live.every(2000, async () => { calls += 1; });
  assert(typeof id === 'number' && id >= 1e9, 'every 应返回高位数值 id');

  // 2. 正常 tick 会执行
  const entry = lastTimer();
  assert(entry, '应注册一个 setInterval');
  entry.fn();
  await tick();
  assert(calls === 1, '正常 tick 应执行一次');

  // 3. 单飞：上一轮未完成时跳过
  let slowCalls = 0;
  const slowId = live.every(1000, () => new Promise((resolve) => {
    slowCalls += 1;
    setTimeout(resolve, 20);
  }));
  const slowEntry = lastTimer();
  slowEntry.fn();
  await tick();
  slowEntry.fn();   // 上一轮还挂着
  await tick();
  assert(slowCalls === 1, '单飞失败：慢请求期间又发了一次');
  await new Promise((r) => setTimeout(r, 30));

  // 4. 失败退避：连续失败后 skipUntil 被推后
  let boomCalls = 0;
  const boomId = live.every(200, async () => { boomCalls += 1; throw new Error('boom'); });
  const boomEntry = lastTimer();
  boomEntry.fn(); await tick();
  boomEntry.fn(); await tick();
  boomEntry.fn(); await tick();
  const state = live.stateOf(boomId);
  assert(state.failures >= 2, '失败计数没有累加：' + JSON.stringify(state));
  const before = boomCalls;
  boomEntry.fn();  // 处于退避窗口内，应被跳过
  await tick();
  assert(boomCalls === before, '退避窗口内仍在发请求');

  // 5. clearInterval 清理 Map
  const sizeBefore = live.size();
  sandbox.clearInterval(id);
  assert(live.size() === sizeBefore - 1, 'clearInterval 后 Map 没有减少');
  assert(!live.stateOf(id), 'clearInterval 后状态仍残留');

  // 6. 后台标签不请求
  sandbox.document.hidden = true;
  const hiddenBefore = boomCalls;
  const hid = live.every(100, async () => { boomCalls += 1; });
  lastTimer().fn();
  await tick();
  assert(boomCalls === hiddenBefore, '后台标签仍在轮询');

  console.log('live.test.js: all assertions passed');
  process.exit(0);
})().catch((err) => {
  console.error('FAIL: ' + err.stack);
  process.exit(1);
});
