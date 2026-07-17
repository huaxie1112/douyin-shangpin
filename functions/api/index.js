const cloudbase = require('@cloudbase/node-sdk');

const app = cloudbase.init({ env: cloudbase.SYMBOL_CURRENT_ENV });
const db = app.database();
const TASKS = 'douyin_scan_tasks';
const RESULTS = 'douyin_scan_results';

function now() {
  return new Date().toISOString();
}

function json(statusCode, payload) {
  return {
    statusCode,
    headers: {
      'Access-Control-Allow-Origin': '*',
      'Access-Control-Allow-Headers': 'content-type,x-agent-secret',
      'Access-Control-Allow-Methods': 'GET,POST,OPTIONS',
      'Content-Type': 'application/json; charset=utf-8'
    },
    body: JSON.stringify(payload)
  };
}

function parseEvent(event) {
  if (event.httpMethod === 'OPTIONS') return { options: true };
  let body = event.body || '{}';
  if (event.isBase64Encoded) body = Buffer.from(body, 'base64').toString('utf8');
  try { body = JSON.parse(body || '{}'); } catch { body = {}; }
  const query = event.queryStringParameters || {};
  return { body, query, headers: event.headers || {} };
}

function publicTask(row) {
  const data = row || {};
  delete data.agentSecret;
  return data;
}

async function listTasks(limit = 30) {
  const res = await db.collection(TASKS).orderBy('updatedAt', 'desc').limit(Math.min(Number(limit) || 30, 100)).get();
  return (res.data || []).map(publicTask);
}

async function getTask(taskId) {
  const res = await db.collection(TASKS).doc(taskId).get();
  const task = res.data && res.data[0];
  if (!task) throw new Error('任务不存在');
  return task;
}

function checkAgent(headers, body) {
  const expected = process.env.AGENT_SECRET || body.agentSecret || '';
  const got = headers['x-agent-secret'] || headers['X-Agent-Secret'] || body.agentSecret || '';
  if (expected && got !== expected) throw new Error('电脑助手密钥不正确');
}

async function createTask(body) {
  const target = String(body.target || '').trim();
  if (!target) throw new Error('请输入抖音号、店铺名、商品名或链接');
  const task = {
    target,
    status: 'pending',
    statusText: '等待电脑助手处理',
    createdAt: now(),
    updatedAt: now(),
    needUserAction: false,
    message: '',
    stats: { total: 0, inStock: 0, lowStock: 0, outStock: 0, unknown: 0 },
    resultCount: 0
  };
  const res = await db.collection(TASKS).add(task);
  return { taskId: res.id, task: { _id: res.id, ...task } };
}

async function claimTask(headers, body) {
  checkAgent(headers, body);
  const res = await db.collection(TASKS).where({ status: 'pending' }).orderBy('createdAt', 'asc').limit(1).get();
  const task = res.data && res.data[0];
  if (!task) return { task: null };
  await db.collection(TASKS).doc(task._id).update({
    status: 'running',
    statusText: '电脑助手正在打开 Chrome 扫描',
    updatedAt: now(),
    agentName: body.agentName || 'pc-agent'
  });
  return { task: publicTask({ ...task, status: 'running' }) };
}

async function updateTask(headers, body) {
  checkAgent(headers, body);
  const taskId = body.taskId;
  if (!taskId) throw new Error('缺少 taskId');
  const patch = {
    updatedAt: now()
  };
  for (const key of ['status', 'statusText', 'message', 'needUserAction']) {
    if (Object.prototype.hasOwnProperty.call(body, key)) patch[key] = body[key];
  }
  await db.collection(TASKS).doc(taskId).update(patch);
  return { ok: true };
}

async function saveResult(headers, body) {
  checkAgent(headers, body);
  const taskId = body.taskId;
  const items = Array.isArray(body.items) ? body.items : [];
  if (!taskId) throw new Error('缺少 taskId');
  const task = await getTask(taskId);

  const previousRes = await db.collection(RESULTS)
    .where({ target: task.target })
    .orderBy('createdAt', 'desc')
    .limit(1)
    .get();
  const previous = (previousRes.data || [])[0];
  const changes = compareItems(previous ? previous.items || [] : [], items);
  const stats = calcStats(items);

  const result = {
    taskId,
    target: task.target,
    createdAt: now(),
    items,
    changes,
    stats
  };
  await db.collection(RESULTS).add(result);
  await db.collection(TASKS).doc(taskId).update({
    status: 'done',
    statusText: '扫描完成',
    message: body.message || '',
    needUserAction: false,
    resultCount: items.length,
    stats,
    changes,
    items,
    updatedAt: now()
  });
  return { ok: true, stats, changes };
}

function itemKey(item) {
  return item.itemKey || item.url || item.name || JSON.stringify(item).slice(0, 120);
}

function compareItems(oldItems, newItems) {
  const oldMap = new Map((oldItems || []).map(item => [itemKey(item), item]));
  const newMap = new Map((newItems || []).map(item => [itemKey(item), item]));
  const changes = [];
  for (const [key, item] of newMap.entries()) {
    const old = oldMap.get(key);
    if (!old) {
      changes.push({ type: '新增商品', name: item.name, oldStatus: '', newStatus: item.stockStatus, oldPrice: '', newPrice: item.price || '', url: item.url || '' });
      continue;
    }
    if ((old.stockStatus || '') !== (item.stockStatus || '')) {
      changes.push({ type: '售罄/库存状态变化', name: item.name, oldStatus: old.stockStatus, newStatus: item.stockStatus, oldPrice: old.price || '', newPrice: item.price || '', url: item.url || '' });
    } else if ((old.price || '') !== (item.price || '')) {
      changes.push({ type: '价格变化', name: item.name, oldStatus: old.stockStatus, newStatus: item.stockStatus, oldPrice: old.price || '', newPrice: item.price || '', url: item.url || '' });
    }
  }
  for (const [key, item] of oldMap.entries()) {
    if (!newMap.has(key)) {
      changes.push({ type: '下架/本次未出现', name: item.name, oldStatus: item.stockStatus, newStatus: '', oldPrice: item.price || '', newPrice: '', url: item.url || '' });
    }
  }
  return changes;
}

function calcStats(items) {
  const stats = { total: items.length, inStock: 0, lowStock: 0, outStock: 0, unknown: 0 };
  for (const item of items) {
    if (item.stockStatus === 'low_stock') stats.lowStock += 1;
    else if (item.stockStatus === 'in_stock') stats.inStock += 1;
    else if (item.stockStatus === 'out_stock') stats.outStock += 1;
    else stats.unknown += 1;
  }
  return stats;
}

async function getTaskResult(query) {
  const task = publicTask(await getTask(query.taskId));
  return { task };
}

exports.main = async (event) => {
  const parsed = parseEvent(event);
  if (parsed.options) return json(200, { ok: true });
  try {
    const action = parsed.body.action || parsed.query.action;
    let data;
    if (action === 'createTask') data = await createTask(parsed.body);
    else if (action === 'listTasks') data = { tasks: await listTasks(parsed.body.limit || parsed.query.limit) };
    else if (action === 'getTask') data = await getTaskResult({ taskId: parsed.body.taskId || parsed.query.taskId });
    else if (action === 'claimTask') data = await claimTask(parsed.headers, parsed.body);
    else if (action === 'updateTask') data = await updateTask(parsed.headers, parsed.body);
    else if (action === 'saveResult') data = await saveResult(parsed.headers, parsed.body);
    else throw new Error('未知操作');
    return json(200, { ok: true, ...data });
  } catch (err) {
    return json(400, { ok: false, error: err.message || String(err) });
  }
};

