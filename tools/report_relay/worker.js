// Presto「参与适配」报告中转：客户端 → 这里 → 企业微信群机器人，不行再 Telegram。
// 密钥只放在部署平台的加密变量里（WECOM_KEY、TG_TOKEN、TG_CHAT），不写进代码，也不随程序分发。
// 标准 fetch 写法，Cloudflare Workers 等平台可直接部署。步骤见同目录 README.md。

const MAX_BODY = 5 * 1024 * 1024;
const WINDOW_MS = 10 * 60 * 1000, PER_WINDOW = 5; // 同一 IP 10 分钟最多 5 份
const TICKET = /^参与适配报告 P-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}\n/; // 和 report_send.caption 的开头一致
const hits = new Map(); // 只在单个实例内有效；要严格限流，用平台自带的限流规则

const reply = (status, body) => new Response(JSON.stringify(body), {
  status, headers: { 'Content-Type': 'application/json; charset=utf-8' },
});

function limited(ip, now = Date.now()) {
  if (hits.size > 5000) hits.clear();
  const recent = (hits.get(ip) || []).filter((t) => now - t < WINDOW_MS);
  if (recent.length >= PER_WINDOW) return true;
  recent.push(now);
  hits.set(ip, recent);
  return false;
}

async function viaWecom(key, r) {
  const base = 'https://qyapi.weixin.qq.com/cgi-bin/webhook';
  const form = new FormData();
  form.append('media', new Blob([r.text]), r.filename);
  const up = await (await fetch(`${base}/upload_media?key=${key}&type=file`, { method: 'POST', body: form })).json();
  if (up.errcode || !up.media_id) return false;
  for (const msg of [{ msgtype: 'text', text: { content: r.caption } },
    { msgtype: 'file', file: { media_id: up.media_id } }]) {
    const res = await (await fetch(`${base}/send?key=${key}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(msg),
    })).json();
    if (res.errcode) return false;
  }
  return true;
}

async function viaTelegram(token, chat, r) {
  const form = new FormData();
  form.append('chat_id', chat);
  form.append('caption', r.caption);
  form.append('document', new Blob([r.text], { type: 'text/plain; charset=utf-8' }), r.filename);
  const res = await (await fetch(`https://api.telegram.org/bot${token}/sendDocument`, { method: 'POST', body: form })).json();
  return Boolean(res.ok);
}

async function attempt(fn) { // 不把上游错误原文带回去：里面的网址含密钥
  try { return await fn(); } catch { return false; }
}

export default {
  async fetch(req, env) {
    if (req.method !== 'POST') return reply(405, { ok: false });
    if (Number(req.headers.get('Content-Length') || 0) > MAX_BODY) return reply(413, { ok: false });
    const raw = await req.arrayBuffer();
    if (raw.byteLength > MAX_BODY) return reply(413, { ok: false });
    let r;
    try { r = JSON.parse(new TextDecoder().decode(raw)); } catch { return reply(400, { ok: false }); }
    if (!r || typeof r.caption !== 'string' || typeof r.text !== 'string' || typeof r.filename !== 'string'
      || !TICKET.test(r.caption) || r.caption.length > 1000 || !r.text
      || !/^[A-Za-z0-9._-]{1,100}\.txt$/.test(r.filename)) return reply(400, { ok: false });
    if (limited(req.headers.get('CF-Connecting-IP') || 'unknown')) return reply(429, { ok: false });
    if (env.WECOM_KEY && await attempt(() => viaWecom(env.WECOM_KEY, r))) return reply(200, { ok: true });
    if (env.TG_TOKEN && env.TG_CHAT && await attempt(() => viaTelegram(env.TG_TOKEN, env.TG_CHAT, r))) return reply(200, { ok: true });
    return reply(502, { ok: false });
  },
};
