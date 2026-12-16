/*
 * Presto 录制脚本（参与适配 ·「录设置」）
 *
 * 在官方网页驱动的页面上点书签栏的「Presto 录制」运行（也能粘到控制台）。它只做一件事：记下这个网页和 HID 设备之间
 * 收发的每一条报告（带时间），不发送任何东西、不改网页的行为。
 *
 * - 录到的命令实时传给本机的 Presto（127.0.0.1，只在 Presto 的「录设置」开着时能连上），Presto 自动打勾。
 * - 传不过去时（网页不让访问本机）：右下角小条点「下载」，把文件拖进 Presto。
 * - 网页刷新后要重新粘贴；已经录的会自动接上（存在这个网页的本地存储里，下载后清掉）。
 * - 只录 WebHID 数据和网页的网址（域名），不录网页里的其他内容。
 */
(() => {
  if (window.__presto) { window.__presto.show(); console.log('[Presto] 已经在录了'); return; }
  const KEY = 'presto-capture-v1';
  const PORT = '__PRESTO_PORT__';
  const TOKEN = '__PRESTO_TOKEN__';
  const LIVE = TOKEN && TOKEN.indexOf('__') !== 0 ? 'http://127.0.0.1:' + PORT + '/presto/' + TOKEN : '';
  let pushed = 0;
  let linked = false;
  let busy = false;
  const MAX = 50000;
  let state = { tool: 'presto-webhid-capture', version: 1, page: location.origin, started: Date.now(),
    devices: [], events: [] };
  try {  // 网页刷新过：接着录
    const old = JSON.parse(localStorage.getItem(KEY) || 'null');
    if (old && old.tool === state.tool && Date.now() - old.started < 6 * 3600e3) state = old;
  } catch (e) { /* 读不到就重新开始 */ }

  const hex = (v) => {
    const u = v instanceof DataView ? new Uint8Array(v.buffer, v.byteOffset, v.byteLength)
      : ArrayBuffer.isView(v) ? new Uint8Array(v.buffer, v.byteOffset, v.byteLength) : new Uint8Array(v);
    let s = '';
    for (const b of u) s += b.toString(16).padStart(2, '0');
    return s;
  };
  const ids = (list) => (list || []).map((r) => r.reportId);
  const devIndex = (dev) => {
    const key = `${dev.vendorId}:${dev.productId}:${dev.productName}`;
    let i = state.devices.findIndex((d) => d.key === key);
    if (i < 0) {
      state.devices.push({ key, vendorId: dev.vendorId, productId: dev.productId, productName: dev.productName,
        collections: dev.collections.map((c) => ({ usagePage: c.usagePage, usage: c.usage,
          input: ids(c.inputReports), output: ids(c.outputReports), feature: ids(c.featureReports) })) });
      i = state.devices.length - 1;
    }
    return i;
  };
  let dirty = false;
  const add = (dir, dev, id, data) => {
    if (state.events.length >= MAX) return;
    state.events.push({ t: Date.now(), d: devIndex(dev), dir, id, x: hex(data) });
    dirty = true;
    render();
  };

  const hooked = new WeakSet();
  const hook = (dev) => {
    if (!dev || hooked.has(dev)) return;
    hooked.add(dev);
    devIndex(dev);
    dev.addEventListener('inputreport', (e) => add('in', e.device, e.reportId, e.data));
  };
  const P = HIDDevice.prototype;
  const wrapSend = (name, dir) => {
    const orig = P[name];
    P[name] = function (id, data) { hook(this); add(dir, this, id, data); return orig.call(this, id, data); };
  };
  wrapSend('sendReport', 'out');
  wrapSend('sendFeatureReport', 'fset');
  const origRecv = P.receiveFeatureReport;
  P.receiveFeatureReport = async function (id) {
    hook(this);
    const r = await origRecv.call(this, id);
    add('fget', this, id, r);
    return r;
  };
  const origOpen = P.open;
  P.open = function () { hook(this); return origOpen.call(this); };
  const hid = navigator.hid;
  const origReq = hid.requestDevice.bind(hid);
  hid.requestDevice = async (o) => { const ds = await origReq(o); ds.forEach(hook); return ds; };
  hid.getDevices().then((ds) => ds.forEach(hook));

  const push = () => {  // 实时传给本机 Presto：每次只发新的；网页刷新后从头再发，Presto 按 started + 序号去重
    if (!LIVE || busy) return;
    const end = state.events.length;
    if (linked && pushed >= end) return;
    busy = true;
    fetch(LIVE, { method: 'POST', body: JSON.stringify({ started: state.started, from: pushed, page: state.page,
      devices: state.devices.map(({ key, ...d }) => d), events: state.events.slice(pushed, end) }) })
      .then((r) => { if (r.ok) { pushed = end; if (!linked) { linked = true; render(); } } else throw r; })
      .catch(() => { if (linked) { linked = false; render(); } })
      .finally(() => { busy = false; });
  };
  if (LIVE) setInterval(push, 400);

  setInterval(() => {
    if (!dirty) return;
    dirty = false;
    try { localStorage.setItem(KEY, JSON.stringify(state)); } catch (e) { /* 存满了：只留在内存里 */ }
  }, 2000);

  // 右下角的小条
  const bar = document.createElement('div');
  bar.style.cssText = 'position:fixed;right:16px;bottom:16px;z-index:2147483647;display:flex;align-items:center;' +
    'gap:12px;padding:10px 12px 10px 16px;border-radius:10px;background:#15161B;color:#F1F0EC;' +
    'font:14px "Microsoft YaHei UI",system-ui,sans-serif;box-shadow:0 6px 24px rgba(0,0,0,.35)';
  const dot = document.createElement('span');
  dot.style.cssText = 'width:8px;height:8px;border-radius:4px;background:#FFC21A;flex:none';
  const label = document.createElement('span');
  const btn = document.createElement('button');
  btn.textContent = '下载';
  btn.style.cssText = 'border:0;border-radius:6px;padding:6px 12px;background:#FFC21A;color:#15161B;' +
    'font:inherit;cursor:pointer';
  bar.append(dot, label, btn);
  const render = () => {
    const n = state.events.length;
    label.textContent = (linked ? `已连上 Presto · ${n} 条` : `Presto 正在录制 · ${n} 条`) + (n >= MAX ? '（已满）' : '');
    dot.style.background = linked ? '#6CCB5F' : '#FFC21A';
    btn.style.display = linked ? 'none' : '';
  };
  btn.onclick = () => {
    state.ended = Date.now();
    const blob = new Blob([JSON.stringify(state)], { type: 'application/json' });
    const a = document.createElement('a');
    const d = new Date();
    const p = (x) => String(x).padStart(2, '0');
    a.href = URL.createObjectURL(blob);
    a.download = `presto-capture-${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}.json`;
    document.body.append(a);
    a.click();
    a.remove();
    localStorage.removeItem(KEY);
    label.textContent = `已下载（${state.events.length} 条），把文件拖进 Presto`;
    dot.style.background = '#6CCB5F';
  };
  const show = () => { if (!bar.isConnected) document.body.append(bar); render(); push(); };
  window.__presto = { show, state };
  show();
  console.log('[Presto] 开始录制。照 Presto 里的提示在网页上改设置。');
})();
