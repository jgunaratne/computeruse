import XCTest
@testable import ComputerUse

/// Decodes responses captured from a real server, so a renamed field fails here and not on the phone.
final class WireTests: XCTestCase {
    private func fixture<T: Decodable>(_ name: String, as type: T.Type = T.self) throws -> T {
        let url = try XCTUnwrap(Bundle(for: Self.self).url(forResource: name, withExtension: "json"))
        return try JSONDecoder().decode(T.self, from: Data(contentsOf: url))
    }

    func testOptionsDecode() throws {
        XCTAssertEqual(try fixture("config", as: ServerConfig.self).defaults.maxSteps, 40)
        XCTAssertTrue(try fixture("backends", as: [Backend].self).contains { $0.id == "simulated" && $0.available })
        XCTAssertFalse(try fixture("demo_tasks", as: [DemoTask].self).isEmpty)
    }

    func testSessionUnderControl() throws {
        let session: Session = try fixture("session_controlled")
        XCTAssertEqual(session.status, .paused)
        XCTAssertTrue(session.operatorHasControl)
        XCTAssertEqual(session.maxSteps, 30)
        XCTAssertFalse(session.terminal)
    }

    func testUnknownStatusDoesNotFailDecoding() throws {
        XCTAssertEqual(try JSONDecoder().decode([SessionStatus].self, from: Data(#"["hibernating"]"#.utf8)), [.unknown])
    }

    func testFeedMessage() throws {
        let message: SocketMessage = try fixture("feed_event")
        XCTAssertEqual(message.type, "event")
        XCTAssertNotNil(message.session)
    }

    func testSchedule() throws {
        let schedule = try XCTUnwrap(try fixture("schedules", as: [Schedule].self).first)
        XCTAssertFalse(schedule.isActive)
        XCTAssertEqual(schedule.lastRun?.status, "completed")
    }

    func testTimeline() throws {
        let events: [SessionEvent] = try fixture("session_events")
        var timeline = Timeline(events: events)
        let steps = timeline.entries.filter { if case .step = $0.kind { return true } else { return false } }
        XCTAssertEqual(steps.map(\.title), ["Click", "Type “hello world”", "Press ctrl+s"])
        XCTAssertTrue(steps.allSatisfy { $0.kind == .step(.succeeded) })
        XCTAssertEqual(steps.first?.frameSeq, 3, "a step shows the screen from before it ran")
        XCTAssertEqual(timeline.maxSteps, 60, "the raised budget wins over the original one")
        XCTAssertNil(timeline.approval)

        let count = timeline.entries.count
        events.forEach { timeline.apply($0) }
        XCTAssertEqual(timeline.entries.count, count, "replayed events are ignored")
    }

    func testChats() throws {
        let listed = try XCTUnwrap(try fixture("chats", as: [Chat].self).first)
        XCTAssertNil(listed.sessions)
        let chat: Chat = try fixture("chat")
        XCTAssertEqual(chat.sessions?.count, 2)
        XCTAssertEqual(chat.memory.first?.text, "Backups are kept on the NAS")
        XCTAssertTrue(chat.sessions?.first?.isTerminal ?? false)
    }

    func testThinkingAndMemoryAreShown() throws {
        let entries = Timeline(events: try fixture("chat_events")).entries
        XCTAssertEqual(entries.first { $0.kind == .thinking }?.title, "Checking disk space")
        XCTAssertTrue(entries.contains { $0.detail == "Backups are kept on the NAS" })
    }

    func testApprovalShowsTheWholeCommand() throws {
        let timeline = Timeline(events: try fixture("approval_events"))
        let approval = try XCTUnwrap(timeline.approval)
        XCTAssertEqual(approval.textToType, "sudo rm -rf /tmp/scratch/some/very/long/path/that/the/label/truncates")
        XCTAssertFalse(approval.hasTarget)
    }

    func testRequestsOmitUnsetFields() throws {
        func json(_ value: some Encodable) throws -> JSONValue {
            try JSONDecoder().decode(JSONValue.self, from: JSONEncoder().encode(value))
        }
        // The action models forbid extra fields, so a stray null would be rejected.
        XCTAssertEqual(try json(InputMessage(action: .key("Return"))),
                       .object(["type": .string("input"), "action": .object(["action": .string("key"), "text": .string("Return")])]))
        XCTAssertEqual(try json(ControlRequest(command: .releaseControl, resume: true)),
                       .object(["command": .string("release_control"), "resume": .bool(true)]))
    }
}
