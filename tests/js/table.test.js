/* 键控表格的行为测试（node + 最小假 DOM，不依赖浏览器）。
 *
 * 守住的关键点：**第二次 update 必须复用 <tr>**。一旦有人改回
 * `tbody.innerHTML = ...`，这里立刻变红——那正是"进程表每 4 秒闪一下"的根因。
 */
const fs = require('fs');
const path = require('path');
const vm = require('vm');

function makeNode(tag) {
  const node = {
    tagName: tag,
    children: [],
    dataset: {},
    className: '',
    textContent: '',
    _html: '',
    parent: null,
    listeners: {},
    moves: 0,   // insertBefore 次数：用来断言"顺序不变时零移动"
    appendChild(child) {
      if (child.parent) child.remove();
      child.parent = node;
      node.children.push(child);
      return child;
    },
    insertBefore(child, ref) {
      if (child.parent) child.remove();
      child.parent = node;
      node.moves += 1;
      if (!ref) {
        node.children.push(child);
        return child;
      }
      const index = node.children.indexOf(ref);
      node.children.splice(index < 0 ? node.children.length : index, 0, child);
      return child;
    },
    get firstChild() {
      return node.children[0] || null;
    },
    get nextSibling() {
      if (!node.parent) return null;
      const index = node.parent.children.indexOf(node);
      return node.parent.children[index + 1] || null;
    },
    remove() {
      if (!node.parent) return;
      const index = node.parent.children.indexOf(node);
      if (index >= 0) node.parent.children.splice(index, 1);
      node.parent = null;
    },
    addEventListener(name, fn) { node.listeners[name] = fn; },
  };
  Object.defineProperty(node, 'innerHTML', {
    get() { return node._html; },
    set(value) {
      node._html = value;
      node.children = [];   // 与真实 DOM 一致：赋值即替换全部子节点
    },
  });
  return node;
}

const sandbox = { console, String, Set, Map, Array, Object };
sandbox.document = { createElement: makeNode };
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(
  fs.readFileSync(path.join(__dirname, '../../static/core/table.js'), 'utf8'),
  sandbox,
);
const SPTable = sandbox.SPTable;

function assert(cond, message) {
  if (!cond) { console.error('FAIL: ' + message); process.exit(1); }
}

const actions = [];
const sorts = [];
const host = makeNode('div');
const table = SPTable.mount(host, {
  keyOf: (row) => row.id,
  empty: '没有数据',
  columns: [
    { label: 'ID', sortKey: 'id', cellClass: 'num', render: (row) => row.id },
    { label: '值', render: (row) => row.v, hideSm: true },
  ],
  onAction: (key, act) => actions.push([key, act]),
  onSort: (sort) => sorts.push(sort),
});

// 1. 首次渲染：表 + 表头 + 两行
table.update([{ id: 1, v: 'a' }, { id: 2, v: 'b' }]);
assert(host.children.length === 1, '应只挂一个 table');
const el = host.children[0];
assert(el.tagName === 'table', 'tag 应为 table');
const tbody = el.children[1];
assert(el.children[0].children[0].children.length === 2, '表头应有两列');
assert(tbody.children.length === 2, '应有两行');
const row1 = tbody.children[0];
assert(row1.children[0].className === 'num', 'cellClass 应生效');

// 2. 复用：同样的 key 不重建 <tr>，只更新变化的单元格
table.update([{ id: 1, v: 'a' }, { id: 2, v: 'c' }]);
assert(tbody.children[0] === row1, '同一 pid 的 <tr> 必须复用（不是整表重建）');
assert(row1.children[1].innerHTML === 'a', '未变化的值保持');
assert(tbody.children[1].children[1].innerHTML === 'c', '变化的值应更新');

// 2b. 顺序未变时不应有任何 DOM 移动（键控的意义所在；2.1 审计发现过
//     "无脑 appendChild 重排"的性能回归：200 行 = 200 次节点摘挂）
const movesBefore = tbody.moves;
table.update([{ id: 1, v: 'a' }, { id: 2, v: 'c' }]);
assert(tbody.moves === movesBefore,
  '顺序未变时不应移动行（实际移动了 ' + (tbody.moves - movesBefore) + ' 次）');

// 3. 新增 / 删除
table.update([{ id: 2, v: 'c' }, { id: 3, v: 'd' }]);
assert(tbody.children.length === 2, '增删后行数应为 2');
assert(tbody.children[0].dataset.key === '2', '顺序应按 rows 走');
assert(row1.parent === null, '被移除的行应脱离 DOM');

// 3b. 顺序变化时应正确重排
const movesReorder = tbody.moves;
table.update([{ id: 3, v: 'd' }, { id: 2, v: 'c' }]);
assert(tbody.children[0].dataset.key === '3', '应按新顺序排列');
assert(tbody.moves > movesReorder, '顺序变化时应发生移动');

// 4. 空态
table.update([]);
assert(host.innerHTML.indexOf('没有数据') >= 0, '空数据应显示 empty 文案');
assert(host.children.length === 0, '空态应清掉 table');

// 5. 事件委托：动作带上行的 key
table.update([{ id: 7, v: 'x' }]);
const tbody2 = host.children[0].children[1];
const target = {
  closest: (sel) => (sel === '[data-act]' ? { dataset: { act: 'kill' } } : tbody2.children[0]),
};
tbody2.listeners.click({ target });
assert(actions.length === 1 && actions[0][0] === '7' && actions[0][1] === 'kill',
  '动作应带正确的 key 与动作名：' + JSON.stringify(actions));

// 6. 表头排序
const thead = host.children[0].children[0];
thead.listeners.click({
  target: { closest: (sel) => (sel === '[data-sort]' ? thead.children[0].children[0] : null) },
});
assert(sorts[0] === 'id', '表头点击应回调 sortKey：' + JSON.stringify(sorts));

// 7. 窄屏次要列：th 与 td 都要带 col-hide-sm（否则隐藏列会错位）
const headTh = host.children[0].children[0].children[0].children[1];
assert(headTh.className.split(' ').indexOf('col-hide-sm') >= 0, 'hideSm 列的表头应带 col-hide-sm');
const firstTd = tbody2.children[0].children[1];
assert(firstTd.className.split(' ').indexOf('col-hide-sm') >= 0, 'hideSm 列的单元格应带 col-hide-sm');
const firstTd0 = tbody2.children[0].children[0];
assert(firstTd0.className.indexOf('col-hide-sm') < 0, '非 hideSm 列不应被加类');

console.log('table.test.js: all assertions passed');
process.exit(0);
