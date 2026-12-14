// One course: its actions, the course overview, and every class with what state its text is in.
// Mirrors viewCourse() in relecture/web/app.js.

import SwiftUI

/// 0/1 from SQLite or true/false from Python: either way a Bool.
struct Flag: Decodable {
    let on: Bool
    init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if let b = try? c.decode(Bool.self) { on = b } else { on = (try? c.decode(Int.self)) ?? 0 != 0 }
    }
}

/// When a period was held: enough to write "第 3 周，9月16日 08:00–09:35".
protocol ClassTime {
    var week: Int? { get }
    var begin_time: String? { get }
    var end_time: String? { get }
}

struct Lesson: Decodable, Identifiable, ClassTime {
    let id: Int
    let week: Int?
    let begin_time: String?
    let end_time: String?
    let has_video: Flag
    let status: String
    let progress: Double?
    let error: String?
    let source: String?
    let span_start: Double?
    let span_end: Double?
    let ai_status: String?
    let ai_error: String?
    let has_points: Flag
    let has_polished: Flag
    let has_text: Flag
    let fresh: Flag
    let cls: Int
    let remaining: Double?

    var video: Bool { has_video.on }
    var text: Bool { has_text.on }
    /// "获取" gets each period of a class that has no text yet.
    var canGet: Bool { video && !text && ["new", "error"].contains(status) }
    var running: Bool { Lesson.running.contains(status) }
    var aiBusy: Bool { Lesson.aiBusy.contains(ai_status ?? "") }

    static let running = ["queued", "login", "audio", "downloaded", "model", "transcribing"]
    static let aiBusy = ["queued", "polishing", "summarizing", "digesting"]
}

struct Ref: Decodable, Hashable {
    let lesson: Int
    let start: Double
    let begin_time: String?
}

struct OverviewItem: Decodable, Hashable {
    let text: String
    let refs: [Ref]
}

struct Overview: Decodable {
    let overview: [String: [OverviewItem]]?
    let status: String?
    let error: String?
    let stale: Bool
    let missing: Int
    let ready: Bool

    enum CodingKeys: String, CodingKey { case overview, status, error, stale, missing, ready }

    /// Any key of the stored overview, which also carries bookkeeping such as `classes` (a count).
    struct Key: CodingKey {
        let stringValue: String
        init(stringValue: String) { self.stringValue = stringValue }
        var intValue: Int? { nil }
        init?(intValue: Int) { nil }
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        status = c.opt(.status)
        error = c.opt(.error)
        stale = c.opt(.stale) ?? false
        missing = c.opt(.missing) ?? 0
        ready = c.opt(.ready) ?? false
        // Only the sections the card shows are read.
        if let o = try? c.nestedContainer(keyedBy: Key.self, forKey: .overview) {
            var sections: [String: [OverviewItem]] = [:]
            for (key, _) in OverviewCard.sections {
                sections[key] = o.opt(Key(stringValue: key)) ?? []
            }
            overview = sections
        } else {
            overview = nil
        }
    }
}

// MARK: - Formatting (same wording as the web interface)

func monthDay(_ t: String?) -> String {
    guard let t, t.count >= 10, let m = Int(t.dropFirst(5).prefix(2)), let d = Int(t.dropFirst(8).prefix(2)) else { return "" }
    return "\(m)月\(d)日"
}

func clock(_ t: String?) -> String {
    guard let t, t.count >= 16 else { return "" }
    return String(t.dropFirst(11).prefix(5))
}

func fmtTs(_ s: Double) -> String {
    let s = Int(s)
    let h = s / 3600, m = (s % 3600) / 60, sec = s % 60
    return (h > 0 ? "\(h):" : "") + String(format: "%02d:%02d", m, sec)
}

private func fmtLeft(_ sec: Double) -> String {
    let m = max(1, Int((sec / 60).rounded()))
    if m < 60 { return "约 \(m) 分钟" }
    return "约 \(m / 60) 小时" + (m % 60 > 0 ? " \(m % 60) 分钟" : "")
}

func fmtWhen(_ ls: [some ClassTime]) -> String {
    let first = ls[0]
    let end = ls.count > 1 ? "–\(clock(ls[ls.count - 1].end_time))" : ""
    let date = first.begin_time.map { _ in "\(monthDay(first.begin_time)) \(clock(first.begin_time))\(end)" } ?? ""
    if let week = first.week { return "第 \(week) 周，\(date)" }
    return date
}

private func byClass(_ lessons: [Lesson]) -> [[Lesson]] {
    var out: [[Lesson]] = []
    for l in lessons {
        if let last = out.last, last[0].cls == l.cls { out[out.count - 1].append(l) } else { out.append([l]) }
    }
    return out
}

/// What one period's text is doing, as a line under the class.
struct PeriodState: Equatable {
    enum Tone { case plain, done, running, error }
    var text: String
    var tone: Tone
    var note: String = ""       // ", 已整理" and the like, after a done line
    var noteIsError = false
    var progress: Double? = nil // nil: no bar
    var indeterminate = false

    static let statusName = ["queued": "排队中", "audio": "下载音频", "downloaded": "等待转写",
                             "model": "下载语音模型", "transcribing": "转写中"]

    init(text: String, tone: Tone) { self.text = text; self.tone = tone }

    init(_ l: Lesson) {
        switch l.status {
        case "error":
            self.init(text: l.error ?? "失败", tone: .error)
        case "silent":
            self.init(text: l.error ?? "录像没有声音", tone: .plain)
        case "done":
            let label: String
            if l.source == "platform" { label = "平台已转写" }
            else if l.span_end == nil { label = "本机已转写" }
            else { label = (l.span_start ?? 0) > 0 ? "本机已转写（只含上课时间）" : "本机已转写（不含下课后）" }
            self.init(text: label, tone: .done)
            switch l.ai_status {
            case "queued": note = "，等待整理"
            case "polishing": note = "，正在润色"
            case "summarizing": note = "，正在生成概要"
            case "digesting": note = "，正在提取课程事项"
            case "error": note = "，整理失败"; noteIsError = true
            default: note = l.has_points.on ? "，已整理" : (l.has_polished.on ? "，已润色" : "")
            }
        case "login":
            self.init(text: "等待登录", tone: .running)
        case let s where Lesson.running.contains(s):
            let waiting = ["queued", "downloaded"].contains(s)
            let p = waiting || l.progress == nil ? 0 : l.progress!
            let pct = ["queued", "downloaded", "model"].contains(s) ? "" : " \(Int((p * 100).rounded()))%"
            let left = l.remaining.map { "，还剩\(fmtLeft($0))" } ?? ""
            self.init(text: "\(PeriodState.statusName[s] ?? s)\(pct)\(left)", tone: .running)
            progress = p
            indeterminate = s == "queued" || s == "model"
        default:
            self.init(text: l.video ? "" : "没有回放", tone: .plain)
        }
    }
}

// MARK: - Page

@MainActor @Observable
final class CoursePage {
    var lessons: [Lesson] = []
    var overview: Overview?
    var loaded = false
    /// Periods transcribed under the other "只转写上课时间" setting, offered for redoing.
    var stale: [Int] = []

    var classes: [[Lesson]] { byClass(lessons) }
    var ready: [Lesson] { lessons.filter(\.canGet) }
    /// Classes with text, none of it still coming in or being organized, and not organized yet.
    var toOrganize: [Lesson] {
        classes
            .filter { ls in ls.contains(where: \.text) && !ls.contains { $0.running || $0.aiBusy } }
            .filter { ls in ls.contains { $0.text && (!$0.has_points.on || !$0.has_polished.on) } }
            .flatMap { $0 }
    }
    var busy: Bool {
        overview?.status == "busy" || lessons.contains { $0.running || $0.aiBusy }
    }

    static func classCount(_ ls: [Lesson]) -> Int { Set(ls.map(\.cls)).count }
}

struct CourseView: View {
    let courseID: Int
    @Environment(Store.self) private var store
    @State private var page = CoursePage()
    @State private var poll = 0  // bump to reload and poll again after an action

    private var course: Course? { store.courses.first { $0.id == courseID } }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                header
                actions
                notices
                if let ov = page.overview { OverviewCard(ov: ov) }
                if page.loaded { classList }
            }
            .padding(28)
            .frame(maxWidth: 980, alignment: .leading)
            .frame(maxWidth: .infinity)
        }
        .navigationTitle(course?.name ?? "")
        .task(id: poll) { await pollLoop() }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(course?.name ?? "").font(.largeTitle.weight(.semibold))
            if let t = course?.teachers, !t.isEmpty {
                Text(t).foregroundStyle(.secondary)
            }
        }
    }

    private var actions: some View {
        let ready = page.ready, org = page.toOrganize, ov = page.overview
        return GlassEffectContainer {
            HStack(spacing: 10) {
                Button("全部获取（\(CoursePage.classCount(ready))）") { act { try await transcribe(ready.map(\.id)) } }
                    .buttonStyle(.glassProminent)
                    .disabled(ready.isEmpty)
                Button("整理（\(CoursePage.classCount(org))）") {
                    act { _ = try await store.call("organize", method: "POST", body: ["ids": org.map(\.id)]) }
                }
                .buttonStyle(.glass)
                .disabled(org.isEmpty)
                Button("课程事项汇总") { store.path.append(.points(courseID)) }
                    .buttonStyle(.glass)
                    .disabled(!page.lessons.contains { $0.has_points.on })
                Button(ov?.overview != nil ? "重新生成课程概况" : "生成课程概况") {
                    act { _ = try await store.call("courses/\(courseID)/overview", method: "POST") }
                }
                .buttonStyle(.glass)
                .disabled(!(ov?.ready ?? false) || ov?.status == "busy")
                Spacer(minLength: 12)
                Toggle("只转写上课时间", isOn: Binding(get: { course?.trim ?? false }, set: setTrim))
                    .toggleStyle(.switch)
                    .help("不转下课后多录的几分钟，以及当天第一节课前的几分钟。")
                    .fixedSize()
            }
            .controlSize(.large)
        }
    }

    @ViewBuilder private var notices: some View {
        if page.lessons.contains(where: { $0.status == "login" }) {
            Notice(text: "ECNU 登录已过期，登录后接着获取。") {
                Button("登录") { Task { await store.login(); poll += 1 } }
                    .disabled(store.session.logging_in)
            }
        }
        if !page.stale.isEmpty {
            Notice(text: "\(page.stale.count) 节课是按之前的设置转写的，要重新转写吗？") {
                Button("不用") { page.stale = [] }
                Button("重新转写") {
                    let ids = page.stale
                    page.stale = []
                    act { _ = try await store.call("transcribe", method: "POST", body: ["ids": ids, "local": true]) }
                }
            }
        }
    }

    private var classList: some View {
        VStack(spacing: 0) {
            ForEach(Array(page.classes.enumerated()), id: \.element[0].id) { i, ls in
                if i > 0 { Divider().padding(.leading, 56) }
                ClassRow(number: i + 1, lessons: ls, open: { store.path.append(.lesson($0)) },
                         get: { ids in act { try await transcribe(ids) } })
            }
        }
        .padding(.vertical, 6)
        .background(.background.secondary, in: .rect(cornerRadius: 16))
    }

    // MARK: actions

    private func transcribe(_ ids: [Int]) async throws {
        _ = try await store.call("transcribe", method: "POST", body: ["ids": ids])
    }

    /// Runs an action, then reloads the page and keeps polling while anything is in progress.
    private func act(_ action: @escaping () async throws -> Void) {
        Task {
            await store.run(action)
            poll += 1
        }
    }

    private func setTrim(_ trim: Bool) {
        act {
            _ = try await store.call("courses/\(courseID)", method: "PUT", body: ["trim": trim])
            if let i = store.courses.firstIndex(where: { $0.id == courseID }) { store.courses[i].trim = trim }
            page.stale = page.lessons
                .filter { $0.status == "done" && $0.source == "local" && ($0.span_end != nil) != trim }
                .map(\.id)
        }
    }

    private func load() async {
        await store.run {
            async let lessons: [Lesson] = store.get("courses/\(courseID)/lessons")
            async let ov: Overview = store.get("courses/\(courseID)/overview")
            page.lessons = try await lessons
            page.overview = try await ov
        }
        page.loaded = true
    }

    private func pollLoop() async {
        await load()
        if !store.refreshed.contains(courseID) && store.session.logged_in {
            store.refreshed.insert(courseID)
            Task {
                // Picks up transcripts the platform produced since the last sync.
                let data = try? await store.call("courses/\(courseID)/refresh", method: "POST")
                if let data, (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["changed"] as? Bool == true {
                    poll += 1
                }
            }
        }
        while page.busy && !Task.isCancelled {
            try? await Task.sleep(for: .seconds(2))
            if Task.isCancelled { return }
            await load()
        }
        await store.loadCourses()  // the sidebar's counts
    }
}

struct Notice<Actions: View>: View {
    let text: String
    @ViewBuilder let actions: Actions

    var body: some View {
        HStack {
            Text(text)
            Spacer()
            actions
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 10)
        .glassEffect(.regular.tint(.yellow.opacity(0.25)), in: .rect(cornerRadius: 14))
    }
}

struct ClassRow: View {
    let number: Int
    let lessons: [Lesson]
    let open: (Int) -> Void
    let get: ([Int]) -> Void

    private var states: [PeriodState] { lessons.map(PeriodState.init) }

    var body: some View {
        HStack(alignment: .center, spacing: 16) {
            Text("\(number)")
                .font(.callout.monospacedDigit().weight(.medium))
                .foregroundStyle(.secondary)
                .frame(width: 28)
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 8) {
                    Text(fmtWhen(lessons)).font(.body.weight(.medium))
                    if lessons.contains(where: { $0.fresh.on && $0.status == "done" }) {
                        Text("新")
                            .font(.caption2.weight(.semibold))
                            .padding(.horizontal, 5).padding(.vertical, 1)
                            .background(.tint, in: Capsule())
                            .foregroundStyle(.white)
                    }
                }
                stateLines
            }
            Spacer(minLength: 12)
            buttons
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
    }

    @ViewBuilder private var stateLines: some View {
        let states = states
        if states.allSatisfy({ $0 == states[0] }) {
            StateLine(state: states[0])
        } else {
            ForEach(Array(states.enumerated()), id: \.offset) { i, s in
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text("第\(i + 1)节").foregroundStyle(.secondary)
                    StateLine(state: s.text.isEmpty ? PeriodState(text: "未转写", tone: .plain) : s)
                }
                .font(.callout)
            }
        }
    }

    @ViewBuilder private var buttons: some View {
        if lessons.contains(where: { $0.video && $0.status != "silent" }) {
            let shown = lessons.first(where: \.text)
            let toGet = lessons.filter(\.canGet)
            HStack(spacing: 8) {
                if let shown {
                    Button("查看") { open(shown.id) }
                        .buttonStyle(.glass)
                }
                if !toGet.isEmpty && shown == nil {
                    Button("获取") { get(toGet.map(\.id)) }.buttonStyle(.glassProminent)
                } else {
                    Button("获取") { get(toGet.map(\.id)) }.buttonStyle(.glass).disabled(toGet.isEmpty)
                }
            }
        }
    }
}

struct StateLine: View {
    let state: PeriodState

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("\(Text(state.text).foregroundStyle(color))\(Text(state.note).foregroundStyle(state.noteIsError ? Color.red : Color.secondary))")
                .font(.callout)
            if let p = state.progress {
                if state.indeterminate { ProgressView().progressViewStyle(.linear).frame(maxWidth: 220) }
                else { ProgressView(value: p).frame(maxWidth: 220) }
            }
        }
    }

    private var color: Color {
        switch state.tone {
        case .plain: .secondary
        case .done: .green
        case .running: .accentColor
        case .error: .red
        }
    }
}

// MARK: - Course overview

struct OverviewCard: View {
    let ov: Overview
    @Environment(Store.self) private var store
    @State private var open = true

    static let sections = [("grading", "成绩构成"), ("regular", "平时分"), ("exam", "考试"), ("attendance", "考勤"),
                           ("interaction", "课堂互动"), ("homework", "作业"), ("habits", "老师的要求和习惯")]

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if ov.status == "busy" {
                Text("正在生成课程概况…").foregroundStyle(.secondary)
            } else if ov.status == "error" {
                Text("生成课程概况失败：\(ov.error ?? "")").foregroundStyle(.red)
            } else if ov.stale {
                Notice(text: (ov.missing > 0 ? "有 \(ov.missing) 次课还没整理，" : "课程事项有变化，") + "课程概况可能过时了。") {
                    EmptyView()
                }
            }
            if let o = ov.overview {
                DisclosureGroup(isExpanded: $open) {
                    Grid(alignment: .topLeading, horizontalSpacing: 20, verticalSpacing: 12) {
                        ForEach(Self.sections, id: \.0) { key, title in
                            GridRow {
                                Text(title).foregroundStyle(.secondary).gridColumnAlignment(.trailing)
                                items(o[key] ?? [])
                            }
                        }
                    }
                    .padding(.top, 10)
                } label: {
                    Text("课程概况").font(.title3.weight(.semibold))
                }
                .padding(16)
                .background(.background.secondary, in: .rect(cornerRadius: 16))
            }
        }
    }

    @ViewBuilder private func items(_ list: [OverviewItem]) -> some View {
        if list.isEmpty {
            Text("没有提到").foregroundStyle(.tertiary)
        } else {
            VStack(alignment: .leading, spacing: 6) {
                ForEach(list, id: \.self) { item in
                    VStack(alignment: .leading, spacing: 2) {
                        Text(item.text).textSelection(.enabled)
                        HStack(spacing: 10) {
                            ForEach(item.refs, id: \.self) { r in
                                Button("\(monthDay(r.begin_time)) \(fmtTs(r.start))") {
                                    store.path.append(.lesson(r.lesson, t: r.start))
                                }
                                .buttonStyle(.link)
                                .font(.caption.monospacedDigit())
                            }
                        }
                    }
                }
            }
        }
    }
}
