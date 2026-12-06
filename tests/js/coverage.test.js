/* 历史覆盖范围提示（historyCoverage）的行为测试。
 *
 * 守住的坑：按钮写「30 天」，库里其实只有升级后的 3 天——
 * 曲线右对齐铺满整屏，用户看不出这件事，会当成完整 30 天趋势来读。
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const ROOT = path.resolve(__dirname, '..', '..');
const src = fs.readFileSync(path.join(ROOT, 'static', 'app.js'), 'utf8');
const start = src.indexOf('const HIST_WINDOW_SECONDS');
const end = src.indexOf('class Chart {');
if (start < 0 || end < 0 || end <= start) throw new Error('没能定位 historyCoverage 源码');
const code = src.slice(start, end);

const context = vm.createContext({ console });
vm.runInContext(`${code}\nthis.__cov = historyCoverage; this.__win = HIST_WINDOW_SECONDS;`, context);
const coverage = context.__cov;
const WINDOW = context.__win;

function assert(ok, msg) {
  if (!ok) { console.error(`FAIL  ${msg}`); process.exit(1); }
  console.log(`PASS  ${msg}`);
}

function series(spanSec, endSec) {
  const end = endSec || Math.floor(Date.now() / 1000);
  const out = [];
  for (let i = 0; i <= 10; i += 1) out.push({ time: end - Math.round((spanSec * (10 - i)) / 10) });
  return out;
}

// 窗口常量的口径必须和后端 RANGES 一致
assert(WINDOW['1h'] === 3600 && WINDOW['1d'] === 86400, '1h/1d 窗口秒数');
assert(WINDOW['30d'] === 30 * 86400 && WINDOW['365d'] === 365 * 86400, '30d/365d 窗口秒数');

// 1) 30 天窗口只有 3 天数据 → 明确说"仅 3 天"
const short30 = coverage(series(3 * 86400), '30d');
assert(short30.short === true, '30 天窗口下 3 天数据应判定为覆盖不足');
assert(/仅 3 天/.test(short30.text), `提示应写"仅 3 天"，实际：${short30.text}`);

// 2) 30 天窗口有 29 天数据 → 不算短
const full30 = coverage(series(29 * 86400), '30d');
assert(full30.short === false, '29 天数据不应判为覆盖不足');

// 3) 1 小时窗口只有 20 分钟 → 用分钟表述
const short1h = coverage(series(20 * 60), '1h');
assert(short1h.short === true && /仅 20 分钟/.test(short1h.text), `实际：${short1h.text}`);

// 4) 边界：恰好 80% 不算短
const edge = coverage(series(Math.round(86400 * 0.8)), '1d');
assert(edge.short === false, '恰好 80% 覆盖不应提示"仅"');

// 5) 空数据/单点：不给文案（由调用方显示"暂无历史数据"）
assert(coverage([], '1h').text === '', '空数组应返回空文案');
assert(coverage([{ time: 1 }], '1h').text === '', '单点应返回空文案');

// 6) 完整覆盖时也给绝对起止时间（MM-DD HH:mm）
const pts = series(3600, 1796490000);
const text = coverage(pts, '1h').text;
assert(/\d{2}-\d{2} \d{2}:\d{2} → \d{2}-\d{2} \d{2}:\d{2}/.test(text), `应含起止时间，实际：${text}`);

console.log('coverage.test.js: all assertions passed');
