# Relecture

把课程回放拉到本地，转成带时间戳的文字稿。之后会加上总结和复习。

目前支持华东师范大学课程平台（courses.ecnu.edu.cn）。转写默认在本机运行，不上传录音。

## 运行

需要 macOS（Apple Silicon）和 [uv](https://docs.astral.sh/uv/)。

```bash
uv sync --extra local-asr
uv run playwright install chromium
uv run relecture
```

打开 http://127.0.0.1:8321 。

第一次使用：

1. 点“登录”，在弹出的浏览器窗口里登录学校账号，登录完成后窗口会自动关闭。
2. 点“同步课程”。
3. 进入一门课，选几节点“转写”。

## 设置

- **转写**：默认用本机的 Whisper（`whisper-large-v3-turbo`，第一次运行会下载约 1.6 GB 的模型）。也可以改用任意 OpenAI 兼容的 `/audio/transcriptions` 接口。
- **大模型**：用于后续的总结和复习。默认填好了 [ChatECNU](https://developer.ecnu.edu.cn/vitepress/llm/) 的地址，填上自己的令牌就能用；也可以换成任意 OpenAI 兼容服务。

Key 保存在本地的 `data/settings.json`，也可以用环境变量 `RELECTURE_LLM_API_KEY`、`RELECTURE_ASR_API_KEY` 提供。

## 数据

所有数据都在 `data/` 目录：登录状态、音频、转写稿、设置。这个目录不会进 git。

课程录像的版权归学校和授课老师所有，请只用于个人学习。

## License

MIT
