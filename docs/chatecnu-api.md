# ChatECNU 开放平台（学校大模型 API）

2026-12-03 查阅 [developer.ecnu.edu.cn](https://developer.ecnu.edu.cn/vitepress/llm/) 整理。具体数字以官网为准。

## 接入方式

- OpenAI 兼容 base URL：`https://chat.ecnu.edu.cn/open/api/v1`
- Anthropic 兼容 base URL：`https://chat.ecnu.edu.cn/open/api/anthropic`
- Key 在平台“我的令牌”页面申请：用学校账号登录 chat.ecnu.edu.cn，点左下角头像，选“我的令牌”（[授权方式](https://developer.ecnu.edu.cn/vitepress/llm/authorization.html)）
- 对话模型：`ecnu-max`（旗舰，512K 上下文，可开思考）、`ecnu-plus`（通用，256K 上下文）

## 对 Relecture 的影响

1. **没有语音转文字接口**。平台只有语音合成（文字转语音），所以转写不能用学校的 key，默认在本机用 Whisper 跑。另外也支持填任意 OpenAI 兼容的 `/audio/transcriptions` 服务。
2. **总结用 `ecnu-plus` 就够了**。一节 90 分钟的课转写下来大约 2–3 万字，256K 上下文一次就能放下，不用分段。
3. **配额**：个人令牌每 7 天 25000 credits，工作日 8:00–22:00 按两倍扣。`ecnu-plus` 输入 100 credits / 百万 token（缓存命中 1/10），输出 400 credits / 百万 token。2026-12-04 实测提取一节课的要点加概要：约 7600 输入 + 900 输出 token，约 1.1 credits（峰时 2.2），耗时 5–40 秒。配额对这个用途基本不是限制。
4. **并发**：`ecnu-plus` 同时最多 5 个请求，`ecnu-max` 最多 3 个，超出返回 429。客户端要排队，并且失败后重试。
5. **数据**：正常情况下请求在校内服务器处理；本地服务不可用时会临时调度到云端。
