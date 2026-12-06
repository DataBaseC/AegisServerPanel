/* 顶栏渲染（renderTopbar）的行为测试：node + 极简假 DOM，不依赖浏览器。
 *
 * 守的是什么：这段每 2 秒跑一次。曾经每次 `innerHTML = ...` 重建 5 个节点，
 * 手机上有轻微闪烁、hover/焦点白丢。改成键控后必须保证：
 *   1. 结构只建一次（第二次不再写 innerHTML）；
 *   2. 值没变就不写 textContent；
 *   3. stale 用 .hidden class 切换（.badge 是 inline-flex，hidden 属性会被盖掉）。
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

function assert(cond, message) {
  if (!cond) { console.error('FAIL: ' + message); process.exit(1); }
}

const src = fs.readFileSync(path.join(__dirname, '../../static/app.js'), 'utf8');
const match = src.match(/\nfunction renderTopbar\(m\) \{[\s\S]*?\n\}/);
assert(match, '没能从 app.js 里抽出 renderTopbar');

// ---- 极简节点 ----
function node(extra) {
  const n = {
    tagName: 'SPAN', className: '', textContent: '', title: '', parentElement: null,
    classes: new Set(),
    querySelector() { return null; },
    querySelectorAll() { return []; },
    ...extra,
  };
  n.classList = {
    toggle: (cls, on) => { if (on) n.classes.add(cls); else n.classes.delete(cls); },
    contains: (cls) => n.classes.has(cls),
  };
  return n;
}

let innerHTMLSets = 0;
const staleNum = node({ textContent: '0' });
const cpuNum = node({ textContent: '0.0' });
const memNum = node({ textContent: '0' });
const loadNum = node({ textContent: '0.00' });
const procsNum = node({ textContent: '0' });
const memBadge = node({});
memNum.parentElement = memBadge;
const staleBadge = node({});
staleBadge.classes.add('hidden');
const nums = [staleNum, cpuNum, memNum, loadNum, procsNum];
const uptime = node({ textContent: '' });

let built = false;
const box = {
  get innerHTML() { return ''; },
  set innerHTML(_v) { innerHTMLSets += 1; built = true; },
  querySelector(sel) {
    if (!built) return null;
    if (sel === '[data-tb]') return {};
    if (sel === '[data-tb="stale"]') return staleBadge;
    return null;
  },
  querySelectorAll(sel) { return sel === 'b' ? nums : []; },
};

const sandbox = {
  console,
  Number, String,
  duration: (v) => `${v}s`,
  $: (sel) => (sel === '#topbar-stats' ? box : sel === '#footer-uptime' ? uptime : null),
};
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(match[0], sandbox);
const renderTopbar = sandbox.renderTopbar;
assert(typeof renderTopbar === 'function', 'renderTopbar 应挂到全局');

const metrics = (over) => Object.assign({
  cpu: 12.34, mem: { percent: 41 }, load: [0.5], processes: 99, uptime: 3600,
  stale: false, age: 0,
}, over);

// ---- 1. 首次建结构，第二次不再重建 ----
renderTopbar(metrics());
assert(innerHTMLSets === 1, '首次应建立结构，实际 innerHTML 写入 ' + innerHTMLSets);
assert(cpuNum.textContent === '12.3', 'CPU 应写 toFixed(1)：' + cpuNum.textContent);
assert(procsNum.textContent === '99', '进程数应写入');

// ---- 2. 数值变化时只改文字 ----
renderTopbar(metrics({ cpu: 12.4 }));
assert(innerHTMLSets === 1, '之后不应再写 innerHTML（键控），实际 ' + innerHTMLSets);
assert(cpuNum.textContent === '12.4', 'CPU 应更新：' + cpuNum.textContent);

// ---- 3. stale：用 class 切换 ----
renderTopbar(metrics({ stale: true, age: 42 }));
assert(!staleBadge.classList.contains('hidden'), 'stale 时应移除 hidden class');
assert(String(staleNum.textContent) === '42', 'stale 秒数应更新：' + staleNum.textContent);
assert(String(staleBadge.title).indexOf('42') >= 0, 'title 应含延迟秒数');

renderTopbar(metrics({ stale: false }));
assert(staleBadge.classList.contains('hidden'), '恢复后应重新加回 hidden class');

// ---- 4. 内存阈值换色 ----
renderTopbar(metrics({ mem: { percent: 90 } }));
assert(memBadge.className.indexOf('danger') >= 0, '内存 >85% 应标红：' + memBadge.className);
renderTopbar(metrics({ mem: { percent: 20 } }));
assert(memBadge.className.indexOf('ok') >= 0, '内存正常应为 ok：' + memBadge.className);

console.log('topbar.test.js: all assertions passed');
process.exit(0);
