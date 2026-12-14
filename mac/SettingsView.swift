// Settings, as a sheet over the window. Mirrors viewSettings() in relecture/web/app.js.

import AppKit
import SwiftUI

struct SettingsView: View {
    @Environment(Store.self) private var store
    @Environment(\.dismiss) private var dismiss
    @State private var loaded = false
    @State private var asrMode = "local"
    @State private var localModel = ""
    @State private var asrBase = ""
    @State private var asrKey = ""
    @State private var asrHasKey = false
    @State private var asrModel = ""
    @State private var trimDefault = false
    @State private var autoFetch = true
    @State private var llmBase = ""
    @State private var llmKey = ""
    @State private var llmHasKey = false
    @State private var llmModel = ""
    @State private var ecnuCustom = false
    /// ChatECNU's chat models and the model each runs on, read from its docs.
    @State private var ecnuModels: [EcnuModel] = []
    @State private var auto = true
    @State private var kinds: Set<String> = []
    @State private var icon = "macos"
    @State private var status: (text: String, error: Bool)?
    @State private var testing = false
    @State private var importing = false
    @State private var confirm: Confirm?

    static let presets = [("https://chat.ecnu.edu.cn/open/api/v1", "ecnu-plus", "ChatECNU"),
                          ("https://api.openai.com/v1", "gpt-4o-mini", "OpenAI"),
                          ("https://api.deepseek.com/v1", "deepseek-chat", "DeepSeek")]
    static let kindNames = [("考勤", "考勤点名"), ("互动", "课堂互动"), ("作业", "作业要求"), ("考试", "考试"), ("通知", "课程通知")]
    static let icons = [("macos", "macOS"), ("fluent", "Windows"), ("m1", "Material 1"), ("m2", "Material 2"), ("m3", "Material 3")]

    var body: some View {
        Form {
            Section("转写") {
                Picker("方式", selection: $asrMode) {
                    Text("本机 Whisper").tag("local")
                    Text("在线接口").tag("api")
                }
                .pickerStyle(.radioGroup)
                if asrMode == "local" {
                    TextField("模型", text: $localModel)
                } else {
                    TextField("Base URL", text: $asrBase, prompt: Text("https://api.openai.com/v1"))
                    SecureField("API Key", text: $asrKey, prompt: Text(asrHasKey ? "已保存" : ""))
                    TextField("模型", text: $asrModel)
                }
                VStack(alignment: .leading, spacing: 2) {
                    Toggle("只转写上课时间", isOn: $trimDefault)
                    Text("不转下课后多录的几分钟，以及当天第一节课前的几分钟。").font(.caption).foregroundStyle(.secondary)
                }
                VStack(alignment: .leading, spacing: 2) {
                    Toggle("自动获取新回放", isOn: $autoFetch)
                    Text("App 开着时，每两小时检查一次本学期有没有新回放，有就获取。").font(.caption).foregroundStyle(.secondary)
                }
            }
            Section("大模型") {
                Picker("服务", selection: preset) {
                    ForEach(Self.presets, id: \.2) { Text($0.2).tag($0.2) }
                    Text("自定义").tag("自定义")
                }
                TextField("Base URL", text: $llmBase)
                SecureField("API Key", text: $llmKey, prompt: Text(llmHasKey ? "已保存" : ""))
                if llmBase.hasPrefix("https://chat.ecnu.edu.cn/") {
                    Text("在 [chat.ecnu.edu.cn](https://chat.ecnu.edu.cn) 用学校账号登录，点左下角头像，选“我的令牌”，把 API Key 复制到上面。")
                        .font(.callout).foregroundStyle(.secondary)
                }
                if isECNU {
                    Picker("模型", selection: ecnuModel) {
                        ForEach(ecnuModels, id: \.id) { Text($0.id).tag($0.id) }
                        Text("其他模型").tag("")
                    }
                    if let m = ecnuModels.first(where: { !ecnuCustom && $0.id == llmModel }) {
                        Text(m.recommended ? "\(m.base)（推荐）" : m.base).font(.caption).foregroundStyle(.secondary)
                    }
                }
                if !isECNU || ecnuCustom {
                    TextField("模型", text: $llmModel)
                }
                Toggle("获取文字稿后自动整理", isOn: $auto)
                LabeledContent("课程事项") {
                    VStack(alignment: .leading, spacing: 4) {
                        ForEach(Self.kindNames, id: \.0) { k, label in
                            Toggle(label, isOn: Binding(get: { kinds.contains(k) },
                                                        set: { if $0 { kinds.insert(k) } else { kinds.remove(k) } }))
                                .toggleStyle(.checkbox)
                        }
                    }
                }
                HStack {
                    Button("测试连接") { test() }.disabled(testing)
                    if testing { ProgressView().controlSize(.small) }
                }
            }
            Section("图标") {
                HStack(spacing: 14) {
                    ForEach(Self.icons, id: \.0) { k, label in
                        Button { pickIcon(k) } label: {
                            VStack(spacing: 4) {
                                AsyncImage(url: store.asset("/static/icons/\(k).png")) { $0.resizable() } placeholder: { Color.clear }
                                    .frame(width: 56, height: 56)
                                Text(label).font(.caption)
                            }
                            .padding(6)
                            .background(icon == k ? Color.accentColor.opacity(0.18) : .clear, in: .rect(cornerRadius: 12))
                        }
                        .buttonStyle(.plain)
                    }
                }
            }
            Section("界面") {
                Picker("界面", selection: Binding(get: { "glass" }, set: { if $0 == "web" { Glass.send("web:/settings") } })) {
                    Text("Material").tag("web")
                    Text("Liquid Glass").tag("glass")
                }
                .pickerStyle(.segmented)
                .labelsHidden()
            }
            if store.session.logged_in {
                Section("学校账号") {
                    Button("退出登录") {
                        Task {
                            await store.run { _ = try await store.call("logout", method: "POST") }
                            await store.loadSession()
                        }
                    }
                }
            }
            Section("数据") {
                HStack {
                    Button("导出到文件") { exportData() }
                    Button("从文件导入") { importData() }.disabled(importing)
                    if importing { ProgressView().controlSize(.small) }
                    Spacer()
                    Button("清除所有数据", role: .destructive) { clearData() }
                }
            }
        }
        .formStyle(.grouped)
        .disabled(!loaded)
        .frame(minWidth: 600, idealWidth: 640, minHeight: 640, idealHeight: 760)
        .safeAreaInset(edge: .bottom) {
            HStack {
                if let status {
                    Text(status.text).foregroundStyle(status.error ? Color.red : Color.secondary).lineLimit(2)
                }
                Spacer()
                Button("关闭") { dismiss() }.keyboardShortcut(.cancelAction)
                Button("保存") { save() }.keyboardShortcut(.defaultAction).buttonStyle(.borderedProminent)
            }
            .padding(16)
            .background(.bar)
        }
        .confirming($confirm)
        .task { await load() }
    }

    private var isECNU: Bool { llmBase.hasPrefix("https://chat.ecnu.edu.cn/") && !ecnuModels.isEmpty }

    /// One of ChatECNU's models, or "" for a name typed in.
    private var ecnuModel: Binding<String> {
        Binding(get: { ecnuCustom ? "" : llmModel },
                set: { v in
                    ecnuCustom = v.isEmpty
                    if v.isEmpty { if ecnuModels.contains(where: { $0.id == llmModel }) { llmModel = "" } }
                    else { llmModel = v }
                })
    }

    private var preset: Binding<String> {
        Binding(get: { Self.presets.first { $0.0 == llmBase }?.2 ?? "自定义" },
                set: { name in
                    guard let p = Self.presets.first(where: { $0.2 == name }) else { return }
                    llmBase = p.0
                    llmModel = p.1
                    ecnuCustom = false
                })
    }

    // MARK: actions

    private func show(_ text: String, error: Bool = false) { status = (text, error) }

    private func attempt(_ action: () async throws -> Void) async -> Bool {
        do { try await action(); return true } catch { show(error.localizedDescription, error: true); return false }
    }

    private func load() async {
        _ = await attempt {
            let s = try await store.object("settings")
            let asr = s["asr"] as? [String: Any] ?? [:], llm = s["llm"] as? [String: Any] ?? [:]
            let ui = s["ui"] as? [String: Any] ?? [:]
            asrMode = asr["mode"] as? String ?? "local"
            localModel = asr["local_model"] as? String ?? ""
            asrBase = asr["base_url"] as? String ?? ""
            asrHasKey = asr["has_key"] as? Bool ?? false
            asrModel = asr["model"] as? String ?? ""
            trimDefault = asr["trim_to_class"] as? Bool ?? false
            autoFetch = asr["auto_fetch"] as? Bool ?? true
            llmBase = llm["base_url"] as? String ?? ""
            llmHasKey = llm["has_key"] as? Bool ?? false
            llmModel = llm["model"] as? String ?? ""
            if let data = try? await store.call("settings/ecnu-models") {
                ecnuModels = (try? JSONDecoder().decode([EcnuModel].self, from: data)) ?? []
            }
            ecnuCustom = !ecnuModels.contains { $0.id == llmModel }
            auto = llm["auto"] as? Bool ?? true
            kinds = Set(llm["kinds"] as? [String] ?? [])
            icon = ui["icon"] as? String ?? "macos"
            asrKey = ""
            llmKey = ""
            loaded = true
        }
    }

    private func collect() -> [String: Any] {
        var asr: [String: Any] = ["mode": asrMode, "local_model": localModel, "base_url": asrBase, "model": asrModel,
                                  "trim_to_class": trimDefault, "auto_fetch": autoFetch]
        var llm: [String: Any] = ["base_url": llmBase, "model": llmModel, "auto": auto,
                                  "kinds": Self.kindNames.map(\.0).filter(kinds.contains)]
        // A blank key field keeps the saved key.
        if !asrKey.isEmpty { asr["api_key"] = asrKey }
        if !llmKey.isEmpty { llm["api_key"] = llmKey }
        return ["asr": asr, "llm": llm]
    }

    private func save() {
        Task {
            if await attempt({ _ = try await store.call("settings", method: "PUT", body: collect()) }) {
                await load()
                show("已保存")
            }
        }
    }

    private func test() {
        testing = true
        Task {
            defer { testing = false }
            if await attempt({
                _ = try await store.call("settings", method: "PUT", body: collect())
                _ = try await store.call("settings/test-llm", method: "POST")
            }) {
                show("连接正常")
            }
        }
    }

    private func pickIcon(_ k: String) {
        icon = k
        Task { _ = await attempt { _ = try await store.call("settings", method: "PUT", body: ["ui": ["icon": k]]) } }
    }

    private func exportData() {
        let f = DateFormatter()
        f.dateFormat = "yyyy-MM-dd"
        Task { await store.saveFile("export", name: "Relecture-\(f.string(from: Date())).relecture", fail: { show($0, error: true) }) }
    }

    private func importData() {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.init(filenameExtension: "relecture") ?? .data]
        guard panel.runModal() == .OK, let url = panel.url else { return }
        confirm = Confirm(text: "用文件里的课程、文字稿和整理结果替换这台 Mac 上现有的内容，设置也换成文件里的。文件里没有 API Key 和学校登录，导入后要重新填 Key、重新登录。",
                          ok: "导入") {
            importing = true
            Task {
                defer { importing = false }
                if await attempt({ _ = try await store.call("import", method: "POST", raw: try Data(contentsOf: url)) }) {
                    await restart()
                }
            }
        }
    }

    private func clearData() {
        confirm = Confirm(text: "删除所有课程、文字稿、整理结果和下载的录音，并退出登录。设置、Key 和语音模型保留。删除后无法恢复。", ok: "清除") {
            Task {
                if await attempt({ _ = try await store.call("clear", method: "POST") }) { await restart() }
            }
        }
    }

    /// After the data was replaced or cleared: start over from the course list.
    private func restart() async {
        store.path = []
        store.refreshed = []
        await store.loadSession()
        await store.loadCourses()
        dismiss()
    }
}

/// How the app works, shown once per explainer version and from the toolbar.
struct IntroView: View {
    @Environment(\.dismiss) private var dismiss

    static let version = 12  // INTRO_VERSION in app.js

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    Text("怎么用").font(.title.weight(.semibold))
                    Text("同一天连着上的几节算一次课，在列表里合成一行。每节的文字稿有两种来源：线上文字稿由学校平台自动生成；本机转写在这台 Mac 上完成，录音不上传，每节大约 6 到 11 分钟，第一次会先下载约 1.6 GB 的语音模型。")
                    entry("往学期", "课程栏上方可以选学期。选一个还没获取过的往学期，会自动拉取那学期的课。“同步课程”只同步当前选中的学期。平台会陆续删除旧回放，回放全被删掉的课不会出现，想留的课最好早点获取。")
                    entry("自动获取新回放", "App 开着时，每两小时检查一次本学期有没有新回放，有就获取；开着自动整理时，获取完接着整理。点“同步课程”时也会获取新出现的回放。只获取已经在列表里的课，可以在设置里关掉。自动获取的课会在课程栏和课程页上标出来，打开看过后标记消失。")
                    entry("搜索", "右上角的搜索框会搜所有学期的文字稿和课程事项。输入几个词并用空格隔开时，只列出同时包含这几个词的段落。点时间可以跳到文字稿里的对应位置。")
                    entry("失败重试", "获取或整理失败的课，App 开着时每两小时自动重试一次。每次打开 App 后，同一节最多重试 3 次。")
                    entry("没有上课", "录像没有声音，或者只录到零星几句杂音（每分钟不到 30 个字），这节就算没有上课：不保留文字稿，也不整理。本机转写时，声音最大的机位如果没录到讲课，会换下一个有声音的机位再转一次。线上文字稿只有杂音时，改在本机转写，也按这个办法换机位。")
                    entry("获取", "每节有线上文字稿就导入，没有就在本机转写。“全部获取”把这门课还没获取的课都排进队列；课程栏上方的“获取这学期全部”对这学期的所有课做同样的事。")
                    entry("整理", "用大模型处理这次课：", bullets: [
                        "每一节：改正错别字、同音字、专有名词和标点。线上文字稿也是语音识别出来的，同样会润色。原文都保留，阅读页可以切回原文。",
                        "概要：线上文字稿的那节用平台的概要，平台没有时才写一份；本机转写的那节由大模型写。",
                        "整次课：找出考勤、课堂互动、作业、考试和课程通知，每条带录像时间；有几节时再写一段概括。",
                    ], after: "打开设置里的“获取文字稿后自动整理”，文字稿一到就会整理。“课程事项汇总”按类别列出整门课的事项。")
                    entry("课程概况", "一门课里有文字稿的课都整理完后，根据各次课的课程事项写出这门课的要求：成绩构成、平时分怎么算、考试安排、考勤，以及老师的要求和习惯。开着自动整理时，课程事项一变就重新生成；关着时在课程页点“生成课程概况”。有课还没整理时，会提示概况可能过时。")
                    entry("课件", "平台会在上课时自动截下投屏画面。在阅读页点“课件”，按出现顺序看这次课的截图，重复的只留一张。点截图会跳到文字稿里的对应时刻，也可以把截图下载成 PDF。")
                    entry("切换文字稿", "在阅读页，每节旁边都可以在“线上”和“本机”之间切换，两份都会保留。切换后，这次课的课程事项和概括会重新生成。")
                    entry("只转写上课时间", "只影响本机转写。录像比课表长，课前和下课后各多录约 5 分钟：比如 18:00 到 18:45 的课，录像大约从 17:55 录到 18:50。打开后：", bullets: [
                        "下课后的 5 分钟一律不转。不连堂时，这段录的是下课后的教室；连堂时，这段话在下一节录像的开头也有。",
                        "课前的 5 分钟只在当天这门课的第一节不转。这时还没上课，转写慢，还容易凭空编出句子。",
                        "连堂时，后一节课前的 5 分钟是课间，老师常常接着讲，这段话只录在这里，所以保留。",
                    ], after: "每门课可以在课程页单独设置。")
                }
                .lineSpacing(3)
                .textSelection(.enabled)
                .padding(28)
            }
            HStack {
                Spacer()
                Button("知道了") { dismiss() }.keyboardShortcut(.defaultAction).buttonStyle(.borderedProminent)
            }
            .padding(16)
            .background(.bar)
        }
        .frame(width: 620, height: 680)
    }

    private func entry(_ title: String, _ text: String, bullets: [String] = [], after: String = "") -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title).font(.headline)
            Text(text)
            ForEach(bullets, id: \.self) { b in
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text("•")
                    Text(b)
                }
                .padding(.leading, 8)
            }
            if !after.isEmpty { Text(after) }
        }
    }
}

struct EcnuModel: Decodable {
    let id: String
    let base: String
    var recommended = false

    enum CodingKeys: String, CodingKey { case id, base, recommended }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        base = try c.decode(String.self, forKey: .base)
        recommended = (try? c.decode(Bool.self, forKey: .recommended)) ?? false
    }
}
