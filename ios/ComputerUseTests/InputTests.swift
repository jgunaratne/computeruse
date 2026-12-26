import XCTest
@testable import ComputerUse

final class InputTests: XCTestCase {
    func testDisplayPointScalesAndClamps() {
        let view = CGSize(width: 400, height: 250)
        let display = CGSize(width: 1280, height: 800)
        func map(_ x: CGFloat, _ y: CGFloat) -> ScreenPoint {
            InputMapper.displayPoint(CGPoint(x: x, y: y), in: view, display: display)
        }
        XCTAssertEqual(map(200, 125), ScreenPoint(x: 640, y: 400))
        XCTAssertEqual(map(-5, 0), ScreenPoint(x: 0, y: 0))
        XCTAssertEqual(map(400, 250), ScreenPoint(x: 1279, y: 799))
    }

    func testTextBecomesTypingAndKeyPresses() {
        XCTAssertEqual(InputMapper.actions(forText: "hi\nthere\t", modifiers: []),
                       [.type("hi"), .key("Return"), .type("there"), .key("Tab")])
        XCTAssertEqual(InputMapper.actions(forText: "你好", modifiers: []), [.type("你好")])
    }

    func testModifiersMakeChords() {
        XCTAssertEqual(InputMapper.actions(forText: "c", modifiers: [.ctrl]), [.key("ctrl+c")])
        XCTAssertEqual(InputMapper.actions(forText: "T", modifiers: [.ctrl]), [.key("ctrl+shift+t")])
        XCTAssertEqual(InputMapper.actions(forText: "+", modifiers: [.ctrl]), [.key("ctrl+plus")])
        XCTAssertEqual(InputMapper.chord("Left", modifiers: [.shift, .alt]), "alt+shift+Left")
    }

    func testMacModifiers() {
        XCTAssertEqual(Modifier.superKey.label(isMac: true), "⌘ Cmd")
        XCTAssertEqual(Modifier.superKey.label(isMac: false), "Super")
        XCTAssertEqual(Set(Modifier.ordered(isMac: true)), Set(Modifier.allCases))
    }

    func testScrollFollowsTheContent() {
        var scroll = ScrollAccumulator()
        let point = ScreenPoint(x: 5, y: 6)
        XCTAssertEqual(scroll.push(dx: 0, dy: -10, at: point), [])
        let actions = scroll.push(dx: 0, dy: -40, at: point)
        XCTAssertEqual(actions, [InputAction(action: "scroll", coordinate: [5, 6], scrollDirection: "down", scrollAmount: 2)])
    }

    func testSignIn() {
        XCTAssertEqual(InputMapper.signIn(username: "me", password: "pw", submit: true),
                       [.type("me"), .key("Tab"), .type("pw"), .key("Return")])
    }

    func testParsesTheAccessLink() throws {
        let server = try XCTUnwrap(ServerProfile.parse(" http://box.local:8787/sessions/1?token=abc-_1 \n"))
        XCTAssertEqual(server.baseURL.absoluteString, "http://box.local:8787")
        XCTAssertEqual(server.token, "abc-_1")
        XCTAssertEqual(server.url("/api/events/ws", webSocket: true).absoluteString, "ws://box.local:8787/api/events/ws")
    }

    func testParsesABareAddress() {
        XCTAssertEqual(ServerProfile.parse("krang", token: "t")?.baseURL.absoluteString, "http://krang:8787")
        XCTAssertEqual(ServerProfile.parse("https://cu.example.com")?.baseURL.absoluteString, "https://cu.example.com")
        XCTAssertNil(ServerProfile.parse("ftp://box"))
        XCTAssertNil(ServerProfile.parse(""))
    }

    func testKeepsAPathInFrontOfTheServer() throws {
        let server = try XCTUnwrap(ServerProfile.parse("https://node.example/computer/", token: "t"))
        XCTAssertEqual(server.url("/api/threads").absoluteString, "https://node.example/computer/api/threads")
        XCTAssertEqual(server.url("/api/events/ws", webSocket: true).absoluteString, "wss://node.example/computer/api/events/ws")
        XCTAssertEqual(ServerProfile.parse("https://node.example/computer/chats/1")?.baseURL.absoluteString, "https://node.example/computer")
    }

    func testWarnsOnlyAboutPublicPlainHTTP() {
        func exposed(_ address: String) -> Bool? { ServerProfile.parse(address)?.isExposed }
        XCTAssertEqual(exposed("192.168.1.50"), false)
        XCTAssertEqual(exposed("100.101.102.103"), false)
        XCTAssertEqual(exposed("krang.tail1234.ts.net"), false)
        XCTAssertEqual(exposed("https://cu.example.com"), false)
        XCTAssertEqual(exposed("cu.example.com"), true)
        XCTAssertEqual(exposed("172.32.0.1"), true)
        XCTAssertEqual(exposed("10.example.com"), true)
    }
}
