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

