# Relecture

把课程回放拉到本地，转成带时间戳的文字稿。之后会加上总结和复习。

目前支持华东师范大学课程平台（courses.ecnu.edu.cn）。平台已经做好转写的课直接导入；没有的在本机转写，录音不上传。

## 安装

需要 Apple 芯片（M1 及以后）的 Mac，macOS 13 或更高版本，以及 [Homebrew](https://brew.sh)。本机转写用 Homebrew 的 whisper-cpp 和 ffmpeg，安装时会一起装好。

```bash
brew install --cask eagle233fake/tap/relecture
```

更新用 `brew upgrade --cask relecture`。

第一次使用：

1. 点“登录”，在弹出的窗口里登录学校账号。
2. 点“同步课程”。
3. 进入一门课，点“导入”或“转写”。第一次在本机转写时会先下载约 1.6 GB 的语音模型。

## 设置

- **转写**：默认用本机的 whisper.cpp（Homebrew 的 `whisper-cpp`，模型 `large-v3-turbo`），先用语音检测跳过没人说话的部分。也可以改用任意 OpenAI 兼容的 `/audio/transcriptions` 接口。
- **大模型**：用于润色文字稿（改错别字、专有名词和标点，原文保留；导入或转写完成后自动进行）、从润色后的文字稿里提取课程事项（考勤、课堂互动、作业、考试、课程通知），以及生成概要。同一天连着上的几节算一次课，一起提取、合写一份概要；只有一节且平台已有概要的，保留平台的。默认填好了 [ChatECNU](https://developer.ecnu.edu.cn/vitepress/llm/) 的地址，在 chat.ecnu.edu.cn 登录后点左下角头像、选“我的令牌”获取 Key；也可以换成任意 OpenAI 兼容服务。

Key 保存在系统钥匙串里。

## 数据

数据都在 `~/Library/Application Support/Relecture`：课程列表、文字稿、设置、登录状态。转写完成后音频会删掉。`brew uninstall --zap --cask relecture` 会连同这个文件夹一起删掉。

课程录像的版权归学校和授课老师所有，请只用于个人学习。

## 开发

需要 [uv](https://docs.astral.sh/uv/)。

```bash
uv sync
uv run relecture             # 打开应用窗口
uv run relecture --server    # 只启动服务，在浏览器里打开 http://127.0.0.1:8321（登录要在应用窗口里完成）
./packaging/build-mac.sh     # 打包成 dist/Relecture.app 和发布用的 zip
./packaging/release-mac.sh   # 打包并发布到 Homebrew tap（先改 pyproject.toml 里的版本号）
```

环境变量 `RELECTURE_DATA` 可以换数据目录。

## License

MIT
