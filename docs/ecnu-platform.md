# ECNU 课程平台（courses.ecnu.edu.cn）探索记录

2026-12-03 登录后在浏览器里观察网络请求得到。这些都是平台前端自己调用的接口，没有公开文档，平台升级后可能会变。

## 登录

- 访问 `courses.ecnu.edu.cn` 会跳到统一身份认证 `sso.ecnu.edu.cn`（CAS 协议，登录页带网易易盾验证码），登录后回到 `courses.ecnu.edu.cn/jy-application-resourcemanage-ui/#/home`。
- 接口鉴权需要两样东西同时具备：
  1. 请求头 `jwt-token`：JWT 存在页面的 sessionStorage（键名 `jy-application-resourcemanage-ui_STORAGE_KEY_JWT_TOKEN`），有效期 24 小时；
  2. 学校域名下的 cookie：既有 `courses.ecnu.edu.cn` 的 `SESSION`、`route` 等，也有设在 `.ecnu.edu.cn` 上的。只带其中一部分，网关（APISIX）会 302 跳到 `sfwg.ecnu.edu.cn` 的登录页。
- **登录后有时会停在 SSO 自助页**（`sso-self.ecnu.edu.cn/cas-success/?ticket=…`），不会跳回课程平台。这个页面正在用一次性票据换取会话，**这时候跳走会让登录失效**。Relecture 的做法是：等这个地址停稳几秒后，再重新打开课程平台，这时 SSO 已经登录，会直接进入。
- Relecture 的流程：在应用自己的窗口里打开课程平台（系统自带的 WebKit，cookie 跨启动保留），让用户自己登录（有验证码，不代填密码）。进入课程平台后，读取 JWT 和课程平台相关的 cookie，保存到数据目录的 `ecnu-session.json`。JWT 过期后，先开一个隐藏窗口重新打开平台：SSO 会话还在就能静默拿到新 JWT；SSO 也失效了，才再弹出登录窗口。
- **登录要从站点根地址 `https://courses.ecnu.edu.cn/` 进**，不能直接打开平台页面（`jy-application-resourcemanage-ui/…`）。根地址在身份网关（`sfwg.ecnu.edu.cn`）后面：没有网关 cookie 时，会依次跳到 sfwg、SSO（带回跳地址 service），登录后再回到平台。平台页面本身不经过网关，网关 cookie 过期后直接打开它，页面的第一个接口请求就会失败，平台会执行退出：依次经过 `portal1.ecnu.edu.cn/cas/logout`、`sso.ecnu.edu.cn/logout`，停在不带 service 的 SSO 登录页。在这里登录只会进 SSO 自助页（`sso-self`），之后又是一遍退出，于是反复要求登录。0.4.7 以前 Relecture 直接打开 `#/home`，网关 cookie 一过期就会陷入这个循环；0.4.8 起改从根地址进。手动登录前，还会先清空登录窗口里留下的 cookie 和存储。
- **JWT 过期时不一定跳转**：有的接口（实测 `course_vod_urls_new`、`list/termYear`、`getAiFunctionShow`）照常返回 200，内容是 `{"status": 10014, "message": "User json web token expired"}`。0.4.2 以前没认出这种情况：取录像地址得到空列表、报“这节课没有回放”，登录检查也误判为已登录。

## 接口（前缀 `/jy-application-resourcemanage`）

响应格式统一为 `{code, data, dataOk, message, ok, status, timestamp}`。

| 用途 | 方法与路径 | 关键字段 |
|---|---|---|
| 学期列表 | `GET /v1/list/termYear` | `id`、`acyeCode`（如 2026-2027）、`acteTerm`（1 秋季、2 春季、3 夏季）、`acteBeginDate`/`acteEndDate`（毫秒）、`currentTerm` |
| 我的课表（任一学期） | `GET /v1/myself/curriculum?acteId={学期 id}&courBeginTime=2025-09-15 00:00:00&courEndTime=2026-02-01 23:59:59&page.pageIndex=1&page.pageSize=1000` | `data.records[]`：每节课一条，`id`（节次 ID）、`teclId`、`subjName`、`teclTeacNames`、`vodDeleteStatus`。时间必须带时分秒，只写日期或传毫秒都报“服务内部异常”；`pageSize` 最大 1000 |
| 我的课程（当前学期） | `GET /v1/group_subject_vod_list/t-1?page.pageIndex=1&page.pageSize=50` | `data.records[]`：`teclId`（教学班 ID）、`subjName`、`teacNames`、`courTimes`（节次数） |
| 某门课的所有节次 | `GET /v1/subject_vod_list_new?page.pageIndex=1&page.pageSize=1000&teclIds={teclId}&schoolOpenStatusFlag=false` | `data.records[]`：`id`（节次 ID，后面叫 courseId）、`courBeginTime`、`courEndTime`、`weekNumber`、`vodStatus` |
| 某节课的视频地址 | `GET /v1/course_vod_urls_new?courseId={id}` | `data.courseVodViewList[]`：`url`（带 `auth_key` 签名的 MP4）、`viewNum`（机位）、`vodTime`（秒） |
| 某节课的 PPT 截图 | `GET /v1/course/ai/ppt?courseId={id}` | `data.docList[]`：`imageUrl`、`imageSeekTime`（在视频里的秒数）、`ocrText`、`textKeywordList` |
| 这节课有哪些 AI 结果 | `POST /v1/course/ai/getAiFunctionShow`，body `{"courseId": id}` | `pptShow`、`transferShow`（有转写）、`courseSummaryShow`（有概要） |
| 平台转写 | `GET /v1/course_vod_subtitle_with_keyword?courseId={id}` | `data.courseTransferEsDtoList[]`：`bg`/`ed`（毫秒）、`res`（文字） |
| 平台概要 | `GET /v1/course/ai/textSummary/{id}` | `data.summary.fullOverview`（全课概述）、`data.summary.documentSkims[]`（`overview` 小标题、`content`、`timeRanges` 秒）、`data.mindmap.nodes`（思维导图） |

## 往学期

“我的课程”只返回当前学期的课，网页端调用时也不带学期参数。往学期的课从“我的课表”按学期查出教学班，再用“某门课的所有节次”取节次，这一步不分学期。

**平台会删除旧回放**。2026-12-13 实测：2025 秋季学期 387 节里 177 节 `vodDeleteStatus=2`（已删除），删掉的是学期前半段；2024–2025 学年三个学期几乎全删了。被删的节不出现在“某门课的所有节次”里，也取不到视频地址。所以 Relecture 同步往学期时，跳过一节回放都不剩的课；想留的课最好趁早获取。

## 视频

- 一节课有多个机位（`viewNum` 1/3/4/5 等），时长相同，都是 MP4。
- **每个机位都有自己的音轨，只有一个是讲课的麦克风**。实测一节课：机位 1 的平均音量约 -3 dB（讲课声音），机位 3、4 约 -50 dB（教室环境音），机位 5 是 -91 dB（静音）。哪个机位有声音可能随教室变化，所以 Relecture 下载前取 20 秒测各机位的音量，选最响的那个。先测录像正中间；太安静就依次测 30%、70%、10%、90% 等 9 个位置，任何一处够响就停。9 处全都很安静、而且每个机位都至少读成功过一次，才报“这节课的录像没有声音”；有机位一直读不出来时报“读取录像失败”。只测正中间一处会误判：2026-11-25 18:00 那节中间很安静，60%–75% 处有讲话。
- **有声音不等于有人讲课**。2026-12-11 实测有 8 节录像音量够、能通过上面的检测，但 Whisper 的语音检测（VAD）在里面找不到人说话，转写出来是空的，平台也没有给这几节生成文字稿。Relecture 把这种节标为“录像里没有识别到说话”，和“录像没有声音”一样不算待获取，也不挡课程概况。
- 视频服务器每个连接大约 1.3 MB/s。MP4 的音频和视频交错存放，抽音轨也得把整个文件读完。所以 Relecture 先用 12 个连接分段并行下载（一节 840 MB 的课约 3 分钟），再在本地直接拷出音轨（原本就是 16 kHz 单声道 AAC，不用重新编码），然后删掉视频。
- 视频地址里的 `auth_key` 由接口实时签发，Relecture 每次下载前重新调用接口取地址，不保存旧地址。

## 录像和课表的时间关系

2026-12-03 用已完成的 27 节文字稿核对：录像比课表长约 10 分钟（45 分钟的课录 55 分钟），课前、课后各多录约 5 分钟。

- 当天第一节课：录像开头 5 分钟基本没有讲话（上课前的教室）。
- 连堂课：老师常常不休息、接着讲，前一节录像最后 5 分钟和后一节录像开头 5 分钟是同一段话，两边的平台转写几乎逐字相同。
- 当天最后一节：录像结尾 5 分钟基本没有讲话。

所以“只转写上课时间”这个开关不能简单按课表两头各切 5 分钟：录像结尾一律切掉（连堂时下一节录像里有这段，不连堂时是下课后）；录像开头只在当天第一节切掉，连堂时保留，因为这段课间的讲话只有这里有。录像开始时间接口里没有给，按“录像以课表时间为中心”推算。

平台把每 45 分钟的一节当成一条“课”，各有各的录像。Relecture 把同一门课同一天、间隔不超过 30 分钟的几节合成“一次课”：列表里一行，阅读页连着显示，课程事项和概要按整次课提取。合并时每节只保留到下一节开始为止（两节课表开始时间之差，一般是 50 分钟），重叠的那几分钟只算在后一节里；后一节没有文字稿时不切。

## 实测耗时（M4，2026-12-03）

一节 55 分钟的课：下载约 3 分钟，本机 `whisper-large-v3-turbo` 转写约 7.5 分钟，产出约 1.3 万字。

2026-12-04 换成 Homebrew 的 whisper.cpp（同一个模型的 ggml 版本，Metal，贪心解码，开 Silero 语音检测）：同一节课转写约 3 分钟，和 mlx-whisper 的文字约 95% 一致，漏字更少。不开语音检测时，课前没人的 5 分钟每 30 秒会编出一句“好”或“谢谢大家”。

## 平台自带的 AI 结果

- 教学班的 AI 配置（`GET /v1/tecl-ai-show-config/{teclId}`）里列了 PPT、实时语音转写、点播语音转写、课程概要、知识点思维导图、AI 字幕精校。
- 但每节课是否真的生成了，要看 `getAiFunctionShow`。2026-12-03 查了 5 门课共 120 节：58 节有转写和概要，62 节没有（主要是近几周的课），`transcript/optimize/tasks` 里的任务停在“初始化”。
- 平台转写里有不少单独的“嗯，”“呃，”，Relecture 导入时会去掉。
- Relecture 的策略：同步课程时顺便查每节课有没有平台转写。有的直接导入转写、概要、思维导图（约 1 秒）；没有的才下载视频，在本机转写。

## 课堂 PPT

节次列表上带“AI”标记的课，平台已经做了 PPT 切片和 OCR：每张幻灯片有截图、出现的时间点和识别出的文字。这对后面的总结很有用：转写稿加上幻灯片文字，比只用转写稿准确，专有名词尤其明显。

## 还没确认

- SSO 会话能保持多久（决定多久需要重新弹窗登录）。
- 平台自带字幕什么情况下会有（老师开启？）。
