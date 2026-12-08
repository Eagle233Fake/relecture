// Talking to the local server: the same /api endpoints the web interface uses.

import AppKit
import Foundation
import Observation

/// Pages opened from a course, on top of it in the detail column.
enum Route: Hashable {
    case lesson(Int, t: Double? = nil)
    case slides(Int)
    case points(Int)
}

struct Course: Decodable, Identifiable, Hashable {
    let id: Int
    let name: String
    let teachers: String?
    let classes: Int
    let classes_done: Int
    var trim: Bool
}

struct Session: Decodable {
    var logged_in = false
    var logging_in = false
    var offline: Bool? = nil
}

struct APIError: LocalizedError {
    let message: String
    var errorDescription: String? { message }
}

@MainActor @Observable
final class Store {
    let base: URL
    /// The server itself, for images it serves (slides, icons).
    let origin: URL
    var path: [Route] = []
    var showSettings = false
    var showIntro = false
    var courses: [Course] = []
    var loaded = false
    var syncing = false
    var session = Session()
    var error: String?
    /// Courses whose platform transcripts were re-checked since the window opened.
    var refreshed: Set<Int> = []

    init(port: Int) {
        origin = URL(string: "http://127.0.0.1:\(port)/")!
        base = URL(string: "api/", relativeTo: origin)!.absoluteURL
    }

    /// A path under /api/, query included; `raw` is sent as is instead of a JSON body.
    func call(_ path: String, method: String = "GET", body: [String: Any]? = nil, raw: Data? = nil) async throws -> Data {
        var request = URLRequest(url: URL(string: path, relativeTo: base)!)
        request.httpMethod = method
        request.timeoutInterval = 600
        if let raw {
            request.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
            request.httpBody = raw
        } else if let body {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = try JSONSerialization.data(withJSONObject: body)
        }
        let (data, response) = try await URLSession.shared.data(for: request)
        if let http = response as? HTTPURLResponse, http.statusCode >= 400 {
            // FastAPI puts the reason in {"detail": "..."}
            let detail = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])?["detail"]
            throw APIError(message: detail as? String ?? "出错了（\(http.statusCode)）")
        }
        return data
    }

    /// An image or other file the server serves at `path` (starting with /).
    func asset(_ path: String) -> URL? { URL(string: path, relativeTo: origin) }

    /// Asks where to save, then downloads the file there. Errors go to `fail`, or the window's alert.
    func saveFile(_ path: String, name: String, fail: ((String) -> Void)? = nil) async {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = name
        guard panel.runModal() == .OK, let url = panel.url else { return }
        do {
            try await call(path).write(to: url)
        } catch {
            if let fail { fail(error.localizedDescription) } else { self.error = error.localizedDescription }
        }
    }

    /// The JSON object at `path`, for loosely shaped replies like the settings.
    func object(_ path: String) async throws -> [String: Any] {
        (try JSONSerialization.jsonObject(with: try await call(path)) as? [String: Any]) ?? [:]
    }

    func get<T: Decodable>(_ path: String, as type: T.Type = T.self) async throws -> T {
        try JSONDecoder().decode(T.self, from: try await call(path))
    }

    /// Runs an action and shows its error, if any, in the window's alert.
    func run(_ action: () async throws -> Void) async {
        do {
            try await action()
        } catch is CancellationError {
        } catch let e as URLError where e.code == .cancelled {
            // A page left before its request finished: nothing went wrong.
        } catch {
            self.error = error.localizedDescription
        }
    }

    func loadCourses() async {
        await run { courses = try await get("courses") }
        loaded = true
    }

    func loadSession() async {
        do {
            session = try await get("session")
        } catch {
            session = Session(offline: true)
        }
    }

    /// Opens the school's sign-in window and follows it until the user is in or gives up.
    func login() async {
        await run { _ = try await call("login", method: "POST") }
        await loadSession()
        while session.logging_in {
            try? await Task.sleep(for: .seconds(2))
            await loadSession()
        }
    }

    func sync() async {
        syncing = true
        defer { syncing = false }
        await run {
            _ = try await call("sync", method: "POST")
            courses = try await get("courses")
        }
    }
}
