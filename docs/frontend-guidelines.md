# 前端约定：避开常见的“AI 味”

2026-12-03 调研整理。来源多是设计社区的博客和清单，属于经验总结，不是严格研究。

## 不做的事

| 常见问题 | 本项目的做法 |
|---|---|
| 按钮、输入框下面用灰色小字解释它是干什么的 | 标签本身写清楚；只有报错或状态不明显时才出现一句话 |
| 首页放大标题 + 一段宣传语（“轻松提升学习效率”） | 打开就是课程列表，没有 hero 区 |
| 蓝紫渐变背景、渐变文字 | 纯色背景，一种强调色 |
| 一切都装进卡片，卡片里再套卡片 | 列表用行，分隔用细线和留白 |
| emoji 当图标、当小标题 | 不用 emoji |
| 统一的 Inter 字体、千篇一律的间距 | 系统字体栈，中文优先 |
| 弹跳动画、大量装饰动效 | 只保留状态变化需要的过渡 |
| 空泛文案（“开启你的学习之旅”） | 文案用 `/humanizer-zh` 润色，只写具体信息 |
| 空状态写一大段引导 | 空状态一句话 + 一个操作按钮 |

## 参考

- [Spot the slop: a UI designer's guide to fixing AI defaults](https://world.hey.com/kostac/spot-the-slop-a-ui-designer-s-guide-to-fixing-ai-defaults-4c448c9c)
- [Impeccable: anti-patterns](https://www.mintlify.com/pbakaus/impeccable/concepts/anti-patterns)
- [7 Signs a UI Has Been Vibe Coded](https://www.thefountaininstitute.com/blog/signs-vibe-coded-ui)
- [How to fix the AI-generated look in your frontend](https://dev.to/alanwest/how-to-fix-the-ai-generated-look-in-your-frontend-1ahh)
- [OpenAI: Frontend prompt instructions](https://developers.openai.com/api/docs/guides/frontend-prompt)
- [Unslop UI playbook](https://claudecodehq.com/playbooks/unslop-ui)
