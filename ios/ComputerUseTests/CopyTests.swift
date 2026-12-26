import XCTest
@testable import ComputerUse

final class CopyTests: XCTestCase {
    /// Every value of `Outcome` in computeruse/telemetry/events.py.
    private let outcomes = ["completed", "max_steps", "timeout", "budget_exceeded", "stuck", "model_error",
                            "computer_error", "guardrail_blocked", "cancelled", "internal_error"]

    func testEveryOutcomeHasItsOwnWords() {
        let results = outcomes.map { Copy.result(outcome: $0, reason: "raw", finalText: nil, steps: 40) }
        XCTAssertEqual(Set(results.map(\.title)).count, outcomes.count)
        XCTAssertFalse(results.contains { $0.title.contains("_") || $0.detail.isEmpty })
    }

    func testServerJargonIsNotShown() {
        let done = Copy.result(outcome: "completed", reason: "model ended its turn", finalText: nil, steps: 3)
        XCTAssertEqual(done.detail, "The agent finished without writing a summary.")
        let limit = Copy.result(outcome: "max_steps", reason: "reached max_steps=40", finalText: nil, steps: 40)
        XCTAssertEqual(limit.detail, "It stopped after 40 steps, before finishing.")
    }

    func testActionsReadAsWords() {
        XCTAssertEqual(Copy.action(kind: "scroll", action: .object(["scroll_direction": .string("down")]), fallback: "?"), "Scroll down")
        XCTAssertEqual(Copy.action(kind: "something_new", action: nil, fallback: "do a thing"), "do a thing")
    }

    func testThinkingHasAHeadline() {
        XCTAssertEqual(Copy.thinking("**Checking disks**\n\nRoot first.").title, "Checking disks")
        XCTAssertEqual(Copy.thinking("**Checking disks**\n\nRoot first.").detail, "Root first.")
        XCTAssertEqual(Copy.thinking("No headline").title, "No headline")
        XCTAssertNil(Copy.thinking("No headline").detail)
    }

    func testDemoTitle() {
        XCTAssertEqual(Copy.demoTitle("browser-smoke/wikipedia_article"), "Wikipedia article")
    }
}
