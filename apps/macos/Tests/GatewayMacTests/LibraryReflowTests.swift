import Foundation
import Testing
@testable import GatewayMac

@Test(arguments: [
    (CGFloat(1200), 5, 3, CGFloat(215.8), CGFloat(231)),
    (CGFloat(900), 4, 2, CGFloat(203.75), CGFloat(267))
])
func inspectorReflowUsesItsFinalColumnCount(windowWidth: CGFloat, closedColumns: Int, openColumns: Int,
                                            closedItemWidth: CGFloat, openItemWidth: CGFloat) {
    let closed = LibraryGridLayout(availableWidth: windowWidth, inspectorPresented: false)
    let opened = LibraryGridLayout(availableWidth: windowWidth, inspectorPresented: true)

    #expect(closed.columnCount == closedColumns)
    #expect(opened.columnCount == openColumns)
    #expect(abs(closed.itemWidth - closedItemWidth) < 0.01)
    #expect(abs(opened.itemWidth - openItemWidth) < 0.01)
    #expect(abs(closed.itemWidth * CGFloat(closed.columnCount)
                + closed.spacing * CGFloat(closed.columnCount - 1) - closed.usableWidth) < 0.01)
    #expect(abs(opened.itemWidth * CGFloat(opened.columnCount)
                + opened.spacing * CGFloat(opened.columnCount - 1) - opened.usableWidth) < 0.01)
    #expect(opened.row(for: 0) == 0)
    #expect(opened.column(for: 0) == 0)
}

@Test(arguments: [
    (CGFloat(1200), 3, 42, 1),
    (CGFloat(900), 2, 63, 1)
])
func reflowKeepsDeepSelectionInItsLogicalRow(windowWidth: CGFloat, expectedColumns: Int,
                                             expectedRow: Int, expectedColumn: Int) {
    let layout = LibraryGridLayout(availableWidth: windowWidth, inspectorPresented: true)

    #expect(layout.columnCount == expectedColumns)
    #expect(layout.row(for: 127) == expectedRow)
    #expect(layout.column(for: 127) == expectedColumn)
}

@Test func reflowPreservesPartialTailRowsAndHandlesEmptyOrSingleResults() {
    let fiveColumns = LibraryGridLayout(availableWidth: 1200, inspectorPresented: false)
    let threeColumns = LibraryGridLayout(availableWidth: 1200, inspectorPresented: true)

    #expect(fiveColumns.rowCount(for: 0) == 0)
    #expect(fiveColumns.rowCount(for: 1) == 1)
    #expect(fiveColumns.items(inRow: 0, itemCount: 1) == [0])
    #expect(fiveColumns.rowCount(for: 128) == 26)
    #expect(fiveColumns.items(inRow: 25, itemCount: 128) == [125, 126, 127])
    #expect(threeColumns.rowCount(for: 128) == 43)
    #expect(threeColumns.items(inRow: 42, itemCount: 128) == [126, 127])
}
