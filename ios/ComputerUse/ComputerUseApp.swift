import SwiftUI

@main
struct ComputerUseApp: App {
    @State private var model = AppModel()

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(model)
        }
    }
}

struct RootView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        Group {
            if let feed = model.feed {
                TabView {
                    ChatsView(feed: feed)
                        .tabItem { Label("Chats", systemImage: "bubble.left.and.text.bubble.right") }
                    SessionsView(feed: feed)
                        .tabItem { Label("Tasks", systemImage: "cursorarrow.rays") }
                        .badge(feed.needingApproval.count)
                    SchedulesView(api: feed.api)
                        .tabItem { Label("Schedules", systemImage: "calendar.badge.clock") }
                }
                .id(feed.api.server.id)  // switching servers starts every screen afresh
            } else {
                PairView()
            }
        }
        .onChange(of: scenePhase, initial: true) { _, phase in
            // iOS suspends sockets in the background, so reconnect on return instead of trusting a dead one.
            if phase == .active { model.feed?.start() }
            if phase == .background { model.feed?.stop() }
        }
    }
}
