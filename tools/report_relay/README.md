# 报告中转服务

作用：把机器人密钥从安装包里拿出来。Presto 只知道中转地址，密钥只存在部署平台上。

## 上线步骤（顺序不要换）

1. 在 Cloudflare Workers（或其他支持标准 `fetch` 写法的平台）新建一个服务，粘贴 `worker.js`。
2. 新建密钥：企业微信群机器人，或 Telegram 的 @BotFather。
3. 在平台的**加密变量**里填 `WECOM_KEY`、`TG_TOKEN`、`TG_CHAT`（只用企业微信时，后两个不填）。
4. 绑定自己的域名。`workers.dev` 默认域名在国内多半连不上，要不开代理实测一次。
5. 本机设环境变量 `PRESTO_RELAY_URL=https://你的地址`，从 Presto 发一份报告，群里能收到才算通。
6. 在 `report_send.py` 填 `RELAY_URL`，发新版。「发送给开发者」按钮会自动出现。

## 限制

- 只收 Presto 格式的报告（编号开头、`.txt`、5 MB 以内）。
- 同一 IP 10 分钟 5 份，只在单个实例内计数。地址是公开的，防刷还要在平台上加限流规则。
