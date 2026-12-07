// Views.swift —— 原生透明标题栏拖拽热区与悬浮迷你状态胶囊视图。

import Cocoa

/// 覆盖在透明标题栏区域的原生拖拽区（避开红黄绿交通灯，支持单击拖动与双击缩放窗口）。
final class TitlebarDragView: NSView {
    override var mouseDownCanMoveWindow: Bool { true }

    override func mouseDown(with event: NSEvent) {
        if event.clickCount == 2 {
            window?.performZoom(nil)
            return
        }
        window?.performDrag(with: event)
    }

    override func resetCursorRects() {
        addCursorRect(bounds, cursor: .arrow)
    }
}

/// 专注 / 娱乐时悬浮在屏幕右上角的迷你胶囊条。
final class CapsuleView: NSView {
    var text: String = "🔒 待命"
    var accent: NSColor = NSColor(srgbRed: 0.96, green: 0.62, blue: 0.04, alpha: 1)
    var onClick: (() -> Void)?
    private var moved = false
    private var dragStart: NSPoint?
    private var winStart: NSPoint = .zero

    override func mouseDown(with event: NSEvent) {
        dragStart = NSEvent.mouseLocation
        winStart = window?.frame.origin ?? .zero
        moved = false
    }

    override func mouseDragged(with event: NSEvent) {
        guard let start = dragStart, let win = window else { return }
        let now = NSEvent.mouseLocation
        let dx = now.x - start.x
        let dy = now.y - start.y
        if abs(dx) > 3 || abs(dy) > 3 {
            moved = true
            win.setFrameOrigin(NSPoint(x: winStart.x + dx, y: winStart.y + dy))
        }
    }

    override func mouseUp(with event: NSEvent) {
        if !moved { onClick?() }
        dragStart = nil
    }

    override func draw(_ dirtyRect: NSRect) {
        super.draw(dirtyRect)
        let bg = NSBezierPath(roundedRect: bounds.insetBy(dx: 1, dy: 1), xRadius: 16, yRadius: 16)
        NSColor(srgbRed: 0.06, green: 0.09, blue: 0.16, alpha: 0.92).setFill()
        bg.fill()
        accent.setStroke()
        bg.lineWidth = 1.5
        bg.stroke()

        let attrs: [NSAttributedString.Key: Any] = [
            .font: NSFont.monospacedDigitSystemFont(ofSize: 13, weight: .semibold),
            .foregroundColor: NSColor.white,
        ]
        let sz = text.size(withAttributes: attrs)
        text.draw(at: NSPoint(x: (bounds.width - sz.width) / 2, y: (bounds.height - sz.height) / 2), withAttributes: attrs)
    }
}
