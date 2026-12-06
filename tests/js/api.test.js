/* API 客户端的行为测试（node 直跑，假 fetch，不碰浏览器）。
 *
 * 覆盖四条最容易"改着改着就没了"的约定：
 *   - 401 触发跳登录并抛 status=401；
 *   - 连续两次网络失败才提示断网，成功一次即恢复；
 *   - 超时（AbortError）给可操作文案，而不是"无法连接服务器"；
 *   - 高危操作先取确认令牌，再带 X-Confirm-Token 发请求。
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

function assert(cond, message) {
  if (!cond) { console.error('FAIL: ' + message); process.exit(1); }
}

const sandbox = {
  console, Promise, JSON, Object, Math, Error,
  AbortController, setTimeout, clearTimeout,
};
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(
  fs.readFileSync(path.join(__dirname, '../../static/core/api.js'), 'utf8'),
  sandbox,
);
const SPApi = sandbox.SPApi;

let calls = [];
let scenario = 'ok';
let unauthorized = 0;
let networkStates = [];

sandbox.fetch = async (url, options) => {
  calls.push({ url, options });
  if (scenario === 'abort') {
    const err = new Error('aborted');
    err.name = 'AbortError';
    throw err;
  }
  if (scenario === 'offline') throw new Error('connect ECONNREFUSED');
  if (scenario === '401') return { status: 401, ok: false, text: async () => '' };
  if (url === '/api/panel/confirm') {
    return { status: 200, ok: true, text: async () => JSON.stringify({ token: 'tok-1' }) };
  }
  if (scenario === 'detail') {
    return { status: 400, ok: false, text: async () => JSON.stringify({ detail: '参数不对' }) };
  }
  return { status: 200, ok: true, text: async () => JSON.stringify({ hello: 'world' }) };
};

const client = SPApi.create({
  onUnauthorized: () => { unauthorized += 1; },
  onNetworkChange: (offline) => { networkStates.push(offline); },
});
const api = client.api;

(async () => {
  // 1. 正常请求
  const data = await api.get('/api/x');
  assert(data.hello === 'world', '正常请求应返回解析后的 JSON');
  assert(calls[0].options.credentials === 'same-origin', '应带 same-origin 凭据');

  // 2. 401 → 跳登录 + status 401
  scenario = '401';
  let err401 = null;
  try { await api.get('/api/y'); } catch (err) { err401 = err; }
  assert(err401 && err401.status === 401, '401 应抛 ApiError(status=401)');
  assert(unauthorized === 1, '401 应触发 onUnauthorized');

  // 3. 网络失败：第一次不报断网，第二次报；成功即恢复
  scenario = 'offline';
  networkStates = [];
  for (let i = 0; i < 2; i += 1) {
    try { await api.get('/api/z'); } catch (err) { /* 预期 */ }
  }
  assert(networkStates.includes(true), '连续失败应提示断网');
  scenario = 'ok';
  await api.get('/api/ok');
  assert(networkStates[networkStates.length - 1] === false, '成功后应恢复横幅');

  // 4. 超时文案
  scenario = 'abort';
  let errTimeout = null;
  try { await api.get('/api/slow', 1000); } catch (err) { errTimeout = err; }
  assert(errTimeout && /超时/.test(errTimeout.message), '超时应给可操作文案：'
    + (errTimeout && errTimeout.message));

  // 5. 后端 detail 透传
  scenario = 'detail';
  let errDetail = null;
  try { await api.post('/api/bad', {}); } catch (err) { errDetail = err; }
  assert(errDetail && errDetail.message === '参数不对', '应透传后端 detail');

  // 6. 确认令牌：先取 token 再带 header
  scenario = 'ok';
  calls = [];
  await api.delConfirmed('/api/system/power', 'power');
  assert(calls.length === 2, '应先取确认令牌再发请求');
  assert(calls[0].url === '/api/panel/confirm', '第一个请求应申请令牌');
  assert(calls[1].options.headers['X-Confirm-Token'] === 'tok-1',
    '正式请求应带 X-Confirm-Token');

  // 7. 同一 GET 并发只发一次（切视图 + 轮询撞车）
  scenario = 'ok';
  calls = [];
  const [a, b] = await Promise.all([api.get('/api/dup'), api.get('/api/dup')]);
  assert(calls.length === 1, '同一 GET 并发应合并为一次请求，实际 ' + calls.length);
  assert(a && b && a.hello === 'world', '两次调用应拿到同一份结果');

  // 8. 不同 URL / POST 不做合并
  calls = [];
  await Promise.all([api.get('/api/x1'), api.get('/api/x2'), api.post('/api/x1', {})]);
  assert(calls.length === 3, '不同 URL 与 POST 不应被合并');

  console.log('api.test.js: all assertions passed');
  process.exit(0);
})().catch((err) => {
  console.error('FAIL: ' + err.stack);
  process.exit(1);
});
