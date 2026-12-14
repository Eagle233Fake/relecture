// One class's text: every period's paragraphs with its slides beside them and its summary
// sections as headings, the class's course items, and the actions on its text.
// Mirrors viewLesson() in relecture/web/app.js.

import AppKit
import SwiftUI

extension KeyedDecodingContainer {
    /// The value when it is there and of the right type; nil otherwise.
    func opt<T: Decodable>(_ key: Key) -> T? { (try? decodeIfPresent(T.self, forKey: key)) ?? nil }
}

struct Segment: Decodable {
    let start: Double
    let end: Double
    let text: String

    enum CodingKeys: String, CodingKey { case start, end, text }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        start = c.opt(.start) ?? 0
        end = c.opt(.end) ?? start
        text = c.opt(.text) ?? ""
    }
}

struct SlideShot: Decodable {
    let t: Double
    let text: String
    let image: String?

    enum CodingKeys: String, CodingKey { case t, text, image }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        t = c.opt(.t) ?? 0
        text = c.opt(.text) ?? ""
        image = c.opt(.image)
    }
}

struct SummarySection: Decodable {
    let start: Double
    let title: String
    let content: String

    enum CodingKeys: String, CodingKey { case start, title, content }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        start = c.opt(.start) ?? 0
        title = c.opt(.title) ?? ""
        content = c.opt(.content) ?? ""
    }
}

struct Summary: Decodable {
    let overview: String?
    let sections: [SummarySection]?
}

struct Point: Decodable, Hashable {
    let kind: String
    let text: String
    let start: Double

    enum CodingKeys: String, CodingKey { case kind, text, start }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        kind = c.opt(.kind) ?? ""
        text = c.opt(.text) ?? ""
        start = c.opt(.start) ?? 0
    }
}

/// One period as /lessons/{id}/class gives it: the shown version of its text and what came of it.
struct ClassLesson: Decodable, Identifiable, ClassTime {
    let id: Int
    let course_id: Int?
    let course_name: String
    let week: Int?
    let begin_time: String?
    let end_time: String?
    let has_video: Flag
    let platform_text: Flag?
    let has_local: Bool
    let status: String
    let ai_status: String?
    let ai_error: String?
    let source: String?
    let transcript: [Segment]?
    let polished: [Segment]?
    let summary: Summary?
    let class_summary: Summary?
    let points: [Point]?
    let slides: [SlideShot]?

    var fetching: Bool { Lesson.running.contains(status) }
    var aiBusy: Bool { Lesson.aiBusy.contains(ai_status ?? "") }
    var hasPlatform: Bool { platform_text?.on ?? false }
    var versionName: String {
        (source == "platform" ? "线上文字稿" : "本机转写") + (polished != nil ? "，已润色" : "")
    }
}

/// Recognizer segments joined into paragraphs, the same way the web interface does.
func paragraphs(_ segs: [Segment]) -> [(start: Double, text: String)] {
    var out: [(start: Double, end: Double, text: String)] = []
    for s in segs {
        if var last = out.last, s.start - last.start < 60, last.text.count < 220, s.start - last.end < 3 {
            // Whisper rarely ends a short segment with punctuation; join with a comma.
            let ends = last.text.last.map { "，。？！、；：,.?!".contains($0) } ?? false
            last.text += (ends ? "" : "，") + s.text
            last.end = s.end
            out[out.count - 1] = last
        } else {
            out.append((s.start, s.end, s.text))
        }
    }
    return out.map { p in
        var text = p.text
        if let c = text.last, !"。？！.?!".contains(c) {
            if c == "，" || c == "," { text.removeLast() }
            text += "。"
        }
        return (p.start, text)
    }
}

private func seconds(_ t: String?) -> Double? {
    guard let t else { return nil }
    let f = DateFormatter()
    f.dateFormat = "yyyy-MM-dd HH:mm:ss"
    f.timeZone = .current
    return f.date(from: String(t.prefix(19)))?.timeIntervalSince1970
}

// MARK: - What the page shows, in order

enum ReaderItem: Identifiable {
    case head(lesson: ClassLesson, index: Int)
    case overview(lid: Int, text: String)
    case chapter(lid: Int, SummarySection)
    case row(lid: Int, index: Int, start: Double, text: String, pins: [SlideShot])

    var id: String {
        switch self {
        case .head(let l, _): "h\(l.id)"
        case .overview(let lid, _): "o\(lid)"
        case .chapter(let lid, let s): "c\(lid)-\(s.start)-\(s.title)"
        case .row(let lid, let i, _, _, _): "r\(lid)-\(i)"
        }
    }
}

/// A recording runs about 55 minutes but the next period starts 50 minutes later, and its
/// recording begins with the same last minutes. With the next period here, they are shown
/// there only: `cut` is where this period's own part ends, in seconds.
private func partItems(_ l: ClassLesson, original: Bool, cut: Double) -> [ReaderItem] {
    let own = { (x: Double) in x < cut }
    let text = (original || l.polished == nil ? l.transcript : l.polished) ?? []
    let paras = paragraphs(text.filter { own($0.start) })
    let slides = (l.slides ?? []).filter { own($0.t) && $0.image != nil }.sorted { $0.t < $1.t }
    let sections = (l.summary?.sections ?? []).filter { own($0.start) }.sorted { $0.start < $1.start }
    var out: [ReaderItem] = []
    var si = 0, ci = 0
    for (i, p) in paras.enumerated() {
        let until = i == paras.count - 1 ? Double.infinity : paras[i + 1].start
        var pins: [SlideShot] = []
        while si < slides.count && slides[si].t < until { pins.append(slides[si]); si += 1 }
        while ci < sections.count && sections[ci].start < until { out.append(.chapter(lid: l.id, sections[ci])); ci += 1 }
        out.append(.row(lid: l.id, index: i, start: p.start, text: p.text, pins: pins))
    }
    return out
}

// MARK: - Page

struct Jump: Equatable {
    let lid: Int
    let t: Double
    var flash = true
    var nonce = UUID()
}

struct Confirm: Identifiable {
    let id = UUID()
    let text: String
    let ok: String
    let action: () -> Void
}

extension View {
    /// Asks before an action, the way the web interface's confirm box does.
    func confirming(_ c: Binding<Confirm?>) -> some View {
        alert(c.wrappedValue?.text ?? "", isPresented: Binding(get: { c.wrappedValue != nil }, set: { if !$0 { c.wrappedValue = nil } }),
              presenting: c.wrappedValue) { item in
            Button(item.ok) { item.action() }
            Button("取消", role: .cancel) {}
        }
    }
}

struct LessonView: View {
    let lessonID: Int
    let jumpTo: Double?
    @Environment(Store.self) private var store
    @State private var ls: [ClassLesson] = []
    @State private var items: [ReaderItem] = []
    @State private var original = false
    @State private var auto = true
    @State private var poll = 0
    @State private var jump: Jump?
    @State private var flashed: String?
    @State private var top: String?
    @State private var confirm: Confirm?
    @State private var firstLoad = true

    private var l0: ClassLesson? { ls.first }
    private var several: Bool { ls.count > 1 }
    private var done: [ClassLesson] { ls.filter { $0.transcript != nil } }
    private var anyPolished: Bool { done.contains { $0.polished != nil } }
    private var busy: Bool { ls.contains(where: \.aiBusy) }
    private var fetching: Bool { ls.contains(where: \.fetching) }
    private var organized: Bool {
        !done.isEmpty && done.allSatisfy { $0.points != nil && $0.polished != nil }
            && (!several || done[0].class_summary != nil)
    }

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 14) {
                    if let l0 { header(l0).id("top") }
                    ForEach(items) { item in
                        itemView(item).id(item.id)
                    }
                }
                .scrollTargetLayout()
                .padding(28)
                .frame(maxWidth: 1080, alignment: .leading)
                .frame(maxWidth: .infinity)
            }
            .scrollPosition(id: $top, anchor: .top)
            .onChange(of: jump) { _, j in
                guard let j else { return }
                scroll(proxy, to: j)
                jump = nil
            }
        }
        .navigationTitle(l0?.course_name ?? "")
        .task(id: poll) { await pollLoop() }
        .confirming($confirm)
    }

    // MARK: head

    @ViewBuilder private func header(_ l0: ClassLesson) -> some View {
        let overview = several ? done.first?.class_summary?.overview : l0.summary?.overview
        VStack(alignment: .leading, spacing: 12) {
            Text(l0.course_name).font(.largeTitle.weight(.semibold))
            HStack(spacing: 12) {
                Text(several ? fmtWhen(ls) : fmtWhen(ls) + (l0.transcript != nil ? "，\(l0.versionName)" : ""))
                    .foregroundStyle(.secondary)
                if !several { VersionSwitch(l: l0, choose: { choose(l0, $0) }) }
            }
            if let overview, !overview.isEmpty {
                Text(overview).textSelection(.enabled).lineSpacing(3)
            }
            toolbar(l0)
            if let failed = ls.first(where: { $0.ai_status == "error" }) {
                HStack(spacing: 8) {
                    Text("整理失败：\(failed.ai_error ?? "")").foregroundStyle(.red)
                    if (failed.ai_error ?? "").contains("Key") {
                        Button("去设置") { store.showSettings = true }.buttonStyle(.link)
                    }
                }
            }
            if done.contains(where: { $0.points != nil }) { pointsBlock }
        }
        .padding(.bottom, 8)
    }

    private func toolbar(_ l0: ClassLesson) -> some View {
        let ids = done.map(\.id)
        return GlassEffectContainer {
            HStack(spacing: 10) {
                Button("下载文字稿") {
                    let file = "\(l0.course_name)-\((l0.begin_time ?? "").prefix(10)).txt"
                    Task { await store.saveFile("lessons/\(l0.id)/transcript.txt\(original ? "?original=1" : "")", name: file) }
                }
                .buttonStyle(.glass)
                .disabled(ids.isEmpty)
                Button(busy ? "正在整理…" : organized ? "重新整理" : "整理") {
                    let redo = organized
                    let go = { act { _ = try await store.call("organize", method: "POST", body: ["ids": ids, "redo": redo]) } }
                    if redo {
                        confirm = Confirm(text: "重新生成这次课的概要、课程事项和概括，润色过的文字稿不变。", ok: "重新整理", action: go)
                    } else { go() }
                }
                .buttonStyle(.glassProminent)
                .disabled(busy || fetching || ids.isEmpty)
                if ls.contains(where: { !($0.slides ?? []).isEmpty }) {
                    Button("课件") { store.path.append(.slides(l0.id)) }.buttonStyle(.glass)
                }
                if anyPolished {
                    Picker("", selection: Binding(get: { original }, set: setOriginal)) {
                        Text("润色后").tag(false)
                        Text("原始").tag(true)
                    }
                    .pickerStyle(.segmented)
                    .labelsHidden()
                    .fixedSize()
                }
            }
            .controlSize(.large)
        }
    }

    private var pointsBlock: some View {
        let points = done.flatMap { l in
            (l.points ?? []).map { (l: l, p: $0, label: several ? "第\((ls.firstIndex { $0.id == l.id } ?? 0) + 1)节 " : "") }
        }
        return VStack(alignment: .leading, spacing: 8) {
            if points.isEmpty {
                Text("这次课没有提到考勤、作业、考试等事项。").foregroundStyle(.secondary)
            } else {
                Grid(alignment: .leadingFirstTextBaseline, horizontalSpacing: 12, verticalSpacing: 8) {
                    ForEach(Array(points.enumerated()), id: \.offset) { _, x in
                        GridRow {
                            Text(x.p.kind)
                                .font(.caption.weight(.medium))
                                .padding(.horizontal, 8).padding(.vertical, 2)
                                .background(.tint.opacity(0.15), in: .capsule)
                            Button("\(x.label)\(fmtTs(x.p.start))") { jump = Jump(lid: x.l.id, t: x.p.start) }
                                .buttonStyle(.link)
                                .font(.callout.monospacedDigit())
                            Text(x.p.text).textSelection(.enabled)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                    }
                }
            }
        }
        .padding(16)
        .background(.background.secondary, in: .rect(cornerRadius: 16))
    }

    // MARK: body

    @ViewBuilder private func itemView(_ item: ReaderItem) -> some View {
        switch item {
        case .head(let l, let i):
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Text("第\(i + 1)节 \(clock(l.begin_time))").font(.title2.weight(.semibold))
                Text(l.transcript != nil ? l.versionName : "没有文字稿").foregroundStyle(.secondary)
                VersionSwitch(l: l, choose: { choose(l, $0) })
            }
            .padding(.top, 18)
        case .overview(_, let text):
            Text(text).textSelection(.enabled).lineSpacing(3).foregroundStyle(.secondary)
        case .chapter(_, let s):
            VStack(alignment: .leading, spacing: 6) {
                HStack(alignment: .firstTextBaseline, spacing: 10) {
                    Text(fmtTs(s.start)).font(.callout.monospacedDigit()).foregroundStyle(.secondary)
                    Text(s.title).font(.title3.weight(.semibold))
                }
                if !s.content.isEmpty { Text(s.content).foregroundStyle(.secondary).textSelection(.enabled) }
            }
            .padding(.top, 14)
        case .row(_, _, let start, let text, let pins):
            HStack(alignment: .top, spacing: 20) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(fmtTs(start)).font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                    Text(text).font(.system(size: 15)).lineSpacing(5).textSelection(.enabled)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                if !pins.isEmpty {
                    VStack(spacing: 10) { ForEach(Array(pins.enumerated()), id: \.offset) { _, s in Pin(slide: s) } }
                        .frame(width: 220)
                }
            }
            .padding(8)
            .background(flashed == item.id ? Color.accentColor.opacity(0.15) : .clear, in: .rect(cornerRadius: 10))
        }
    }

    // MARK: actions

    private func act(_ action: @escaping () async throws -> Void) {
        Task {
            await store.run(action)
            poll += 1
        }
    }

    /// What switching a period to the other version will do, said before it happens.
    private func switchText(_ l: ClassLesson, to: String) -> (String, String) {
        let rest = auto ? "，这次课的课程事项和概括会重新生成。" : "。点“整理”可以重新生成这次课的课程事项和概括。"
        if to == "local" && !l.has_local {
            let then = auto ? "转写完会自动润色、写概要，再重新生成这次课的课程事项和概括。" : "转写完点“整理”，润色、写概要并提取课程事项。"
            return ("这一节还没有本机转写，要先转写，需要几分钟。\(then)", "开始转写")
        }
        let which = to == "platform" ? "线上文字稿和平台的概要" : "本机转写的文字稿和概要"
        let what = auto ? "这一节显示润色后的\(which)，还没润色的会先润色" : "这一节显示\(which)"
        return ("切换后，\(what)\(rest)", "切换")
    }

    private func choose(_ l: ClassLesson, _ to: String) {
        let (text, ok) = switchText(l, to: to)
        confirm = Confirm(text: text, ok: ok) {
            act { _ = try await store.call("lessons/\(l.id)/use", method: "POST", body: ["source": to]) }
        }
    }

    private func setOriginal(_ want: Bool) {
        guard want != original else { return }
        // Keep the paragraph at the top of the window in view: the two texts differ in length.
        var keep: Jump?
        if let top, let item = items.first(where: { $0.id == top }), case .row(let lid, _, let start, _, _) = item {
            keep = Jump(lid: lid, t: start, flash: false)
        }
        Task {
            await store.run { _ = try await store.call("settings", method: "PUT", body: ["ui": ["original": want]]) }
            await load()
            if let keep { jump = keep }
        }
    }

    private func scroll(_ proxy: ScrollViewProxy, to j: Jump) {
        let rows = items.compactMap { item -> (String, Double)? in
            if case .row(let lid, _, let start, _, _) = item, lid == j.lid { return (item.id, start) }
            return nil
        }
        guard let row = rows.last(where: { $0.1 <= j.t + 1 }) ?? rows.first else { return }
        proxy.scrollTo(row.0, anchor: .top)
        guard j.flash else { return }
        flashed = row.0
        Task {
            try? await Task.sleep(for: .seconds(1.6))
            withAnimation(.easeOut(duration: 0.6)) { if flashed == row.0 { flashed = nil } }
        }
    }

    // MARK: loading

    private func load() async {
        await store.run {
            async let lessons: [ClassLesson] = store.get("lessons/\(lessonID)/class")
            async let settings = store.object("settings")
            let (got, s) = try await (lessons, settings)
            let ui = s["ui"] as? [String: Any], llm = s["llm"] as? [String: Any]
            original = (ui?["original"] as? Bool ?? false) || !got.contains { $0.transcript != nil && $0.polished != nil }
            auto = llm?["auto"] as? Bool ?? true
            ls = got
            items = build(got)
        }
        // Opening the class marked its new lessons seen: drop the course's dot.
        if let cid = ls.first?.course_id, store.courses.first(where: { $0.id == cid })?.fresh ?? 0 > 0 {
            await store.loadCourses()
        }
    }

    private func build(_ ls: [ClassLesson]) -> [ReaderItem] {
        let done = ls.filter { $0.transcript != nil }
        var out: [ReaderItem] = []
        for (i, l) in ls.enumerated() {
            let ready = l.transcript != nil
            if ls.count > 1 {
                out.append(.head(lesson: l, index: i))
                if ready, let o = l.summary?.overview, !o.isEmpty { out.append(.overview(lid: l.id, text: o)) }
            }
            if ready {
                var cut = Double.infinity
                if let k = done.firstIndex(where: { $0.id == l.id }), k + 1 < done.count,
                   let a = seconds(l.begin_time), let b = seconds(done[k + 1].begin_time), b > a {
                    cut = b - a
                }
                out += partItems(l, original: original, cut: cut)
            }
        }
        return out
    }

    private func pollLoop() async {
        await load()
        if firstLoad {
            firstLoad = false
            try? await Task.sleep(for: .milliseconds(80))
            if let jumpTo { jump = Jump(lid: lessonID, t: jumpTo) }
            else if lessonID != l0?.id { top = "h\(lessonID)" }
        }
        while (busy || fetching) && !Task.isCancelled {
            try? await Task.sleep(for: .seconds(3))
            if Task.isCancelled { return }
            await load()
        }
    }
}

/// The version switch for one period: 线上 (the platform's transcript) or 本机 (our own).
struct VersionSwitch: View {
    let l: ClassLesson
    let choose: (String) -> Void

    var body: some View {
        if l.has_video.on {
            let current = l.transcript != nil ? l.source : nil
            let locked = l.fetching || l.aiBusy
            HStack(spacing: 8) {
                HStack(spacing: 0) {
                    option("platform", "线上", enabled: l.hasPlatform && !locked, current: current)
                    option("local", "本机", enabled: !locked, current: current)
                }
                .background(.quaternary.opacity(0.5), in: .capsule)
                if l.fetching {
                    Text(l.status == "login" ? "等待登录" : PeriodState.statusName[l.status] ?? "")
                        .font(.callout).foregroundStyle(.secondary)
                }
            }
            .font(.callout)
        }
    }

    private func option(_ source: String, _ label: String, enabled: Bool, current: String?) -> some View {
        let on = current == source
        return Button(label) { if !on { choose(source) } }
            .buttonStyle(.plain)
            .padding(.horizontal, 12).padding(.vertical, 4)
            .foregroundStyle(on ? Color.white : enabled ? Color.primary : Color.secondary)
            .background(on ? Color.accentColor : .clear, in: .capsule)
            .disabled(!enabled && !on)
    }
}

/// A slide snapshot beside the paragraph during which it came up; opens full size.
struct Pin: View {
    let slide: SlideShot

    var body: some View {
        if let s = slide.image, let url = URL(string: s) {
            Button {
                NSWorkspace.shared.open(url)
            } label: {
                VStack(alignment: .leading, spacing: 4) {
                    AsyncImage(url: url) { image in
                        image.resizable().aspectRatio(contentMode: .fit)
                    } placeholder: {
                        Rectangle().fill(.quaternary).aspectRatio(16 / 9, contentMode: .fit)
                    }
                    .clipShape(.rect(cornerRadius: 8))
                    Text(fmtTs(slide.t)).font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                }
            }
            .buttonStyle(.plain)
            .help(String(slide.text.prefix(80)))
        }
    }
}
