/* 键控表格（2.1 前端分层）
 *
 * 解决的是"自动刷新把整张表拆了重建"：进程 200 行 × 10 列，每 4-6 秒
 * `innerHTML = ...` 一次，等于每轮销毁重建 2000 个节点——低端设备上能明显
 * 看到闪烁，行内的悬浮/选中状态、横向滚动位置也会丢。
 *
 * 这里按业务主键（进程用 pid）复用 <tr>，只更新**内容真的变了**的单元格，
 * 行的增删与顺序变化单独处理。对外只有两个入口：
 *
 *   const table = SPTable.mount(host, { columns, keyOf, onAction, onSort, empty });
 *   table.update(rows);
 *
 * 约束：保持零构建、不引入虚拟滚动（200 行以内 DOM 复用已经够快；
 * 真要上千行再谈窗口化，那是另一个复杂度层级）。
 */
(function (global) {
  'use strict';

  function mount(host, opts) {
    let table = null;
    let tbody = null;
    let thead = null;
    const rowsByKey = new Map();

    function ensure() {
      if (table) return;
      host.innerHTML = '';
      table = document.createElement('table');
      table.className = 'data';
      thead = document.createElement('thead');
      const headRow = document.createElement('tr');
      opts.columns.forEach((col) => {
        const th = document.createElement('th');
        const classes = [];
        if (col.cls) classes.push(col.cls);
        if (col.sortKey) classes.push('sortable');
        // hideSm：窄屏（手机）隐藏的次要列。进程表 10 列在 375px 屏上，
        // 用户得左右拖才能摸到"结束"按钮——让次要列让位比横向滚动更好用。
        if (col.hideSm) classes.push('col-hide-sm');
        if (classes.length) th.className = classes.join(' ');
        if (col.sortKey) th.dataset.sort = col.sortKey;
        th.textContent = col.label || '';
        headRow.appendChild(th);
      });
      thead.appendChild(headRow);
      tbody = document.createElement('tbody');
      table.appendChild(thead);
      table.appendChild(tbody);
      host.appendChild(table);

      tbody.addEventListener('click', (event) => {
        const button = event.target.closest('[data-act]');
        if (!button || !opts.onAction) return;
        const row = event.target.closest('tr');
        if (!row) return;
        opts.onAction(row.dataset.key, button.dataset.act);
      });
      if (opts.onSort) {
        thead.addEventListener('click', (event) => {
          const th = event.target.closest('[data-sort]');
          if (th) opts.onSort(th.dataset.sort);
        });
      }
    }

    function update(rows) {
      if (!rows || !rows.length) {
        table = null;
        tbody = null;
        thead = null;
        rowsByKey.clear();
        host.innerHTML = '<div class="empty">' + (opts.empty || '没有数据') + '</div>';
        return;
      }
      ensure();
      const seen = new Set();
      let reference = tbody.firstChild; // 期望的"当前应在此位置"的节点
      rows.forEach((row) => {
        const key = String(opts.keyOf(row));
        seen.add(key);
        let tr = rowsByKey.get(key);
        if (!tr) {
          tr = document.createElement('tr');
          tr.dataset.key = key;
          opts.columns.forEach((col) => {
            const td = document.createElement('td');
            const cellClasses = [];
            if (col.cellClass) cellClasses.push(col.cellClass);
            if (col.hideSm) cellClasses.push('col-hide-sm');
            if (cellClasses.length) td.className = cellClasses.join(' ');
            tr.appendChild(td);
          });
          rowsByKey.set(key, tr);
        }
        opts.columns.forEach((col, index) => {
          const cell = tr.children[index];
          const html = String(col.render(row));
          // 只写变化的单元格：CPU/内存每轮都变，PID/名称/时间基本不变
          if (cell.__html !== html) {
            cell.innerHTML = html;
            cell.__html = html;
          }
        });
        // 只在位置不对时移动。不能用 appendChild 无脑重排：那会把每个节点
        // 先摘下来再插回去，200 行 = 200 次 DOM 变更，键控就白做了
        // （2.1 审计发现的性能回归）。
        if (tr === reference) {
          reference = reference.nextSibling;
        } else {
          tbody.insertBefore(tr, reference);
        }
      });
      for (const [key, tr] of rowsByKey) {
        if (!seen.has(key)) {
          tr.remove();
          rowsByKey.delete(key);
        }
      }
    }

    function destroy() {
      host.innerHTML = '';
      rowsByKey.clear();
      table = null;
      tbody = null;
      thead = null;
    }

    return { update, destroy, size: () => rowsByKey.size };
  }

  global.SPTable = { mount };
})(window);
