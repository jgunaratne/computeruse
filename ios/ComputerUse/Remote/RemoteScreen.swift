import SwiftUI
import UIKit

/// The computer's screen. Two fingers always move your view of it; when `isInteractive`, one finger
/// operates the computer: tap to click, swipe to scroll, hold to right-click, hold and move to drag.
struct RemoteScreen: UIViewRepresentable {
    let image: UIImage?
    let displaySize: CGSize
    let isInteractive: Bool
    var markers: [ScreenPoint] = []
    var onInput: ([InputAction]) -> Void = { _ in }

    func makeUIView(context: Context) -> RemoteScreenView { RemoteScreenView() }

    func updateUIView(_ view: RemoteScreenView, context: Context) {
        view.onInput = onInput
        view.displaySize = displaySize
        view.isInteractive = isInteractive
        view.setImage(image)
        view.setMarkers(isInteractive ? [] : markers)
    }
}

final class RemoteScreenView: UIScrollView, UIScrollViewDelegate {
    var onInput: ([InputAction]) -> Void = { _ in }

    var displaySize = CGSize(width: 1280, height: 800) {
        didSet { if oldValue != displaySize { setNeedsLayout() } }
    }

    var isInteractive = false {
        didSet { if oldValue != isInteractive { updateMode() } }
    }

    private let screen = UIImageView()
    private let marker = CAShapeLayer()
    private let gestures = GestureCoexistence()
    private lazy var tap = UITapGestureRecognizer(target: self, action: #selector(handleTap))
    private lazy var hold = UILongPressGestureRecognizer(target: self, action: #selector(handleHold))
    private lazy var swipe = UIPanGestureRecognizer(target: self, action: #selector(handleSwipe))
    private lazy var zoomTap = UITapGestureRecognizer(target: self, action: #selector(handleZoomTap))

    private var laidOut: (bounds: CGSize, display: CGSize) = (.zero, .zero)
    private var fitted = CGSize.zero
    private var markerPoints: [ScreenPoint] = []

    private var scroll = ScrollAccumulator()
    private var swipeOrigin = ScreenPoint(x: 0, y: 0)
    private var holdStart = CGPoint.zero
    private var holdOrigin = ScreenPoint(x: 0, y: 0)
    private var isHoldingButton = false
    private var lastMoveAt: TimeInterval = 0
    private var lastTap: (time: TimeInterval, location: CGPoint, point: ScreenPoint)?
    /// Where the user last acted, 0...1. Kept in view when the keyboard shrinks the screen.
    private var focus: CGPoint?
    private let holdFeedback = UIImpactFeedbackGenerator(style: .medium)

    override init(frame: CGRect) {
        super.init(frame: frame)
        delegate = self
        minimumZoomScale = 1
        maximumZoomScale = 6
        bouncesZoom = true
        showsHorizontalScrollIndicator = false
        showsVerticalScrollIndicator = false
        contentInsetAdjustmentBehavior = .never
        backgroundColor = .black

        screen.contentMode = .scaleToFill
        screen.isUserInteractionEnabled = true
        screen.backgroundColor = UIColor(white: 0.11, alpha: 1)
        screen.isAccessibilityElement = true
        screen.accessibilityLabel = "Computer screen"
        screen.accessibilityTraits = .image
        addSubview(screen)

        marker.fillColor = nil
        marker.strokeColor = UIColor.systemOrange.cgColor
        screen.layer.addSublayer(marker)

        swipe.maximumNumberOfTouches = 1
        zoomTap.numberOfTapsRequired = 2
        gestures.scrollView = self
        for gesture in [tap, hold, swipe, zoomTap] as [UIGestureRecognizer] {
            gesture.delegate = gestures
            screen.addGestureRecognizer(gesture)
        }
        updateMode()
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("init(coder:) is not used") }

    private func updateMode() {
        isHoldingButton = false  // if control ended mid-drag, the server releases the button
        tap.isEnabled = isInteractive
        hold.isEnabled = isInteractive
        swipe.isEnabled = isInteractive
        zoomTap.isEnabled = !isInteractive
        panGestureRecognizer.minimumNumberOfTouches = isInteractive ? 2 : 1
        scroll.reset()
        lastTap = nil
        focus = nil
    }

    func setImage(_ image: UIImage?) {
        if screen.image !== image { screen.image = image }
    }

    func setMarkers(_ points: [ScreenPoint]) {
        guard points != markerPoints else { return }
        markerPoints = points
        drawMarkers()
    }

    // MARK: Layout

    override func layoutSubviews() {
        super.layoutSubviews()
        // Also called on every scroll tick, so only a real size change re-fits the screen.
        guard bounds.size != laidOut.bounds || displaySize != laidOut.display else { return }
        guard bounds.width > 0, bounds.height > 0, displaySize.width > 0, displaySize.height > 0 else { return }

        let previousZoom = zoomScale
        let center = focus ?? visibleCenter()
        laidOut = (bounds.size, displaySize)

        zoomScale = 1
        let fit = min(bounds.width / displaySize.width, bounds.height / displaySize.height)
        fitted = CGSize(width: displaySize.width * fit, height: displaySize.height * fit)
        screen.frame = CGRect(origin: .zero, size: fitted)
        contentSize = fitted
        if previousZoom > 1 {
            zoomScale = previousZoom
            centerContent()
            scrollTo(center)
        } else {
            centerContent()
        }
        drawMarkers()
    }

    private func visibleCenter() -> CGPoint {
        guard contentSize.width > 0, contentSize.height > 0 else { return CGPoint(x: 0.5, y: 0.5) }
        return CGPoint(x: (contentOffset.x + laidOut.bounds.width / 2) / contentSize.width,
                       y: (contentOffset.y + laidOut.bounds.height / 2) / contentSize.height)
    }

    private func scrollTo(_ center: CGPoint) {
        let maxX = max(-contentInset.left, contentSize.width - bounds.width)
        let maxY = max(-contentInset.top, contentSize.height - bounds.height)
        contentOffset = CGPoint(
            x: min(maxX, max(-contentInset.left, center.x * contentSize.width - bounds.width / 2)),
            y: min(maxY, max(-contentInset.top, center.y * contentSize.height - bounds.height / 2))
        )
    }

    private func centerContent() {
        let x = max(0, (bounds.width - contentSize.width) / 2)
        let y = max(0, (bounds.height - contentSize.height) / 2)
        let inset = UIEdgeInsets(top: y, left: x, bottom: y, right: x)
        if contentInset != inset { contentInset = inset }
    }

    func viewForZooming(in scrollView: UIScrollView) -> UIView? { screen }

    func scrollViewDidZoom(_ scrollView: UIScrollView) {
        centerContent()
        drawMarkers()
    }

    private func drawMarkers() {
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        defer { CATransaction.commit() }
        guard fitted.width > 0, !markerPoints.isEmpty else {
            marker.path = nil
            return
        }
        let path = UIBezierPath()
        let radius = 9 / zoomScale
        let points = markerPoints.map {
            CGPoint(x: CGFloat($0.x) / displaySize.width * fitted.width,
                    y: CGFloat($0.y) / displaySize.height * fitted.height)
        }
        if points.count == 2 {
            path.move(to: points[0])
            path.addLine(to: points[1])
        }
        if let last = points.last {
            path.move(to: CGPoint(x: last.x + radius, y: last.y))
            path.addArc(withCenter: last, radius: radius, startAngle: 0, endAngle: .pi * 2, clockwise: true)
        }
        marker.lineWidth = 2.5 / zoomScale
        marker.path = path.cgPath
    }

    // MARK: Gestures

    /// `location(in:)` already accounts for zoom and scroll position.
    private func point(_ gesture: UIGestureRecognizer) -> ScreenPoint {
        let location = gesture.location(in: screen)
        focus = CGPoint(x: location.x / max(1, fitted.width), y: location.y / max(1, fitted.height))
        return InputMapper.displayPoint(location, in: fitted, display: displaySize)
    }

    @objc private func handleTap(_ gesture: UITapGestureRecognizer) {
        var target = point(gesture)
        // A click goes out on every tap, without waiting to see if a second follows. Desktops only see a
        // double-click when both land on the same spot, so a quick second tap reuses the first one's.
        let location = gesture.location(in: self)
        let now = CACurrentMediaTime()
        if let last = lastTap, now - last.time < 0.4, hypot(location.x - last.location.x, location.y - last.location.y) < 30 {
            target = last.point
        }
        lastTap = (now, location, target)
        onInput([.pointer("left_click", at: target)])
    }

    @objc private func handleHold(_ gesture: UILongPressGestureRecognizer) {
        switch gesture.state {
        case .began:
            holdStart = gesture.location(in: self)
            holdOrigin = point(gesture)
            holdFeedback.impactOccurred()
        case .changed:
            let location = gesture.location(in: self)
            if !isHoldingButton {
                guard hypot(location.x - holdStart.x, location.y - holdStart.y) > 10 else { return }
                isHoldingButton = true
                onInput([.pointer("left_mouse_down", at: holdOrigin)])
            }
            let now = CACurrentMediaTime()
            guard now - lastMoveAt > 0.03 else { return }
            lastMoveAt = now
            onInput([.pointer("mouse_move", at: point(gesture))])
        case .ended:
            if isHoldingButton {
                finishDrag(at: point(gesture))
            } else {
                onInput([.pointer("right_click", at: holdOrigin)])
            }
        case .cancelled, .failed:
            if isHoldingButton { finishDrag(at: point(gesture)) }
        default:
            break
        }
    }

    private func finishDrag(at target: ScreenPoint) {
        isHoldingButton = false
        onInput([.pointer("left_mouse_up", at: target)])
    }

    @objc private func handleSwipe(_ gesture: UIPanGestureRecognizer) {
        switch gesture.state {
        case .began:
            scroll.reset()
            swipeOrigin = point(gesture)
            gesture.setTranslation(.zero, in: self)
        case .changed:
            let moved = gesture.translation(in: self)
            gesture.setTranslation(.zero, in: self)
            guard !isZooming, !isDragging else { return }  // two fingers are moving the view
            let actions = scroll.push(dx: moved.x, dy: moved.y, at: swipeOrigin)
            if !actions.isEmpty { onInput(actions) }
        default:
            break
        }
    }

    @objc private func handleZoomTap(_ gesture: UITapGestureRecognizer) {
        if zoomScale > 1 {
            setZoomScale(1, animated: true)
        } else {
            let center = gesture.location(in: screen)
            let size = CGSize(width: bounds.width / 2.5, height: bounds.height / 2.5)
            zoom(to: CGRect(x: center.x - size.width / 2, y: center.y - size.height / 2,
                            width: size.width, height: size.height), animated: true)
        }
    }
}

/// Lets a pinch or two-finger pan start even though a one-finger gesture is already being tracked.
private final class GestureCoexistence: NSObject, UIGestureRecognizerDelegate {
    weak var scrollView: UIScrollView?

    func gestureRecognizer(_ gesture: UIGestureRecognizer,
                           shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer) -> Bool {
        other === scrollView?.panGestureRecognizer || other === scrollView?.pinchGestureRecognizer
    }
}
