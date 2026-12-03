# Relecture

本地运行的课程视频工具：拉取课程回放 → 转文字 → （之后）总结、复习。个人开源项目。

## 规则

- **Git 身份只用个人账号**：本仓库的 `user.name` / `user.email` 已在 `.git/config` 里单独设置，远程走 SSH 别名 `github-eagle`。提交前用 `git config user.email` 确认不是公司邮箱。
- **不提交课程内容和凭据**：视频、音频、转写稿、登录 cookie、API key 一律放在仓库外的数据目录（`~/Library/Application Support/Relecture`）、钥匙串或 `.env`，`.env` 和打包产物 `dist/`、`build/` 都在 `.gitignore` 里。
- **LLM 服务可替换**：默认用学校提供的 OpenAI 兼容接口，也要能填任意 OpenAI 兼容服务的 base URL、key 和模型名。
- **界面文案**：用 `/humanizer-zh` 润色。前端不放解释性小字、不写宣传语、不用 emoji 标题；按钮和标签要一眼能懂，只在报错或状态不明显时才补一句话。
- 探索平台、调研得到的结论沉淀在 `docs/` 里。

## 开发

见 README.md。
