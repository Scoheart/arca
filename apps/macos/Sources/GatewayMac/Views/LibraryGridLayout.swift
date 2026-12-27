import Foundation

/// Resolves grid columns and slot widths from the inspector's final geometry.
struct LibraryGridLayout: Equatable {
    let compact: Bool
    let horizontalPadding: CGFloat
    let inspectorGap: CGFloat
    let inspectorWidth: CGFloat
    let spacing: CGFloat
    let usableWidth: CGFloat
    let columnCount: Int
    let itemWidth: CGFloat

    init(availableWidth: CGFloat, inspectorPresented: Bool) {
        compact = availableWidth < 1020
        horizontalPadding = compact ? 44 : 68
        inspectorGap = compact ? 18 : 26
        inspectorWidth = compact ? 287 : min(390, max(287, availableWidth * 0.32))
        let minimumCardWidth: CGFloat = compact ? 184 : 205
        spacing = 12
        let inspectorReservation = inspectorPresented ? inspectorGap + inspectorWidth : 0
        usableWidth = max(0, availableWidth - horizontalPadding - 5 - inspectorReservation)
        columnCount = max(1, Int((usableWidth + spacing) / (minimumCardWidth + spacing)))
        itemWidth = max(0, (usableWidth - CGFloat(columnCount - 1) * spacing) / CGFloat(columnCount))
    }

    func row(for itemIndex: Int) -> Int {
        max(0, itemIndex) / columnCount
    }

    func column(for itemIndex: Int) -> Int {
        max(0, itemIndex) % columnCount
    }

    func rowCount(for itemCount: Int) -> Int {
        let count = max(0, itemCount)
        return count == 0 ? 0 : (count + columnCount - 1) / columnCount
    }

    func items(inRow row: Int, itemCount: Int) -> [Int] {
        let count = max(0, itemCount)
        guard row >= 0, row < rowCount(for: count) else { return [] }
        let start = row * columnCount
        return Array(start..<min(start + columnCount, count))
    }
}
