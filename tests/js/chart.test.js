/* 历史曲线点数（Chart.load）的行为测试：node + 最小假 canvas，不依赖浏览器。
 *
 * 守住的坑：Chart 的 capacity 默认 60（实时图滑动窗口）。历史曲线如果沿用
 * 它做 slice(-60)，选「30 天」只会画最后 60 个点（约 2.5 天），x 轴右对齐
 * 铺满整屏，肉眼完全看不出被截断——功能等于没有。
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const ROOT = path.resolve(__dirname, '..', '..');
const src = fs.readFileSync(path.join(ROOT, 'static', 'app.js'), 'utf8');
const start = src.indexOf('class Chart {');
const end = src.indexOf('/* ============================ 实时指标总线');
if (start < 0 || end < 0) throw new Error('没能定位 Chart 类源码');
const code = src.slice(start, end);

function makeCanvas() {
  const ops = { lineTo: 0, moveTo: 0, arc: 0, stroke: 0, fill: 0, clearRect: 0, fillText: 0 };
  const ctx = new Proxy({}, {
    get(_t, prop) {
      if (prop === 'createLinearGradient') {
        return () => ({ addColorStop() {} });
      }
      if (prop in ops) return () => { ops[prop] += 1; };
      return () => {};
    },
    set() { return true; },
  });
  return {
    ops,
    style: {},
    clientWidth: 300,
    width: 0,
    height: 0,
    getContext: () => ctx,
  };
}

const context = vm.createContext({
  window: { devicePixelRatio: 1, addEventListener() {}, ResizeObserver: null },
  document: { hidden: false },
  S: (v) => String(v),
  console,
});
vm.runInContext(`${code}\nthis.__Chart = Chart;`, context);
const Chart = context.__Chart;

function points(n) {
  const out = [];
  for (let i = 0; i < n; i += 1) out.push({ cpu: i % 100 });
  return out;
}

function assert(ok, msg) {
  if (!ok) { console.error(`FAIL  ${msg}`); process.exit(1); }
  console.log(`PASS  ${msg}`);
}

// 1) 30 天：721 个点必须全部保留，且全部被画出来
const canvas = makeCanvas();
const chart = new Chart(canvas, { max: 100 });
chart.load(points(721), (p) => [p.cpu]);
assert(chart.data.length === 721, `30d 加载 721 点后 data 应为 721，实际 ${chart.data.length}`);
assert(chart.capacity === 721, `capacity 应自适应为 721，实际 ${chart.capacity}`);
assert(canvas.ops.lineTo >= 720, `应逐点连线（≥720 次 lineTo），实际 ${canvas.ops.lineTo}`);

// 2) 1 天：1441 点
chart.load(points(1441), (p) => [p.cpu]);
assert(chart.capacity === 1441 && chart.data.length === 1441, '切到 1d 后应保留全部 1441 点');

// 3) 切回 1 小时：361 点且铺满整宽（capacity 跟着收缩，不能停留在 1441）
const canvas2 = makeCanvas();
const chart2 = new Chart(canvas2, { max: 100 });
chart2.load(points(1441), (p) => [p.cpu]);
chart2.load(points(361), (p) => [p.cpu]);
assert(chart2.capacity === 361, `切回 1h 后 capacity 应收敛到 361，实际 ${chart2.capacity}`);

// 4) 实时图（push）仍是 60 点滑动窗口，不受 load 影响
const live = new Chart(makeCanvas(), { capacity: 60 });
for (let i = 0; i < 100; i += 1) live.push([i]);
assert(live.data.length === 60, `push 100 次后应保留 60 点，实际 ${live.data.length}`);

console.log('chart.test.js: all assertions passed');
