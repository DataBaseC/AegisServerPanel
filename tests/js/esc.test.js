/* esc() 的行为测试（2.1 迭代 F）。
 *
 * esc 是前端所有 innerHTML 渲染的安全基石：漏转义一个引号，文件名 / 进程名 /
 * 日志路径里的 `"><img onerror=...>` 就会变成可执行 HTML。这里把它锁住。
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const ROOT = path.resolve(__dirname, '..', '..');
const src = fs.readFileSync(path.join(ROOT, 'static', 'app.js'), 'utf8');
const start = src.indexOf('function esc(value)');
const end = src.indexOf('async function copyText(');
if (start < 0 || end < 0 || end <= start) throw new Error('没能定位 esc 源码');
const code = src.slice(start, end);

const context = vm.createContext({ S: String, console });
vm.runInContext(`${code}\nthis.__esc = esc;`, context);
const esc = context.__esc;

function assert(ok, msg) {
  if (!ok) { console.error(`FAIL  ${msg}`); process.exit(1); }
  console.log(`PASS  ${msg}`);
}

assert(esc('<script>alert(1)</script>') === '&lt;script&gt;alert(1)&lt;/script&gt;', '转义尖括号');
assert(esc('a & b') === 'a &amp; b', '转义 &');

const attr = esc('"><img src=x onerror=alert(1)>');
assert(!attr.includes('"') && !attr.includes('<') && !attr.includes('>'), `属性上下文必须无裸引号/尖括号：${attr}`);
assert(attr.startsWith('&quot;&gt;&lt;img'), `实际：${attr}`);

assert(esc("it's") === 'it&#39;s', '转义单引号（单引号属性）');
assert(esc(null) === '' && esc(undefined) === '', 'null/undefined 变空串（不能渲染成 "null"）');
assert(esc(0) === '0' && esc(false) === 'false', '数字与布尔按字面量输出');

// 已是实体文本时只转义 &（不重复解释），这是正确且安全的行为
assert(esc('&lt;b&gt;') === '&amp;lt;b&amp;gt;', '已转义文本再次转义只影响 &');

console.log('esc.test.js: all assertions passed');
