import GatewayCore
import SwiftUI

struct AgentHand: View {
    @Bindable var store: LibraryStore
    var motion = WorkspaceMotion()
    @State private var position: Int
    @State private var travel: HandTravel?
    @State private var dragStart: Double?
    @State private var dragging: Double?
    @State private var deckRevision = 0
    @FocusState private var focused: Bool
    private var agents: [Agent] { store.ordered }

    init(store: LibraryStore) {
        self.store = store
        _position = State(initialValue: store.ordered.firstIndex { $0.id == store.current } ?? 0)
    }

    var body: some View {
        GeometryReader { proxy in
            if let agent = store.selection, !agents.isEmpty {
                let busy = travel != nil || dragging != nil
                let destination = dragging.map { Int($0.rounded()) } ?? position
                let hand = agents
                let preview = busy ? hand[HandTravel.wrapped(destination, count: hand.count)] : agent
                let upcoming = [3, -3, 4, -4].map { hand[HandTravel.wrapped(destination + $0, count: hand.count)].logo }
                HandStage(store: store, size: proxy.size, agent: preview, moving: busy,
                          travel: travel, restingCursor: dragging ?? Double(position), toggle: toggle) { layout, cursor in
                    cards(layout, cursor: cursor)
                        .panelSwap(deckRevision, y: 8)
                        .background {
                            CardSwipeRegion(enabled: store.route == .agents && !store.finding && dragging == nil && hand.count > 1) {
                                stepBy($0)
                            }
                        }
                        .simultaneousGesture(dragGesture(layout))
                        .position(x: proxy.size.width / 2, y: layout.anchor)
                }
                .task(id: upcoming) { await store.marks.prepareBadges(upcoming) }
                .task(id: travel) {
                    guard let movement = travel else { return }
                    let remaining = movement.start + movement.duration - CACurrentMediaTime()
                    if remaining > 0 { try? await Task.sleep(for: .seconds(remaining)) }
                    guard !Task.isCancelled, travel == movement else { return }
                    travel = nil
                }
                .coordinateSpace(name: "hand")
                .focusable().focused($focused).focusEffectDisabled()
                .onKeyPress(keys: [.leftArrow, .rightArrow]) { press in
                    stepBy(press.key == .leftArrow ? -1 : 1, repeating: press.phase == .repeat)
                    return .handled
                }
                .onKeyPress(.space) { toggle(); return .handled }
                .onKeyPress(.escape) { if store.expanded { toggle() }; return .handled }
                .onAppear { focused = true }
                .onChange(of: store.current) { sync() }
                .onChange(of: agents.map(\.id)) { sync(reordered: true) }
                .onChange(of: store.finding) { if !store.finding { focused = true } }
                .onChange(of: motion.reduced) {
                    if motion.reduced { travel = nil }
                }
            }
        }
        .clipped()
        .overlay(alignment: .bottom) {
            VStack(spacing: 6) {
                if !store.expanded, agents.count > 1, let current = store.selection,
                   let index = agents.firstIndex(where: { $0.id == current.id }) {
                    DeckPosition(index: index, agents: agents, color: store.marks.mark(current.logo).color(black: 0.18)) { slot in
                        guard agents.indices.contains(slot), dragging == nil else { return }
                        move(to: slot)
                    }
                }
                AgentSearchButton { store.finding = true }
            }
            .padding(.bottom, 20)
        }
    }

    private func cards(_ layout: HandLayout, cursor: Double) -> some View {
        let base = Int(floor(cursor))
        let settled = travel == nil && dragging == nil
        let hand = agents
        return ZStack {
            ForEach((base - 2)...(base + 3), id: \.self) { index in
                let pose = layout.card(index, cursor: cursor)
                let card = hand[HandTravel.wrapped(index, count: hand.count)]
                if pose.opacity > 0 {
                    Face(agent: card, cache: store.marks, span: layout.span, width: layout.cardWidth, h: layout.cardHeight,
                         focus: pose.focus, alignment: pose.alignment, titleWhite: pose.titleWhite,
                         lift: layout.progress * pose.focus, parallax: pose.focus > 0 ? pose.x * 0.06 : 0,
                         prepare: pose.depth >= 89, active: settled && index == position,
                         action: { choose(index) }, detail: { store.open(card.id) })
                        .equatable()
                        .id(card.id)
                        .scaleEffect(pose.scale)
                        .rotationEffect(.degrees(pose.degrees))
                        .opacity(pose.opacity)
                        .offset(x: pose.x, y: pose.y)
                        .zIndex(pose.depth)
                        .allowsHitTesting(pose.opacity > 0.45)
                        .accessibilityHidden(pose.opacity <= 0.45)
                        .transition(.identity)
                }
            }
        }
        .frame(width: layout.span, height: layout.cardHeight)
    }

    private func dragGesture(_ layout: HandLayout) -> some Gesture {
        DragGesture(minimumDistance: 8, coordinateSpace: .named("hand"))
            .onChanged { event in
                if dragStart == nil {
                    dragStart = displayedCursor(at: CACurrentMediaTime())
                    travel = nil
                }
                guard let origin = dragStart else { return }
                let amount = -event.translation.width / (layout.cardWidth * 0.62)
                dragging = origin + min(1, max(-1, amount))
            }
            .onEnded { event in
                guard let origin = dragStart else { return }
                let amount = -event.predictedEndTranslation.width / (layout.cardWidth * 0.62)
                let speed = -event.velocity.width / (layout.cardWidth * 0.62)
                move(to: Int((origin + min(1, max(-1, amount * 1.6))).rounded()), speed: speed)
            }
    }

    private func displayedCursor(at time: Double) -> Double {
        dragging ?? travel?.cursor(at: time) ?? Double(position)
    }

    private func sync(reordered: Bool = false) {
        guard let selected = agents.firstIndex(where: { $0.id == store.current }) else { return }
        let current = Int(displayedCursor(at: CACurrentMediaTime()).rounded())
        guard reordered || dragging != nil ||
                HandTravel.wrapped(position, count: agents.count) != selected else { return }
        if !reordered, let slot = HandTravel.nearbySlot(selected, from: current, count: agents.count) {
            move(to: slot)
        } else {
            travel = nil
            dragging = nil
            dragStart = nil
            position = selected
            deckRevision += 1
        }
    }

    private func choose(_ index: Int) {
        if index != position { move(to: index) }
        else if travel == nil && dragging == nil { toggle() }
    }

    private func stepBy(_ direction: Int, repeating: Bool = false) {
        let next = travel?.next(direction, at: CACurrentMediaTime(), repeating: repeating) ?? (position + direction)
        if next != position { move(to: next) }
    }

    private func move(to target: Int, speed: Double = 0) {
        guard !agents.isEmpty else { return }
        let now = CACurrentMediaTime()
        let cursor = displayedCursor(at: now)
        dragStart = nil
        dragging = nil
        position = target
        // Routing follows the input immediately. Only the presentation is
        // deferred, so Command-Return or a reorder cannot resurrect the old ID.
        store.selectHandSlot(target)
        let distance = abs(cursor - Double(target))
        if motion.reduced || distance < 0.001 || distance > 2.5 {
            travel = nil
            if distance >= 0.001 { deckRevision += 1 }
        } else {
            travel = travel?.redirected(to: target, at: now)
                ?? HandTravel(from: cursor, to: target, at: now, velocity: speed)
        }
    }

    private func toggle() {
        store.expanded.toggle()
    }
}

struct DeckPosition: View {
    let index: Int
    let agents: [Agent]
    let color: Color
    let select: (Int) -> Void
    @State private var preview: Int?
    @GestureState private var dragging = false
    private let width: CGFloat = 184
    var motion = WorkspaceMotion()

    static func slot(at x: CGFloat, width: CGFloat, count: Int) -> Int? {
        guard width > 0, count > 0 else { return nil }
        return Int((min(1, max(0, x / width)) * CGFloat(count - 1)).rounded())
    }

    var body: some View {
        let count = agents.count
        let visible = preview.flatMap { agents.indices.contains($0) ? $0 : nil }
        let shown = visible ?? index
        let slots = min(count, 32)
        let selected = Int((Double(shown * (slots - 1)) / Double(max(1, count - 1))).rounded())
        HStack(spacing: 9) {
            Text(String(format: "%02d", shown + 1)).contentTransition(motion.number)
            HStack(spacing: 0) {
                ForEach(0..<slots, id: \.self) { i in
                    Capsule()
                        .fill(i == selected ? color : .secondary.opacity(0.34))
                        .frame(width: 3, height: i == selected ? 15 : abs(i - selected) == 1 ? 9 : 5)
                        .frame(maxWidth: .infinity)
                }
            }
            .frame(width: width, height: 22).contentShape(.rect)
            .onContinuousHover { phase in
                guard !dragging else { return }
                switch phase {
                case .active(let point): preview = Self.slot(at: point.x, width: width, count: count)
                case .ended: preview = nil
                }
            }
            .gesture(DragGesture(minimumDistance: 0)
                .updating($dragging) { _, active, _ in active = true }
                .onChanged { event in
                    preview = Self.slot(at: event.location.x, width: width, count: count)
                }
                .onEnded { event in
                    defer { preview = nil }
                    guard (-16...38).contains(event.location.y),
                          let target = Self.slot(at: event.location.x, width: width, count: count) else { return }
                    select(target)
                })
            Text(String(format: "%02d", count)).foregroundStyle(.secondary)
        }
        .font(.system(size: 11, weight: .medium, design: .rounded).monospacedDigit())
        .animation(motion.feedback, value: index)
        .overlay(alignment: .top) {
            if let visible {
                let agent = agents[visible]
                Text(agent.name + " · " + agent.kind).lineLimit(1)
                    .font(.callout.weight(.medium)).padding(.horizontal, 12).padding(.vertical, 6)
                    .liquidSurface(14).offset(y: -33).allowsHitTesting(false)
            }
        }
        .accessibilityRepresentation {
            Slider(value: Binding(
                get: { Double(index + 1) },
                set: { value in
                    guard value.isFinite, value >= 1, value <= Double(count) else { return }
                    select(Int(value.rounded()) - 1)
                }
            ), in: 1...Double(max(count, 2)), step: 1) {
                Text("Agent position")
            }
            .accessibilityValue("Agent \(index + 1) of \(count)")
        }
    }
}

private struct AgentSearchButton: View {
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 10) {
                Image(systemName: "magnifyingglass")
                    .font(.system(size: 15, weight: .medium))
                    .foregroundStyle(.black.opacity(0.80))
                Text("Search Agents")
                    .font(.system(size: 13.5, weight: .medium))
                    .foregroundStyle(.black.opacity(0.66))
                Spacer(minLength: 16)
                Text("⌘K")
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(.black.opacity(0.57))
                    .padding(.horizontal, 7)
                    .frame(height: 22)
                    .background(.black.opacity(0.045), in: RoundedRectangle(cornerRadius: 6))
                    .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(.black.opacity(0.055), lineWidth: 0.6))
            }
            .padding(.leading, 16)
            .padding(.trailing, 12)
            .frame(width: 250, height: 44)
            .contentShape(.capsule)
            .glassEffect(.regular.tint(.black.opacity(0.018)).interactive(), in: .capsule)
            .shadow(color: .black.opacity(0.078), radius: 8, y: 3)
        }
        .buttonStyle(.plain)
        .accessibilityLabel("Search Agents")
        .help("Search Agents  ⌘K")
    }
}

private struct Face: View, Equatable {
    let agent: Agent
    let cache: MarkCache
    let span, width, h, focus, alignment, titleWhite, lift, parallax: Double
    let prepare, active: Bool
    let action: () -> Void
    let detail: () -> Void
    var motion = WorkspaceMotion()
    @State private var overFace = false
    @State private var hovering = false
    @FocusState private var focused: Bool
    @State private var artwork: NSImage?

    // The slot and agent identities scope both actions. Keep translations,
    // rotation and scale outside so a travelling side card stays intact.
    nonisolated static func == (a: Self, b: Self) -> Bool {
        a.cache === b.cache && a.agent.id == b.agent.id && a.agent.name == b.agent.name &&
        a.agent.logo == b.agent.logo && a.agent.version == b.agent.version && a.agent.kind == b.agent.kind &&
        a.span == b.span && a.width == b.width && a.h == b.h && a.focus == b.focus && a.alignment == b.alignment &&
        a.titleWhite == b.titleWhite && a.lift == b.lift && a.parallax == b.parallax &&
        a.prepare == b.prepare && a.active == b.active
    }

    private var caption: String {
        [agent.kind, agent.version.map { $0.hasPrefix("v") ? $0 : "v" + $0 }].compactMap { $0 }.joined(separator: " · ")
    }
    var body: some View {
        let mark = cache.mark(agent.logo)
        let pad = width * 0.066
        let shape = RoundedRectangle(cornerRadius: width * 0.067, style: .continuous)
        let tilt = (hovering || focused) && !motion.reduced
        let compactWidth = min(width * 0.41, (span - width * 1.9) * 0.45)
        let titleWidth = compactWidth + (width - 2 * pad - compactWidth) * focus
        let titleBottom = h * (0.89 - 0.15 * focus + 0.07 * lift)
        let fontSize = 17.5 + (min(30, width * 0.08) - 17.5) * focus
        let iconSize = 46 + (min(53, width * 0.14) - 46) * focus
        ZStack(alignment: .topLeading) {
            if focus > 0 {
                ZStack {
                    LinearGradient(colors: [mark.color(black: 0.67), mark.color(black: 0.32), mark.color(white: 0.32)],
                                   startPoint: .bottomLeading, endPoint: .topTrailing)
                    RadialGradient(colors: [.white.opacity(0.12), .clear], center: .topTrailing, startRadius: 0, endRadius: width*0.65)
                    if let relief = artwork ?? mark.relief {
                        let detailed = ["crush", "hermes", "jcode", "mimo-code", "omi-cli", "strands-cli", "dl"].contains(agent.logo)
                        ForEach(detailed ? [1.0] : [1.16, 1.0], id: \.self) { factor in
                            Image(nsImage: relief).resizable().interpolation(.high).scaledToFit()
                                .frame(width: width * 0.435, height: h * 0.805).scaleEffect(factor)
                                .opacity(factor == 1 ? 1 : 0.105)
                                .rotationEffect(.degrees(agent.logo == "gemini" || agent.logo == "boltai" ? 0 : -6))
                                .position(x: width * 0.747 + (motion.reduced ? 0 : parallax), y: h * 0.465)
                                .mask(LinearGradient(stops: [.init(color:.clear,location:0.45),.init(color:.white,location:0.68),
                                                            .init(color:.white.opacity(0.77),location:1)],
                                                     startPoint:.leading, endPoint:.trailing))
                        }
                    }
                }.opacity(focus * 0.91).allowsHitTesting(false)
            }
            AgentGlyph(agent: agent, cache: cache, size: iconSize)
                .offset(x: pad + (width - 2 * pad - iconSize) * alignment, y: h * 0.108)
            shape.fill(.clear).contentShape(shape)
                .onTapGesture(perform: action)
                .accessibilityLabel(agent.name)
                .accessibilityAction(named: active ? "Toggle capabilities" : "Select agent", action)

            // One label and one glyph follow each physical card. Swapping two
            // copies here creates a ghost image halfway through the handoff.
            TitleAnchor(fraction: alignment, limit: titleWidth) {
                VStack(alignment: .leading, spacing: 9 * focus) {
                    Button(action: detail) {
                        HStack(spacing: 7 * focus) {
                            Text(agent.name)
                                .font(.system(size: fontSize, weight: .semibold))
                                .tracking(-0.85 * focus).lineLimit(focus < 0.2 ? 2 : 1)
                                .minimumScaleFactor(0.64)
                                .multilineTextAlignment(alignment > 0.5 ? .trailing : .leading)
                            ZStack {
                                RoundedRectangle(cornerRadius: 3).fill(.white.opacity(0.45)).frame(width: 14, height: 15)
                                    .rotationEffect(.degrees(tilt ? -17 : 0)).offset(x: -3, y: 1)
                                Image(systemName: "text.rectangle.fill").font(.system(size: 18))
                                    .rotationEffect(.degrees(tilt ? 6 : 0)).offset(x: tilt ? 2 : -3, y: -1)
                            }
                            .frame(width: 23 * focus)
                            .opacity(active ? (hovering || focused ? 1 : 0.7) : 0)
                        }.contentShape(.rect)
                    }
                    .buttonStyle(PressFeedback(scale: 0.986)).focused($focused)
                    .accessibilityLabel("Open " + agent.name)
                    .onHover { hovering = $0 }
                    .animation(motion.feedback, value: hovering || focused)
                    Text(caption).font(.system(size: 12.5, weight: .medium))
                        .frame(width: 190 * focus, height: 15 * focus, alignment: .leading).opacity(0.8 * max(0, 2 * focus - 1))
                        .clipped().allowsHitTesting(false)
                }
                .foregroundStyle(Color(white: titleWhite))
                .fixedSize(horizontal: false, vertical: true)
            }
            .frame(width: width - 2 * pad, height: h)
            .offset(x: pad, y: titleBottom - h).allowsHitTesting(active).accessibilityHidden(!active)
        }
        .frame(width: width, height: h)
        .clipShape(shape)
        .background {
            // The silhouette is independent of the text and embossed artwork.
            shape.fill(LinearGradient(colors: [mark.color(white: 0.88).opacity(0.55),
                                                mark.color(white: 0.58).opacity(0.72)],
                                      startPoint: .topLeading, endPoint: .bottomTrailing))
                .liquidSurface(width * 0.067)
                .clipShape(shape)
                .shadow(color: .black.opacity(0.11 + 0.08*focus), radius: 10 + 9*focus, y: 6 + 6*focus)
        }
        .contentShape(.interaction, shape)
        .overlay(shape.stroke(.white.opacity(0.32), lineWidth: 0.8).allowsHitTesting(false))
        .onHover { overFace = $0 }
        .offset(y: overFace && !motion.reduced ? -3 * (1 - focus) : 0)
        .animation(motion.feedback, value: overFace)
        .task(id: prepare ? agent.logo : nil) {
            // Only the center and its immediate neighbors need a relief.
            guard prepare else { return }
            artwork = cache.mark(agent.logo).relief
            guard artwork == nil else { return }
            let prepared = await cache.artwork(agent.logo)
            if !Task.isCancelled { withAnimation(motion.feedback) { artwork = prepared } }
        }
    }
}

private struct TitleAnchor: Layout {
    let fraction, limit: CGFloat
    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        proposal.replacingUnspecifiedDimensions()
    }
    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        guard let label = subviews.first else { return }
        label.place(at: .init(x: bounds.minX + fraction * bounds.width, y: bounds.maxY),
                    anchor: UnitPoint(x: fraction, y: 1), proposal: .init(width: limit, height: nil))
    }
}
