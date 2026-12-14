// The window: courses on the left, the chosen course on the right.

import SwiftUI

struct ContentView: View {
    @State var store: Store
    @State private var selection: Course.ID?
    @State private var query = ""
    @State private var confirmFetch = false

    private var toGet: Int { store.termCourses.reduce(0) { $0 + $1.to_get } }

    private func chooseTerm(_ code: String) {
        guard code != store.term else { return }
        store.chooseTerm(code)
        selection = store.termCourses.first?.id
        if store.termCourses.isEmpty && store.session.logged_in && store.emptyTerms[code] == nil {
            Task { await store.sync() }
        }
    }

    var body: some View {
        NavigationSplitView {
            List(store.termCourses, selection: $selection) { course in
                CourseRow(course: course)
            }
            .navigationSplitViewColumnWidth(min: 220, ideal: 280, max: 400)
            .safeAreaInset(edge: .top) {
                VStack(alignment: .leading, spacing: 6) {
                    if store.terms.count > 1 {
                        Picker("学期", selection: Binding(get: { store.term }, set: chooseTerm)) {
                            ForEach(store.terms) { Text($0.name).tag($0.code) }
                        }
                        .labelsHidden()
                    }
                    if toGet > 0 && store.termCourses.count > 1 {
                        Button("获取这学期全部（\(toGet) 节）") { confirmFetch = true }
                            .buttonStyle(.link)
                    }
                }
                .padding(.horizontal, 12)
                .padding(.bottom, 4)
            }
            .confirmationDialog("把这学期 \(toGet) 节还没获取的课排进队列？", isPresented: $confirmFetch) {
                Button("获取") { Task { await store.fetchTerm() } }
            } message: {
                Text("没有线上文字稿的要在本机转写，每节约 6 到 11 分钟。")
            }
            .overlay {
                if store.syncing && store.termCourses.isEmpty {
                    ProgressView("正在获取这学期的课程…")
                } else if store.loaded && store.termCourses.isEmpty {
                    ContentUnavailableView {
                        Label(store.emptyTerms[store.term] ?? "还没有课程",
                              systemImage: "books.vertical")
                    } actions: {
                        if store.session.logged_in && store.emptyTerms[store.term] == nil {
                            Button("同步课程") { Task { await store.sync() } }
                                .disabled(store.syncing)
                        }
                    }
                }
            }
        } detail: {
            NavigationStack(path: $store.path) {
                Group {
                    if let id = selection, store.courses.contains(where: { $0.id == id }) {
                        CourseView(courseID: id).id(id)
                    } else {
                        ContentUnavailableView("选择一门课", systemImage: "sidebar.left")
                    }
                }
                .navigationDestination(for: Route.self) { route in
                    switch route {
                    case .lesson(let id, let t): LessonView(lessonID: id, jumpTo: t)
                    case .slides(let id): SlidesView(lessonID: id)
                    case .points(let id): PointsView(courseID: id)
                    case .search(let q): SearchView(query: q)
                    }
                }
            }
        }
        .searchable(text: $query, placement: .toolbar, prompt: "搜索文字稿")
        .onSubmit(of: .search) {
            let q = query.trimmingCharacters(in: .whitespaces)
            guard !q.isEmpty else { return }
            if case .search = store.path.last { store.path.removeLast() }
            store.path.append(.search(q))
        }
        .onChange(of: selection) { store.path = [] }
        .onChange(of: store.termCourses) {
            if selection == nil || !store.termCourses.contains(where: { $0.id == selection }) {
                selection = store.termCourses.first?.id
            }
        }
        .toolbar {
            ToolbarItem {
                SessionButton()
            }
            ToolbarItem {
                Button {
                    store.showIntro = true
                } label: {
                    Label("怎么用", systemImage: "questionmark.circle")
                }
                .help("怎么用")
            }
            ToolbarItem {
                Button {
                    store.showSettings = true
                } label: {
                    Label("设置", systemImage: "gearshape")
                }
                .help("设置")
            }
        }
        .task {
            await store.loadSession()
            await store.loadCourses()
            if selection == nil { selection = store.termCourses.first?.id }
            await store.loadTerms()
            let seen = (try? await store.object("settings"))?["ui"] as? [String: Any]
            if let seen, seen["seen_intro"] as? Int != IntroView.version { store.showIntro = true }
        }
        .sheet(isPresented: $store.showSettings) { SettingsView().environment(store) }
        .sheet(isPresented: $store.showIntro, onDismiss: {
            Task { _ = try? await store.call("settings", method: "PUT", body: ["ui": ["seen_intro": IntroView.version]]) }
        }) { IntroView() }
        .alert("出错了", isPresented: Binding(get: { store.error != nil }, set: { if !$0 { store.error = nil } })) {
            Button("好") {}
        } message: {
            Text(store.error ?? "")
        }
        .environment(store)  // last, so the toolbar's views get it too
    }
}

/// Sync when signed in to the school platform; otherwise the way to get signed in.
struct SessionButton: View {
    @Environment(Store.self) private var store

    var body: some View {
        if store.session.logged_in {
            Button {
                Task { await store.sync() }
            } label: {
                Label("同步课程", systemImage: "arrow.triangle.2.circlepath")
            }
            .disabled(store.syncing)
            .help("同步这学期的课程")
        } else if store.session.logging_in {
            Button("登录中…") {}.disabled(true)
        } else if store.session.offline == true {
            Button {
                Task { await store.loadSession() }
            } label: {
                Label("重试", systemImage: "wifi.exclamationmark")
            }
            .help("连不上课程平台，点一下重试")
        } else {
            Button("登录") { Task { await store.login() } }
        }
    }
}

struct CourseRow: View {
    let course: Course

    var body: some View {
        HStack(alignment: .firstTextBaseline) {
            VStack(alignment: .leading, spacing: 2) {
                Text(course.name).lineLimit(1)
                if let teachers = course.teachers, !teachers.isEmpty {
                    Text(teachers).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                }
            }
            Spacer(minLength: 8)
            if course.fresh > 0 {
                Circle().fill(.tint).frame(width: 7, height: 7)
                    .help("有 \(course.fresh) 节新获取的课还没看")
            }
            Text("\(course.classes_done)/\(course.classes)")
                .font(.caption.monospacedDigit())
                .foregroundStyle(.secondary)
                .help("已获取的课 / 全部课")
        }
        .padding(.vertical, 2)
    }
}
