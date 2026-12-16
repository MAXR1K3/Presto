/*
 * WebHID 抓包脚本 —— 记录官方网页驱动和设备之间收发的每一条报告，用来给 Presto 适配新设备。
 *
 * 用法（Chrome / Edge）：
 *   1. 打开设备官方的网页驱动（先别点「连接设备」）
 *   2. 按 F12 → 控制台（Console），把本文件全部内容粘贴进去回车
 *   3. 回到网页点「连接设备」，然后**一次只做一个操作**，例如：切到配置 2 → 等 3 秒 → 切回配置 1；
 *      或把回报率从 1000 改成 4000 → 等 3 秒 → 改回 1000
 *   4. 在控制台输入 presto.dump() 回车，结果已复制到剪贴板，粘贴发给开发者，并说明做了哪些操作
 *
 * 只记录，不发送任何东西；关掉网页就失效。日志不含序列号以外的个人信息。
 */
(() => {
  if (window.presto) { console.log('[presto] 已经在记录了'); return; }
  const log = [];
  const t0 = performance.now();
  const hex = (buf) => Array.from(new Uint8Array(buf.buffer || buf, buf.byteOffset || 0, buf.byteLength))
    .map((b) => b.toString(16).padStart(2, '0')).join(' ');
  const add = (dir, dev, id, data) => {
    const line = `${((performance.now() - t0) / 1000).toFixed(3)}s ${dir} ` +
      `${dev.vendorId.toString(16).padStart(4, '0')}:${dev.productId.toString(16).padStart(4, '0')} ` +
      `id=${id} [${data.byteLength}] ${hex(data)}`;
    log.push(line);
    console.log('[presto]', line);
  };
  const P = HIDDevice.prototype;
  const wrap = (name, dir) => {
    const orig = P[name];
    P[name] = async function (id, data) { add(dir, this, id, data); return orig.call(this, id, data); };
  };
  wrap('sendReport', 'OUT ');
  wrap('sendFeatureReport', 'FSET');
  const origRecv = P.receiveFeatureReport;
  P.receiveFeatureReport = async function (id) {
    const r = await origRecv.call(this, id);
    add('FGET', this, id, r);
    return r;
  };
  const seen = new WeakSet();
  const hook = (dev) => {
    if (seen.has(dev)) return;
    seen.add(dev);
    dev.addEventListener('inputreport', (e) => add('IN  ', e.device, e.reportId, e.data));
    const cols = dev.collections.map((c) => `用途页 ${c.usagePage.toString(16)}/${c.usage.toString(16)}`).join(', ');
    log.push(`# 设备 ${dev.productName}  ${dev.vendorId.toString(16)}:${dev.productId.toString(16)}  ${cols}`);
  };
  const origOpen = P.open;
  P.open = async function () { hook(this); return origOpen.call(this); };
  navigator.hid.getDevices().then((ds) => ds.forEach(hook));
  window.presto = {
    log,
    mark(text) { log.push(`# ---- ${text} ----`); console.log('[presto] 标记：', text); },
    dump() {
      const text = log.join('\n');
      navigator.clipboard.writeText(text).then(
        () => console.log(`[presto] 已复制 ${log.length} 行到剪贴板`),
        () => console.log(text));
      return log.length;
    },
  };
  console.log('[presto] 开始记录。做完操作后输入 presto.dump()；操作前可用 presto.mark("切到配置2") 加标记');
})();
