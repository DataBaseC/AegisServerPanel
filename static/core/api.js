/* API 客户端（2.1 前端分层）
 *
 * 从 app.js 抽出来的原因：它是"所有数据进出的唯一通道"，但混在 6300 行里，
 * 超时、错误语义、401 跳转、断网横幅四条逻辑只能靠人记住——新增一个裸 fetch
 * 就绕过去了（2.1 审查就找到两处）。抽出来之后：
 *
 *   - 统一入口：视图只能用 api.*，不再各写 fetch；
 *   - 可测试：不依赖浏览器，node 里假 fetch 就能覆盖 401 / 超时 / 断网；
 *   - UI 解耦：跳登录与横幅由调用方注入，模块本身不碰 DOM。
 *
 * 保持零构建：浏览器直接加载，挂到 window.SPApi。
 */
(function (global) {
  'use strict';

  class ApiError extends Error {
    constructor(message, status) {
      super(message);
      this.status = status;
    }
  }

  function create(hooks) {
    const onUnauthorized = (hooks && hooks.onUnauthorized) || function () {};
    const onNetworkChange = (hooks && hooks.onNetworkChange) || function () {};
    let netFailures = 0; // 连续失败计数：达到阈值通知"断网"，成功即归零

    /**
     * 发一个请求。
     * @param {string} method
     * @param {string} url
     * @param {*} payload 普通对象（JSON）或 FormData（isForm=true）
     * @param {boolean} isForm
     * @param {number} timeoutMs
     * @param {object|null} extraHeaders
     */
    async function request(method, url, payload, isForm = false, timeoutMs = 120000,
                           extraHeaders = null) {
      const options = { method, headers: {}, credentials: 'same-origin' };
      if (extraHeaders) Object.assign(options.headers, extraHeaders);
      if (payload !== undefined && payload !== null) {
        if (isForm) {
          options.body = payload;
        } else {
          options.headers['Content-Type'] = 'application/json';
          options.body = JSON.stringify(payload);
        }
      }
      // 超时兜底：后端挂死 / 网络半死时请求不再永远悬着，界面不会永久卡在「加载中」
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), timeoutMs);
      options.signal = controller.signal;
      let response;
      try {
        response = await fetch(url, options);
      } catch (err) {
        netFailures += 1;
        if (netFailures >= 2) onNetworkChange(true);
        throw new ApiError(
          err && err.name === 'AbortError'
            ? `请求超时（${Math.round(timeoutMs / 1000)}s），请稍后重试`
            : '无法连接服务器',
          0,
        );
      } finally {
        clearTimeout(timer);
      }
      netFailures = 0;
      onNetworkChange(false);
      if (response.status === 401) {
        onUnauthorized();
        throw new ApiError('登录已过期，请重新登录', 401);
      }
      let data = null;
      const text = await response.text();
      if (text) {
        try {
          data = JSON.parse(text);
        } catch (err) {
          data = { detail: text };
        }
      }
      if (!response.ok) {
        throw new ApiError((data && data.detail) || `请求失败 (${response.status})`,
                           response.status);
      }
      return data;
    }

    // 同一 GET 的并发请求合并（2.1 迭代 D）：切视图时 render 拉一次、轮询总线
    // 同时也在拉同一个接口，两个请求会同时打出去。这里按 "GET url" 复用同一个
    // Promise —— 只有 GET（只读、结果可共享），POST/DELETE 绝不合并。
    const inflight = new Map();

    function get(url, timeoutMs) {
      const key = 'GET ' + url;
      const running = inflight.get(key);
      if (running) return running;
      const promise = request('GET', url, undefined, false, timeoutMs || 120000)
        .finally(() => { inflight.delete(key); });
      inflight.set(key, promise);
      return promise;
    }

    /** 高危操作的服务端确认令牌（2.0）：2 分钟有效、绑定动作。 */
    async function confirmToken(action) {
      const res = await request('POST', '/api/panel/confirm', { action });
      return res.token;
    }

    const api = {
      get: (url, timeoutMs) => get(url, timeoutMs),
      post: (url, body, timeoutMs) => request('POST', url, body, false, timeoutMs || 120000),
      put: (url, body, timeoutMs) => request('PUT', url, body, false, timeoutMs || 120000),
      del: (url, timeoutMs) => request('DELETE', url, undefined, false, timeoutMs || 120000),
      // 需要请求体的 DELETE（如删除某一行 SSH 公钥）
      delBody: (url, body, timeoutMs) => request('DELETE', url, body, false, timeoutMs || 120000),
      upload: (url, formData, timeoutMs) => request('POST', url, formData, true, timeoutMs || 600000),
      postConfirmed: async (url, body, action, timeoutMs) =>
        request('POST', url, body, false, timeoutMs || 120000,
                { 'X-Confirm-Token': await confirmToken(action) }),
      delConfirmed: async (url, action, timeoutMs) =>
        request('DELETE', url, undefined, false, timeoutMs || 120000,
                { 'X-Confirm-Token': await confirmToken(action) }),
      uploadConfirmed: async (url, formData, action, timeoutMs) =>
        request('POST', url, formData, true, timeoutMs || 600000,
                { 'X-Confirm-Token': await confirmToken(action) }),
    };

    return { request, api, confirmToken, ApiError };
  }

  global.SPApi = { create, ApiError };
})(window);
