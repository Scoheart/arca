import ArcaCore
import SwiftUI

private struct DockTransition {
    let from: DockFrame
    let to: DockFrame
    let start: Double
    let duration: Double

    func frame(at time: Double) -> DockFrame {
        from.toward(to, progress: (time - start) / duration)
    }
}

/// Sample the hand, the joint, and the glass controls on the same tick.
/// Build data-dependent labels once per destination, never per frame.
struct HandStage<Cards: View>: View {
    let store: LibraryStore
    let size: CGSize
    let agent: Agent
    let moving: Bool
    let travel: HandTravel?
    let restingCursor: Double
    let toggle: () -> Void
    @ViewBuilder var cards: (HandLayout, Double) -> Cards
    @Environment(\.accessibilityReduceMotion) private var reduced
    @State private var transition: DockTransition?

    private var target: DockFrame {
        let layout = HandLayout(width: size.width, height: size.height, progress: store.expanded ? 1 : 0)
        var summaries: [AssetCategory: String] = [:]
        var counts: [AssetCategory: Int] = [:]
        for kind in agent.categories {
            summaries[kind] = store.snapshot.label(kind, agent: agent.id)
            if agent.categories.count == 3 {
                counts[kind] = store.snapshot.links(for: agent.id, in: kind).filter(\.enabled).count
            }
        }
        return DockFrame(layout: layout, categories: agent.categories, summaries: summaries, counts: counts)
    }

    var body: some View {
        let goal = target
        let hand = store.ordered
        TimelineView(WorkspaceMotion.frames(active: transition != nil || travel != nil)) { _ in
            let now = CACurrentMediaTime()
            let frame = transition?.frame(at: now) ?? goal
            let cursor = travel?.cursor(at: now) ?? restingCursor
            let ink = JointInk.at(cursor: cursor, count: hand.count) { store.marks.joint(hand[$0].logo) }
            let layout = HandLayout(width: size.width, height: size.height, progress: frame.expansion)
            ZStack {
                cards(layout, cursor)
                AssetDock(store: store, agent: agent, layout: layout, frame: frame, ink: ink,
                          sampleTime: transition != nil || travel != nil ? now : nil,
                          switching: moving, transitioning: transition != nil, toggle: toggle)
                    .allowsHitTesting(!moving)
                    .position(x: size.width / 2, y: layout.joint + layout.dockBounds.midY)
                    .zIndex(500)
            }
            .frame(width: size.width, height: size.height)
        }
        .onChange(of: reduced) { if reduced { transition = nil } }
        .onChange(of: goal) { before, after in
            let now = CACurrentMediaTime()
            let visible = transition?.frame(at: now) ?? before
            let folding = before.expansion != after.expansion
            let resized = before.nodes.map(\.kind) == after.nodes.map(\.kind) &&
                          before.nodes.first?.center != after.nodes.first?.center && !folding
            guard !reduced, !resized, visible != after else { transition = nil; return }
            let remaining = abs(visible.expansion - after.expansion)
            let duration = folding ? 0.20 + 0.26 * remaining : min(0.52, travel?.duration ?? 0.32)
            transition = DockTransition(from: visible, to: after, start: now, duration: duration)
        }
        .task(id: transition?.start) {
            guard let current = transition else { return }
            let remaining = current.start + current.duration - CACurrentMediaTime()
            if remaining > 0 { try? await Task.sleep(for: .seconds(remaining)) }
            if !Task.isCancelled, current.start == transition?.start { transition = nil }
        }
    }
}

private struct AssetDock: View {
    let store: LibraryStore
    let agent: Agent
    let layout: HandLayout
    let frame: DockFrame
    let ink: JointInk
    let sampleTime: Double?
    let switching, transitioning: Bool
    let toggle: () -> Void
    private var motion = WorkspaceMotion()
    @AppStorage("pulses") private var animate = true
    @State private var hover: AssetCategory?

    var body: some View {
        // The canvas extends above the joint solely for drawing.
        dock(frame)
            .offset(y: -layout.dockBounds.midY)
            .frame(width: layout.dockBounds.width, height: layout.dockBounds.height)
            .contentShape(.interaction, DockHitArea(barWidth: layout.barWidth))
            .onChange(of: agent.id) { hover = nil }
            .onChange(of: transitioning) { if transitioning { hover = nil } }
    }

    private func dock(_ frame: DockFrame) -> some View {
        let expansion = frame.expansion
        let capsule = 1 - ramp(expansion, 0.04, 0.40)
        let circles = ramp(expansion, 0.15, 0.53)
        return ZStack {
            if expansion > 0 {
                let bounds = layout.wireBounds
                PulseWires(nodes: frame.nodes, tint: ink.color, moving: animate && !motion.reduced,
                           rippleVisibility: ramp(expansion, 0.66, 0.96),
                           sampleTime: sampleTime, start: CGPoint(x: -bounds.minX, y: -bounds.minY))
                    .frame(width: bounds.width, height: bounds.height)
                    .offset(y: bounds.midY)
                    .opacity(ramp(expansion, 0.12, 0.46))
                    .allowsHitTesting(false)
            }

            // Keep foreground content out of the material's backdrop.
            if capsule > 0 {
                let barY = frame.barCenterY
                Capsule().fill(.clear)
                    .frame(width: layout.barWidth, height: 46)
                    .glassEffect(.regular, in: .capsule)
                    .scaleEffect(x: 0.94 + 0.06 * capsule, y: 0.76 + 0.24 * capsule)
                    .opacity(capsule).offset(y: barY).allowsHitTesting(false)
                ForEach(frame.nodes.dropFirst()) { node in
                    Rectangle().fill(.primary.opacity(0.12)).frame(width: 1, height: 19)
                        .offset(x: node.center.x - node.slotWidth / 2, y: barY)
                        .opacity(capsule * node.visibility).allowsHitTesting(false)
                }
            }
            ForEach(frame.nodes) { node in
                // Keep the material in the same subtree as its icon. Independent
                // matched glass IDs can outlive a retiring branch during a turn.
                control(node, expansion: expansion)
                    .background {
                        if circles > 0 {
                            Circle().fill(.clear).frame(width: 48, height: 48)
                                .glassEffect(.regular, in: .circle)
                                .opacity(circles).allowsHitTesting(false)
                        }
                    }
                    .scaleEffect(node.radius / DockNode.fullRadius)
                    .opacity(node.visibility)
                    .offset(x: node.center.x, y: node.center.y)
                    .transition(.identity)
            }
            if expansion > 0 {
                Button(action: toggle) {
                    Image(systemName: "chevron.down").font(.system(size: 11, weight: .bold))
                        .frame(width: 26, height: 26).foregroundStyle(.white)
                        .background(ink.color, in: .circle)
                        .overlay(Circle().stroke(.white, lineWidth: 1.5))
                }
                .buttonStyle(PressFeedback(scale: 0.90)).accessibilityLabel("Collapse capabilities")
                .scaleEffect(0.8 + 0.2 * expansion).opacity(ramp(expansion, 0.12, 0.5))
                .allowsHitTesting(store.expanded)
            }
        }
        .frame(width: layout.span, height: 2 * (layout.drop + 105))
    }

    private func control(_ node: DockNode, expansion: Double) -> some View {
        let kind = node.kind
        let compact = node.compactLabel
        let title = kind == .models ? "Model" : kind.title
        let canOpen = !switching && store.current == agent.id && agent.categories.contains(kind)
        let width = node.slotWidth + (48 - node.slotWidth) * expansion
        let size = 19 + 2 * expansion - 2 * compact
        return Button {
            guard canOpen else { return }
            if !store.expanded { toggle() }
            else if !transitioning { store.open(agent.id, kind) }
        } label: {
            HStack(spacing: 7 * compact) {
                ResourceMark(kind: kind, size: size)
                if compact > 0 {
                    HStack(spacing: 5) {
                        Text(kind == .mcp ? "MCP" : title).font(.system(size: 13, weight: .medium))
                        if node.count > 0 && kind != .models {
                            Text("\(node.count)").font(.caption).foregroundStyle(.secondary)
                                .opacity(node.summaryOpacity)
                        }
                    }
                    .fixedSize().frame(maxWidth: max(0, (width - size - 13) * compact))
                    .clipped().opacity(compact)
                }
            }
            .fixedSize(horizontal: true, vertical: false)
            .frame(width: width, height: 46 + 2 * expansion)
            .contentShape(.rect).foregroundStyle(Color.black)
        }
        .buttonStyle(PressFeedback(scale: 0.94))
        .scaleEffect(hover == kind && !motion.reduced && !transitioning ? 1.045 : 1)
        .animation(motion.feedback, value: hover == kind)
        .accessibilityLabel(kind.title + ", " + node.summary)
        .overlay(alignment: .top) {
            if node.labelOpacity > 0 {
                Button {
                    if canOpen && !transitioning { store.open(agent.id, kind) }
                } label: {
                    VStack(spacing: 5) {
                        Text(title).font(.system(size: 14, weight: .semibold))
                        Text(node.summary).font(.system(size: 12.5)).foregroundStyle(.secondary)
                            .opacity(node.summaryOpacity)
                            .offset(y: 3 * (1 - node.summaryOpacity))
                    }
                    .lineLimit(1).frame(width: min(192, layout.span / CGFloat(agent.categories.count) - 14))
                }
                .buttonStyle(PressFeedback()).opacity(node.labelOpacity)
                .offset(y: 2 * DockNode.fullRadius + WirePulse.rippleSpread - 6 * (1 - node.labelOpacity))
            } else if hover == kind && !store.expanded && !transitioning {
                Text(kind.title + "  ·  " + node.summary).font(.system(size: 12, weight: .medium))
                    .lineLimit(1).fixedSize().padding(.horizontal, 11).padding(.vertical, 7)
                    .background(.regularMaterial, in: .capsule)
                    .offset(y: 56).allowsHitTesting(false)
                    .transition(motion.reveal(y: -4))
            }
        }
        .animation(motion.feedback, value: hover)
        .allowsHitTesting(canOpen && !transitioning)
        .accessibilityHidden(!canOpen || node.visibility < 0.5)
        .onHover { inside in
            if inside { hover = kind } else if hover == kind { hover = nil }
        }
    }
}

private struct DockHitArea: Shape {
    let barWidth: CGFloat
    func path(in rect: CGRect) -> Path {
        var hit = Path()
        hit.addRect(CGRect(x: rect.midX - barWidth / 2, y: rect.minY, width: barWidth, height: 24))
        hit.addRect(CGRect(x: rect.minX, y: rect.minY + 24, width: rect.width, height: rect.height - 24))
        return hit
    }
}

private func ramp(_ value: Double, _ start: Double, _ end: Double) -> Double {
    let x = min(1, max(0, (value - start) / (end - start)))
    return x * x * (3 - 2 * x)
}

struct ResourceMark: View {
    let kind: AssetCategory
    var size: Double = 18
    var body: some View {
        if kind == .mcp {
            Canvas { ctx, dimensions in
                let scale = dimensions.width/24
                ctx.scaleBy(x: scale,y:scale)
                for i in 0..<2 {
                    var path = Path()
                    path.move(to:CGPoint(x:2,y:12))
                    path.addLine(to:CGPoint(x:10,y:4))
                    path.addCurve(to:CGPoint(x:14,y:8),control1:CGPoint(x:14,y:0),control2:CGPoint(x:18,y:4))
                    path.addLine(to:CGPoint(x:8,y:14))
                    path.addCurve(to:CGPoint(x:6,y:12),control1:CGPoint(x:6.7,y:15.3),control2:CGPoint(x:4.7,y:13.3))
                    path.addLine(to:CGPoint(x:13,y:5))
                    ctx.stroke(path,with:.foreground,style:StrokeStyle(lineWidth:1.65,lineCap:.round,lineJoin:.round))
                    if i == 0 { ctx.translateBy(x:24,y:23); ctx.rotate(by:.degrees(180)) }
                }
            }.frame(width:size,height:size)
        } else {
            Image(systemName:kind == .skills ? "document.badge.gearshape" : kind.symbol)
                .font(.system(size:size*0.91,weight:.medium)).frame(width:size,height:size)
        }
    }
}

private struct PulseWires: View {
    let nodes: [DockNode]
    let tint: Color
    let moving: Bool
    let rippleVisibility: Double
    let sampleTime: Double?
    let start: CGPoint
    @State private var epoch = CACurrentMediaTime()

    var body: some View {
        // During motion the hand already drives the wires. Once at rest
        // only this canvas needs display ticks.
        TimelineView(WorkspaceMotion.frames(active: moving && sampleTime == nil)) { _ in
            let pulse = WirePulse(elapsed: (sampleTime ?? CACurrentMediaTime()) - epoch)
            Canvas { ctx, _ in
                for node in nodes where node.wireEnd.y > 0 {
                    var ctx = ctx
                    ctx.opacity = node.visibility
                    let p = node.wireEnd
                    let end = CGPoint(x: start.x + p.x, y: start.y + p.y)
                    var line = Path()
                    line.move(to: start)
                    line.addCurve(to: end, control1: CGPoint(x: start.x, y: start.y + p.y * 0.59),
                                  control2: CGPoint(x: end.x, y: start.y + p.y * 0.41))
                    ctx.stroke(line, with: .color(tint.opacity(0.30)), lineWidth: 1.2)
                    ctx.fill(disc(at: end, radius: 2), with: .color(tint.opacity(0.80)))
                    guard moving else { continue }

                    if pulse.opacity > 0 {
                        drawLight(pulse, on: line, in: ctx)
                    }
                    if pulse.position == 1 && rippleVisibility > 0 {
                        let center = CGPoint(x: end.x, y: end.y + node.radius)
                        let rings = pulse.ripples(for: node.kind)
                        drawRipple(rings.primary, for: node, at: center, in: ctx)
                        if let echo = rings.echo {
                            drawRipple(echo, for: node, at: center, in: ctx)
                        }
                    }
                }
            }
        }
    }

    private func drawRipple(_ wave: WirePulse.Ripple, for node: DockNode, at center: CGPoint,
                            in context: GraphicsContext) {
        guard wave.opacity > 0, node.radius > 0 else { return }
        let art = RippleArtwork.artwork(for: node.kind)
        let scale = art.scale(radius: node.radius, distance: wave.distance)
        var ctx = context
        ctx.opacity *= wave.opacity * rippleVisibility
        ctx.translateBy(x: center.x, y: center.y)
        ctx.scaleBy(x: scale, y: scale)
        let stroke = StrokeStyle(lineWidth: 2.2 - 1.2 * wave.progress, lineCap: .round, lineJoin: .round)
        ctx.stroke(art.strokes, with: .color(tint.opacity(0.72)), style: stroke)
        if !art.glints.isEmpty {
            ctx.fill(art.glints, with: .color(tint.opacity(0.92)))
        }
    }

    private func drawLight(_ pulse: WirePulse, on line: Path, in context: GraphicsContext) {
        var ctx = context
        ctx.opacity *= pulse.opacity
        let from = max(0, pulse.position - 0.20)
        let tail = line.trimmedPath(from: from, to: pulse.position)
        guard let tip = tail.currentPoint else { return }
        let base = from > 0 ? line.trimmedPath(from: 0, to: from).currentPoint ?? start : start
        let streak = Gradient(colors: [tint.opacity(0), tint.opacity(0.42), tint])
        ctx.stroke(tail, with: .linearGradient(streak, startPoint: base, endPoint: tip),
                   style: StrokeStyle(lineWidth: 1.8, lineCap: .round))
        let glow = Gradient(colors: [tint.opacity(0.34), tint.opacity(0)])
        ctx.fill(disc(at: tip, radius: 8), with: .radialGradient(glow, center: tip, startRadius: 1, endRadius: 8))
        ctx.fill(disc(at: tip, radius: 2.4), with: .color(tint))
    }

    private func disc(at center: CGPoint, radius: CGFloat) -> Path {
        Path(ellipseIn: CGRect(x: center.x - radius, y: center.y - radius,
                               width: radius * 2, height: radius * 2))
    }
}
