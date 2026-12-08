// A class's slides, and a course's items by kind. Mirror viewSlides() and viewPoints() in
// relecture/web/app.js.

import SwiftUI

struct ClassSlide: Decodable {
    let lesson: Int
    let part: Int
    let t: Double
    let text: String
    let image: String
}

/// Every slide of a class once, in the order it first came up; each opens the text at that moment.
struct SlidesView: View {
    let lessonID: Int
    @Environment(Store.self) private var store
    @State private var ls: [ClassLesson] = []
    @State private var slides: [ClassSlide]?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                if let l0 = ls.first {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(l0.course_name).font(.largeTitle.weight(.semibold))
                        Text(fmtWhen(ls)).foregroundStyle(.secondary)
                    }
                }
                if let slides {
                    if slides.isEmpty {
                        Text("平台没有给这次课生成课件截图。").foregroundStyle(.secondary).padding(.top, 20)
                    } else {
                        Button("下载 PDF（\(slides.count) 页）") { download() }
                            .buttonStyle(.glassProminent)
                            .controlSize(.large)
                        gallery(slides)
                    }
                } else if !ls.isEmpty {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("正在下载课件截图…").foregroundStyle(.secondary)
                        ProgressView().progressViewStyle(.linear).frame(maxWidth: 320)
                    }
                }
            }
            .padding(28)
            .frame(maxWidth: 1180, alignment: .leading)
            .frame(maxWidth: .infinity)
        }
        .navigationTitle(ls.first?.course_name ?? "")
        .task {
            await store.run { ls = try await store.get("lessons/\(lessonID)/class") }
            await store.run { slides = try await store.get("lessons/\(lessonID)/slides") }
        }
    }

    private func gallery(_ slides: [ClassSlide]) -> some View {
        let several = ls.count > 1
        return LazyVGrid(columns: [GridItem(.adaptive(minimum: 260), spacing: 16)], spacing: 16) {
            ForEach(Array(slides.enumerated()), id: \.offset) { _, s in
                Button {
                    store.path.append(.lesson(s.lesson, t: s.t))
                } label: {
                    VStack(alignment: .leading, spacing: 6) {
                        AsyncImage(url: store.asset(s.image)) { image in
                            image.resizable().aspectRatio(contentMode: .fit)
                        } placeholder: {
                            Rectangle().fill(.quaternary).aspectRatio(16 / 9, contentMode: .fit)
                        }
                        .clipShape(.rect(cornerRadius: 10))
                        Text("\(several ? "第\(s.part + 1)节 " : "")\(fmtTs(s.t))")
                            .font(.caption.monospacedDigit())
                            .foregroundStyle(.secondary)
                    }
                    .padding(8)
                    .background(.background.secondary, in: .rect(cornerRadius: 14))
                }
                .buttonStyle(.plain)
                .help(String(s.text.prefix(80)))
            }
        }
    }

    private func download() {
        guard let l0 = ls.first else { return }
        let file = "\(l0.course_name)-\((l0.begin_time ?? "").prefix(10))-课件.pdf"
        Task { await store.saveFile("lessons/\(l0.id)/slides.pdf", name: file) }
    }
}

struct PointsLesson: Decodable {
    let id: Int
    let begin_time: String?
    let points: [Point]
    let part: Int
    let parts: Int
}

/// Every course item of a course, grouped by kind.
struct PointsView: View {
    let courseID: Int
    @Environment(Store.self) private var store
    @State private var lessons: [PointsLesson]?

    static let kindOrder = ["作业", "考试", "考勤", "互动", "通知"]

    private var course: Course? { store.courses.first { $0.id == courseID } }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                Text(course?.name ?? "").font(.largeTitle.weight(.semibold))
                if let lessons {
                    let groups = Self.kindOrder.map { kind in
                        (kind, lessons.flatMap { l in l.points.filter { $0.kind == kind }.map { (l, $0) } })
                    }.filter { !$0.1.isEmpty }
                    if groups.isEmpty {
                        Text("已提取的课里没有提到考勤、作业、考试等事项。").foregroundStyle(.secondary)
                    }
                    ForEach(groups, id: \.0) { kind, items in
                        VStack(alignment: .leading, spacing: 10) {
                            Text(kind).font(.title2.weight(.semibold))
                            Grid(alignment: .leadingFirstTextBaseline, horizontalSpacing: 14, verticalSpacing: 10) {
                                ForEach(Array(items.enumerated()), id: \.offset) { _, x in
                                    GridRow {
                                        Button {
                                            store.path.append(.lesson(x.0.id, t: x.1.start))
                                        } label: {
                                            Text("\(monthDay(x.0.begin_time)) \(x.0.parts > 1 ? "第\(x.0.part + 1)节 " : "")\(fmtTs(x.1.start))")
                                        }
                                        .buttonStyle(.link)
                                        .font(.callout.monospacedDigit())
                                        Text(x.1.text).textSelection(.enabled)
                                            .frame(maxWidth: .infinity, alignment: .leading)
                                    }
                                }
                            }
                            .padding(16)
                            .background(.background.secondary, in: .rect(cornerRadius: 16))
                        }
                    }
                }
            }
            .padding(28)
            .frame(maxWidth: 980, alignment: .leading)
            .frame(maxWidth: .infinity)
        }
        .navigationTitle(course?.name ?? "")
        .task { await store.run { lessons = try await store.get("courses/\(courseID)/points") } }
    }
}
