# ECNU 课程平台（courses.ecnu.edu.cn）探索记录

2026-12-03 登录后在浏览器里观察网络请求得到。这些都是平台前端自己调用的接口，没有公开文档，平台升级后可能会变。

## 登录

- 访问 `courses.ecnu.edu.cn` 会跳到统一身份认证 `sso.ecnu.edu.cn`（OAuth2/CAS，登录页带网易易盾验证码），登录后回到 `courses.ecnu.edu.cn/jy-application-resourcemanage-ui/#/home`。
- 接口鉴权**依赖 HttpOnly 的会话 cookie**。前端每个请求还会带 `jwt-token` 请求头（JWT 存在 sessionStorage，有效期 24 小时），但实测只带 JWT、不带 cookie 时会被重定向回登录页；反过来，只带 cookie 就能正常调用。
- 因为有验证码，Relecture 不自动填账号密码，而是**打开一个真实的浏览器窗口让用户自己登录**，登录后把这个浏览器的 cookie 保存在本地（`data/`），之后的接口请求都带上它。会话过期就再登录一次。

## 接口（前缀 `/jy-application-resourcemanage`）

响应格式统一为 `{code, data, dataOk, message, ok, status, timestamp}`。

| 用途 | 方法与路径 | 关键字段 |
|---|---|---|
| 学期列表 | `GET /v1/list/termYear` | `acyeCode`（如 2026-2027）、`acteTerm`、`currentTerm` |
| 我的课程（当前学期） | `GET /v1/group_subject_vod_list/t-1?page.pageIndex=1&page.pageSize=50` | `data.records[]`：`teclId`（教学班 ID）、`subjName`、`teacNames`、`courTimes`（节次数） |
| 某门课的所有节次 | `GET /v1/subject_vod_list_new?page.pageIndex=1&page.pageSize=1000&teclIds={teclId}&schoolOpenStatusFlag=false` | `data.records[]`：`id`（节次 ID，后面叫 courseId）、`courBeginTime`、`courEndTime`、`weekNumber`、`vodStatus` |
| 某节课的视频地址 | `GET /v1/course_vod_urls_new?courseId={id}` | `data.courseVodViewList[]`：`url`（带 `auth_key` 签名的 MP4）、`viewNum`（机位）、`vodTime`（秒） |
| 某节课的 PPT 截图 | `GET /v1/course/ai/ppt?courseId={id}` | `data.docList[]`：`imageUrl`、`imageSeekTime`（在视频里的秒数）、`ocrText`、`textKeywordList` |
| 平台自带字幕 | `GET /v1/course_vod_subtitle_with_keyword?courseId={id}` | `data.courseTransferEsDtoList`；本次查看的课都是 `null` |
| 平台 AI 总结 | `GET /v1/course/ai/textSummary/{id}` | 本次查看的课都是 `null` |

## 视频

- 一节课有多个机位（`viewNum` 1/3/4/5 等），时长相同，都是 MP4，一个机位 55 分钟约 850 MB。哪个机位收音最好还没确认，目前先取第一个。
- 视频地址里的 `auth_key` 形如 `{时间戳}-0-0-{md5}`，由接口实时签发。Relecture 每次下载前重新调用接口取地址，不保存旧地址。
- 只需要音频时，用 ffmpeg 直接从 URL 抽音轨，不在本地保留整段视频。

## 课堂 PPT

节次列表上带“AI”标记的课，平台已经做了 PPT 切片和 OCR：每张幻灯片有截图、出现的时间点和识别出的文字。这对后面的总结很有用：转写稿加上幻灯片文字，比只用转写稿准确，专有名词尤其明显。

## 还没确认

- 会话 cookie 能保持多久。
- 各个机位分别是什么画面，哪个机位音质最好。
- 平台自带字幕什么情况下会有（老师开启？）。
