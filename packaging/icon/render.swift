// Render SVGs to PNGs with WebKit, which draws SVG filters (blur, shadows) that NSImage skips.
// usage: swift render.swift <size> <in.svg> <out.png> [<in.svg> <out.png> ...]
import AppKit
import WebKit

let args = Array(CommandLine.arguments.dropFirst())
let size = CGFloat(Double(args[0])!)
var jobs = stride(from: 1, to: args.count, by: 2).map { (args[$0], args[$0 + 1]) }

class Renderer: NSObject, WKNavigationDelegate {
  let view = WKWebView(frame: NSRect(x: 0, y: 0, width: size, height: size))
  override init() {
    super.init()
    view.navigationDelegate = self
    view.setValue(false, forKey: "drawsBackground")
    next()
  }
  func next() {
    guard let (src, _) = jobs.first else { exit(0) }
    let svg = try! String(contentsOfFile: src, encoding: .utf8)
    let html = "<html><body style='margin:0;background:transparent'>"
      + "<div style='width:\(Int(size))px;height:\(Int(size))px'>\(svg)</div></body></html>"
    view.loadHTMLString(html.replacingOccurrences(of: "<svg ", with: "<svg width='\(Int(size))' height='\(Int(size))' "), baseURL: nil)
  }
  func webView(_ w: WKWebView, didFinish _: WKNavigation!) {
    let cfg = WKSnapshotConfiguration()
    cfg.snapshotWidth = NSNumber(value: Double(size) / Double(NSScreen.main?.backingScaleFactor ?? 2) * Double(NSScreen.main?.backingScaleFactor ?? 2))
    w.takeSnapshot(with: cfg) { img, err in
      let (_, out) = jobs.removeFirst()
      let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size), pixelsHigh: Int(size),
        bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
        colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
      NSGraphicsContext.saveGraphicsState()
      NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
      img!.draw(in: NSRect(x: 0, y: 0, width: size, height: size))
      NSGraphicsContext.restoreGraphicsState()
      try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: out))
      self.next()
    }
  }
}
let app = NSApplication.shared
let r = Renderer()
app.run()
