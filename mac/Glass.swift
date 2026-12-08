// The Liquid Glass interface: a SwiftUI window loaded into the Python app's own process.
// Python (relecture/native.py) loads this library with ctypes and calls the two C entry
// points below on the main thread. The window talks to the same local server as the web
// interface, and reports back through one callback that takes a short event string:
//   "closed"         the user closed the window; the app should quit
//   "web:<path>"     switch to the Material (web) interface, opened at #<path>

import AppKit
import SwiftUI

public typealias EventFn = @convention(c) (UnsafePointer<CChar>) -> Void

@MainActor
enum Glass {
    static var window: NSWindow?
    static var delegate: WindowDelegate?
    static var emit: EventFn?

    static func send(_ event: String) {
        event.withCString { emit?($0) }
    }
}

final class WindowDelegate: NSObject, NSWindowDelegate {
    var closingOnPurpose = false

    func windowWillClose(_ notification: Notification) {
        MainActor.assumeIsolated {
            if !closingOnPurpose { Glass.send("closed") }
        }
    }
}

@_cdecl("relecture_glass_open")
public func relectureGlassOpen(_ port: Int32, _ emit: EventFn) {
    MainActor.assumeIsolated {
        Glass.emit = emit
        if let window = Glass.window {
            window.makeKeyAndOrderFront(nil)
            NSApp.activate()
            return
        }
        let host = NSHostingController(rootView: ContentView(store: Store(port: Int(port))))
        host.sceneBridgingOptions = [.all]  // let SwiftUI's .toolbar and title reach the NSWindow
        let window = NSWindow(contentViewController: host)
        window.title = "Relecture"
        window.styleMask = [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView]
        window.toolbarStyle = .unified
        window.isReleasedWhenClosed = false
        window.setContentSize(NSSize(width: 1280, height: 840))
        window.contentMinSize = NSSize(width: 820, height: 560)
        window.center()
        window.setFrameAutosaveName("RelectureGlass")
        let delegate = WindowDelegate()
        window.delegate = delegate
        Glass.window = window
        Glass.delegate = delegate
        window.makeKeyAndOrderFront(nil)
        NSApp.activate()
    }
}

@_cdecl("relecture_glass_close")
public func relectureGlassClose() {
    MainActor.assumeIsolated {
        Glass.delegate?.closingOnPurpose = true
        Glass.window?.close()
        Glass.window = nil
        Glass.delegate = nil
    }
}

// MARK: - Data

struct Course: Decodable, Identifiable, Hashable {
    let id: Int
    let name: String
    let teachers: String?
    let classes: Int
    let classes_done: Int
}

struct APIError: LocalizedError {
    let message: String
    var errorDescription: String? { message }
}

@MainActor @Observable
final class Store {
    let base: URL
    var courses: [Course] = []
    var loaded = false
    var syncing = false
    var error: String?

    init(port: Int) {
        base = URL(string: "http://127.0.0.1:\(port)/api/")!
    }

    private func call(_ path: String, method: String = "GET") async throws -> Data {
        var request = URLRequest(url: base.appending(path: path))
        request.httpMethod = method
        let (data, response) = try await URLSession.shared.data(for: request)
        if let http = response as? HTTPURLResponse, http.statusCode >= 400 {
            // FastAPI puts the reason in {"detail": "..."}
            let detail = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["detail"]
            throw APIError(message: detail as? String ?? "出错了（\(http.statusCode)）")
        }
        return data
    }

    func loadCourses() async {
        do {
            courses = try JSONDecoder().decode([Course].self, from: try await call("courses"))
        } catch {
            self.error = error.localizedDescription
        }
        loaded = true
    }

    func sync() async {
        syncing = true
        defer { syncing = false }
        do {
            _ = try await call("sync", method: "POST")
            await loadCourses()
        } catch {
            self.error = error.localizedDescription
        }
    }
}

// MARK: - Views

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
                        Button("同步课程") { Task { await store.sync() } }
                            .disabled(store.syncing)
                    }
                }
            }
        } detail: {
            if let course = store.courses.first(where: { $0.id == selection }) {
                ContentUnavailableView {
                    Label(course.name, systemImage: "book.closed")
                } description: {
                    Text(course.teachers ?? "")
                } actions: {
                    Button("在 Material 界面里打开") { Glass.send("web:/course/\(course.id)") }
                        .buttonStyle(.glassProminent)
                }
            } else {
                ContentUnavailableView("选择一门课", systemImage: "sidebar.left")
            }
        }
        .toolbar {
            ToolbarItem {
                Button {
                    Task { await store.sync() }
                } label: {
                    Label("同步课程", systemImage: "arrow.triangle.2.circlepath")
                }
                .disabled(store.syncing)
                .help("同步课程")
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
        .task { await store.loadCourses() }
        .alert("出错了", isPresented: Binding(get: { store.error != nil }, set: { if !$0 { store.error = nil } })) {
            Button("好") {}
        } message: {
            Text(store.error ?? "")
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
