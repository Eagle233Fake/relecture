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
2. 点“同步课程”，拉取本学期的课。
3. 进入一门课，点“获取”：平台有文字稿的节直接导入，没有的在本机转写。第一次在本机转写时会先下载约 1.6 GB 的语音模型。

往学期的课：在课程栏上方选学期，会自动拉取那学期的课。“同步课程”只同步当前选中的学期。平台会陆续删除旧回放（2026 年 12 月时，2025 秋季学期只剩后半学期，更早的学期几乎都删了），回放都被删掉的课不会出现，想留的课最好早点获取。

## 设置

- **转写**：默认用本机的 whisper.cpp（Homebrew 的 `whisper-cpp`，模型 `large-v3-turbo`），先用语音检测跳过没人说话的部分。也可以改用任意 OpenAI 兼容的 `/audio/transcriptions` 接口。
- **大模型**：用于“整理”一次课（同一天连着上的几节算一次课）。每一节都先润色（改错别字、专有名词和标点，原文保留），线上文字稿也一样；本机转写的节再写这一节的概要，线上文字稿的节用平台的概要，平台没有概要时才写一份；最后从整次课里提取课程事项（考勤、课堂互动、作业、考试、课程通知），有几节时再写一段整次课的概括。一门课里有文字稿的课都整理完后，再根据各次课的课程事项写一份课程概况：成绩构成、平时分怎么算、考试安排、考勤，以及老师的要求和习惯。默认获取文字稿后自动整理，可以在设置里关掉。默认填好了 [ChatECNU](https://developer.ecnu.edu.cn/vitepress/llm/) 的地址，在 chat.ecnu.edu.cn 登录后点左下角头像、选“我的令牌”获取 Key；也可以换成任意 OpenAI 兼容服务。
- **两份文字稿**：每节的线上文字稿和本机转写都会保留，在阅读页可以切换；切换后整次课的课程事项和概括会重新生成。

Key 保存在系统钥匙串里。

## 数据

数据都在 `~/Library/Application Support/Relecture`：课程列表、文字稿、看过的课件截图、设置、登录状态。转写完成后音频会删掉。设置页的“清除所有数据”会删掉课程、文字稿、整理结果、课件截图和登录状态，设置、Key 和语音模型保留。换到另一台 Mac 时，在设置页点“导出到文件”，把课程、文字稿、整理结果和设置存成一个 `.relecture` 文件，再在新 Mac 上点“从文件导入”。文件里没有 API Key、学校登录、录音和语音模型，导入后要重新填 Key、重新登录；导入会替换新 Mac 上已有的课程。`brew uninstall --zap --cask relecture` 会连同这个文件夹一起删掉。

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
