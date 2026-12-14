// Search results: passages of every shown transcript and course item containing the query.

import SwiftUI

struct SearchHit: Decodable, Hashable {
    let start: Double
    let text: String
}

struct SearchLesson: Decodable, Identifiable, ClassTime {
    let lesson: Int
    let course: String
    let begin_time: String?
    let end_time: String?
    let week: Int?
    let count: Int
    let hits: [SearchHit]
    var id: Int { lesson }
}

struct SearchResult: Decodable {
    let lessons: [SearchLesson]
    let total: Int
}

struct SearchView: View {
    let query: String
    @Environment(Store.self) private var store
    @State private var result: SearchResult?

    private var words: [String] { query.split(whereSeparator: \.isWhitespace).map(String.init) }

    /// The passage with each search word in the tint color.
    private func marked(_ text: String) -> AttributedString {
        var out = AttributedString(text)
        for w in words {
            var from = out.startIndex
            while from < out.endIndex,
                  let r = out[from...].range(of: w, options: .caseInsensitive) {
                out[r].foregroundColor = .accentColor
                out[r].font = .body.weight(.semibold)
                from = r.upperBound
            }
        }
        return out
    }

    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 16) {
                if let r = result {
                    let shown = r.lessons.reduce(0) { $0 + $1.hits.count }
                    Text(r.total > 0
                         ? "\(r.lessons.count) 节课里找到 \(r.total) 处\(shown < r.total ? "，每节列出前几处" : "")"
                         : "没有找到。几个词用空格隔开时，要在同一段话里都出现。")
                        .foregroundStyle(.secondary)
                    ForEach(r.lessons) { l in
                        VStack(alignment: .leading, spacing: 8) {
                            Text(l.course).font(.headline)
                            Text(fmtWhen([l]) + (l.count > l.hits.count ? "，共 \(l.count) 处" : ""))
                                .font(.callout).foregroundStyle(.secondary)
                            ForEach(l.hits, id: \.self) { h in
                                HStack(alignment: .firstTextBaseline, spacing: 12) {
                                    Button(fmtTs(h.start)) { store.path.append(.lesson(l.lesson, t: h.start)) }
                                        .buttonStyle(.link)
                                        .font(.callout.monospacedDigit())
                                        .frame(width: 56, alignment: .leading)
                                    Text(marked(h.text)).textSelection(.enabled)
                                }
                            }
                        }
                        .padding(16)
                        .frame(maxWidth: 880, alignment: .leading)
                        .background(.background.secondary, in: RoundedRectangle(cornerRadius: 12))
                    }
                } else {
                    ProgressView()
                }
            }
            .padding(24)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .navigationTitle("搜索“\(query)”")
        .task(id: query) {
            let q = query.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? query
            await store.run { result = try await store.get("search?q=\(q)") }
        }
    }
}
