// The window: courses on the left, the chosen course on the right.

import SwiftUI

struct ContentView: View {
    @State var store: Store
    @State private var selection: Course.ID?

    var body: some View {
        NavigationSplitView {
            List(store.courses, selection: $selection) { course in
                CourseRow(course: course)
            }
            .navigationSplitViewColumnWidth(min: 220, ideal: 280, max: 400)
            .overlay {
                if store.loaded && store.courses.isEmpty {
                    ContentUnavailableView {
                        Label("还没有课程", systemImage: "books.vertical")
                    } actions: {
                        if store.session.logged_in {
                            Button("同步课程") { Task { await store.sync() } }
                                .disabled(store.syncing)
                        }
                    }
                }
            }
        } detail: {
            if let id = selection, store.courses.contains(where: { $0.id == id }) {
                CourseView(courseID: id).id(id)
            } else {
                ContentUnavailableView("选择一门课", systemImage: "sidebar.left")
            }
        }
        .toolbar {
            ToolbarItem {
                SessionButton()
            }
            ToolbarItem {
                Button {
                    Glass.send("web:")
                } label: {
                    Label("切换到 Material 界面", systemImage: "rectangle.2.swap")
                }
                .help("切换到 Material 界面")
            }
        }
        .task {
            await store.loadSession()
            await store.loadCourses()
            if selection == nil { selection = store.courses.first?.id }
        }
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
            .help("同步课程")
        } else if store.session.logging_in {
            ProgressView().controlSize(.small).help("等待登录")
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
            Text("\(course.classes_done)/\(course.classes)")
                .font(.caption.monospacedDigit())
                .foregroundStyle(.secondary)
                .help("已获取的课 / 全部课")
        }
        .padding(.vertical, 2)
    }
}
