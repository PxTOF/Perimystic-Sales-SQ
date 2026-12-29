// Draws the app icon and writes an .iconset folder. Usage: icon <folder.iconset>
import AppKit

let out = URL(fileURLWithPath: CommandLine.arguments[1])
try FileManager.default.createDirectory(at: out, withIntermediateDirectories: true)

let ink = NSColor(srgbRed: 0.106, green: 0.102, blue: 0.090, alpha: 1)
let lime = NSColor(srgbRed: 0.804, green: 0.918, blue: 0.416, alpha: 1)

// All coordinates are on a 1024 point canvas.
func draw() {
    // Tile
    ink.setFill()
    NSBezierPath(roundedRect: NSRect(x: 100, y: 100, width: 824, height: 824),
                 xRadius: 186, yRadius: 186).fill()

    // Speech bubble with a tail at the bottom left
    let bubble = NSBezierPath()
    bubble.move(to: NSPoint(x: 236, y: 232))
    bubble.line(to: NSPoint(x: 236, y: 660))
    bubble.appendArc(withCenter: NSPoint(x: 376, y: 660), radius: 140, startAngle: 180, endAngle: 90, clockwise: true)
    bubble.line(to: NSPoint(x: 648, y: 800))
    bubble.appendArc(withCenter: NSPoint(x: 648, y: 660), radius: 140, startAngle: 90, endAngle: 0, clockwise: true)
    bubble.line(to: NSPoint(x: 788, y: 488))
    bubble.appendArc(withCenter: NSPoint(x: 648, y: 488), radius: 140, startAngle: 0, endAngle: -90, clockwise: true)
    bubble.line(to: NSPoint(x: 376, y: 348))
    bubble.close()
    bubble.lineJoinStyle = .round
    bubble.lineWidth = 28
    lime.setFill()
    lime.setStroke()
    bubble.fill()
    bubble.stroke()

    // Rising arrow
    let arrow = NSBezierPath()
    arrow.move(to: NSPoint(x: 372, y: 434))
    arrow.line(to: NSPoint(x: 600, y: 662))
    arrow.move(to: NSPoint(x: 408, y: 670))
    arrow.line(to: NSPoint(x: 608, y: 670))
    arrow.line(to: NSPoint(x: 608, y: 470))
    arrow.lineWidth = 84
    arrow.lineJoinStyle = .miter
    ink.setStroke()
    arrow.stroke()
}

for points in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let px = points * scale
        let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: px, pixelsHigh: px,
                                   bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                   colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
        NSGraphicsContext.saveGraphicsState()
        let context = NSGraphicsContext(bitmapImageRep: rep)!
        NSGraphicsContext.current = context
        context.cgContext.scaleBy(x: CGFloat(px) / 1024, y: CGFloat(px) / 1024)
        draw()
        NSGraphicsContext.restoreGraphicsState()
        let name = "icon_\(points)x\(points)\(scale == 2 ? "@2x" : "").png"
        try rep.representation(using: .png, properties: [:])!.write(to: out.appendingPathComponent(name))
    }
}
