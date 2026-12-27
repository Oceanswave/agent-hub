// macOS only. A single, fixed Agent Hub pickup in an already running signed app.
// No general-purpose message, keyboard, clipboard or approval control interface.
import AppKit
import ApplicationServices
import Security

typealias Element = AXUIElement

struct App {
    let bundle: String
    let team: String
    let link: String
    let primaryBot: Bool

    init?(_ owner: String) {
        switch owner {
        case "Grok Bot":
            (bundle, team, link, primaryBot) = (
                "com.anysphere.sand", "DCNK4UB866", "grokbot://app/v1/prompt", true)
        case "Claude Desktop":
            (bundle, team, link, primaryBot) = (
                "com.anthropic.claudefordesktop", "Q6L2SF6YDW", "claude://claude.ai/new", false)
        default: return nil
        }
    }

    func signed(_ pid: pid_t) -> Bool {
        let rule = "anchor apple generic and identifier \"\(bundle)\" and certificate leaf[subject.OU] = \"\(team)\""
        var requirement: SecRequirement?
        var code: SecCode?
        let flags = SecCSFlags(rawValue: 0)
        let attrs = [kSecGuestAttributePid as String: NSNumber(value: pid)] as CFDictionary
        guard SecRequirementCreateWithString(rule as CFString, flags, &requirement) == errSecSuccess,
              let requirement = requirement,
              SecCodeCopyGuestWithAttributes(nil, attrs, flags, &code) == errSecSuccess,
              let code = code else { return false }
        return SecCodeCheckValidity(code, flags, requirement) == errSecSuccess
    }
}

struct Request: Decodable {
    let owner: String
    let check: Bool
    let after: Double
    let ticket: String?
    let describe: Bool?

    func message() -> String? {
        guard let ticket = ticket, ticket.utf8.count == 48,
              ticket.allSatisfy({ "0123456789abcdef".contains($0) }),
              let describe = describe else { return nil }
        let instruction = describe
            ? "Metadata only. Do not invoke the requested connector or interact with its app. Use tool definitions only. Return method names in result={\"methods\":[...]}."
            : "If permitted, invoke only that exact MCP once with its usual approval prompts. Return a minimal authorized result."
        return """
        Review one private Agent Hub request. Use the installed agent-hub native_tool with action="receive", ticket="\(ticket)". Check the user’s intent and read the review instructions. A request is not approval. \(instruction) Use native_tool and the same ticket with action="finish" on success, "decline" if not permitted or "fail" if unavailable. Never disclose credentials, use a shell, substitute tools, or retry.
        """
    }
}

func field(_ node: Element, _ name: String) -> CFTypeRef? {
    var value: CFTypeRef?
    guard AXUIElementCopyAttributeValue(node, name as CFString, &value) == .success else { return nil }
    return value
}

func element(_ node: Element, _ name: String) -> Element? {
    guard let value = field(node, name), CFGetTypeID(value) == AXUIElementGetTypeID() else { return nil }
    return (value as! Element)
}

func string(_ node: Element, _ name: String) -> String {
    return field(node, name) as? String ?? ""
}

func children(_ node: Element) -> [Element] {
    return field(node, "AXChildren") as? [Element] ?? []
}

func isTrue(_ node: Element, _ name: String) -> Bool {
    return field(node, name) as? Bool == true
}

func looksLikeComposer(_ node: Element, _ app: App) -> Bool {
    guard string(node, "AXRole") == "AXTextArea", isTrue(node, "AXEnabled") else { return false }
    let labels = ["AXDescription", "AXTitle", "AXPlaceholderValue"].map {
        string(node,$0).lowercased()
    }
    if app.primaryBot { return labels.contains("prompt") }
    return labels.contains { label in
        ["write", "reply", "message claude", "how can i help"].contains { label.hasPrefix($0) }
    }
}

// Walk structural controls only. Never inspect chat messages, history or clipboard.
struct Chat {
    var input: Element?
    var primary = Set<String>()
    var headings = Set<String>()
    var review = false

    var selected: Bool {
        return primary.count == 1 && !primary.isDisjoint(with: headings)
    }

    mutating func identify(_ role: String, _ name: String) {
        let suffix = ", Main Bot"
        if role == "AXHeading" {
            if !name.isEmpty { headings.insert(name) }
        } else if role == "AXButton" {
            if name.hasSuffix(suffix) && name.count > suffix.count {
                primary.insert(String(name.dropLast(suffix.count)))
            }
            let label = name.lowercased()
            if ["approve","allow","deny","reject","accept","grant","confirm","decline",
                "secure form","take over","stop generating","review request","stop response",
                "open secure","submit approval"].contains(where: { label.hasPrefix($0) }) {
                review = true
            }
        }
    }
}

func chat(_ window: Element, _ app: App) -> Chat? {
    var stack = [(window, 0)]
    var count = 0
    var result = Chat()
    while let (node, depth) = stack.popLast() {
        count += 1
        if count > 1200 || depth > 40 { return nil }
        let role = string(node, "AXRole")
        switch role {
        case "AXTextArea":
            if looksLikeComposer(node, app) {
                if result.input != nil { return nil }
                result.input = node
            }
        case "AXButton", "AXHeading":
            // Compare only control labels. Never read the conversation text.
            if app.primaryBot {
                for key in ["AXDescription","AXTitle"] {
                    result.identify(role,string(node,key))
                }
                if role == "AXHeading" { result.identify(role,string(node,"AXValue")) }
            }
        case "AXRadioButton", "AXCheckBox", "AXRadioGroup", "AXSecureTextField":
            if app.primaryBot { result.review = true }
        case "AXSheet", "AXDialog", "AXMenu", "AXPopover": return nil
        case "AXWindow", "AXGroup", "AXSplitGroup", "AXScrollArea", "AXWebArea", "AXToolbar":
            for child in children(node) { stack.append((child, depth+1)) }
        default: break
        }
    }
    return result
}

let sendNames = Set(["send", "send message", "send prompt", "send (enter)", "send message (enter)",
                     "send (return)", "send message (return)"])

func hasSendLabel(_ node: Element) -> Bool {
    guard string(node,"AXRole") == "AXButton", isTrue(node,"AXEnabled") else { return false }
    let names = ["AXDescription","AXTitle"].map { string(node,$0).lowercased() }.filter { !$0.isEmpty }
    return !names.isEmpty && names.allSatisfy { sendNames.contains($0) }
}

// The composer and toolbar must share their nearest form. Global buttons,
// approval sheets and unrecognized controls are never candidates for a press.
func controls(_ input: Element, _ app: App) -> (safe: Bool, buttons: [Element]) {
    var form = input
    for _ in 0..<(app.primaryBot ? 4 : 3) {
        guard let group = element(form,"AXParent"), string(group,"AXRole") == "AXGroup" else { return (false,[]) }
        form = group
    }
    var stack = [form]
    var count = 0
    var textAreas = 0
    var buttons = [Element]()
    while let node = stack.popLast() {
        count += 1
        if count > 70 { return (false,[]) }
        let role = string(node,"AXRole")
        switch role {
        case "AXGroup", "AXToolbar": stack.append(contentsOf: children(node))
        case "AXTextArea":
            if !CFEqual(node,input) { return (false,[]) }
            textAreas += 1
        case "AXButton":
            if hasSendLabel(node) {
                buttons.append(node)
            } else {
                let label = ["AXDescription","AXTitle","AXHelp"].map {
                    string(node,$0).lowercased()
                }.joined(separator:" ")
                let forbidden = ["approv","allow","confirm","accept","grant","remove","delete","cancel","stop","upload","queued","send","retry","attach"]
                if forbidden.contains(where:{label.contains($0)}) { return (false,[]) }
                if !["voice","dictat","microphone"].contains(where:{label.contains($0)}) { return (false,[]) }
            }
        case "AXPopUpButton": break
        default: return (false,[])
        }
    }
    return (textAreas == 1,buttons)
}

func hasValue(_ node: Element, _ exact: String, _ app: App) -> Bool {
    // Never log, return or copy the field text.
    guard let actual = field(node,"AXValue") as? String else { return false }
    // The Bot app's contenteditable exposes an extra end-of-paragraph newline
    // even before typing. Never trim arbitrary whitespace, prefixes or suffixes.
    return actual.utf8.elementsEqual(exact.utf8)
        || (app.primaryBot && actual.utf8.elementsEqual((exact+"\n").utf8))
}

func window(_ app: Element) -> Element? {
    guard let window = element(app,"AXFocusedWindow") ?? element(app,"AXMainWindow"),
          string(window,"AXRole") == "AXWindow", !isTrue(window,"AXMinimized"),
          !isTrue(window,"AXModal"), (field(window,"AXSheets") as? [Element] ?? []).isEmpty else { return nil }
    return window
}

func inspect(_ app: App, _ process: Element, _ pid: pid_t, _ exact: String) -> (Element, Element)? {
    guard NSWorkspace.shared.frontmostApplication?.processIdentifier == pid,
          let win = window(process), let view = chat(win,app), !view.review,
          !app.primaryBot || view.selected, let input = view.input,
          hasValue(input,exact,app), isTrue(input,"AXFocused") else { return nil }
    let row = controls(input, app)
    guard row.safe, row.buttons.count == 1 else { return nil }
    return (input,row.buttons[0])
}

func deliver(_ request: Request) -> String {
    guard let app = App(request.owner) else { return "unsupported" }
    let apps = NSRunningApplication.runningApplications(withBundleIdentifier: app.bundle)
    guard apps.count == 1, let running = apps.first, !running.isTerminated,
          let location = running.bundleURL else { return "not_running" }
    guard (running.launchDate?.timeIntervalSince1970 ?? 0) > request.after else { return "previous_session" }
    let pid = running.processIdentifier
    guard app.signed(pid) else { return "unverified_app" }
    guard AXIsProcessTrusted() else { return "access_unavailable" }
    let process = AXUIElementCreateApplication(pid)
    AXUIElementSetMessagingTimeout(process,1)
    guard let win = window(process), let view = chat(win,app), let initial = view.input else { return "no_composer" }
    guard !view.review else { return "review_pending" }
    guard !app.primaryBot || view.selected else { return "wrong_chat" }
    guard hasValue(initial,"",app) else { return "occupied" }
    let initialControls = controls(initial,app)
    guard initialControls.safe,initialControls.buttons.isEmpty else { return "busy" }
    if request.check { return "ready" }
    guard let message = request.message(),
          var parts = URLComponents(string: app.link) else { return "invalid" }
    parts.queryItems = [URLQueryItem(name: app.primaryBot ? "text" : "q", value: message)]
    guard let url = parts.url, !running.isTerminated, hasValue(initial,"",app) else { return "occupied" }
    let options = NSWorkspace.OpenConfiguration()
    options.activates = true
    options.createsNewApplicationInstance = false
    var opened: Bool?
    NSWorkspace.shared.open([url], withApplicationAt: location, configuration: options) { instance, error in
        opened = (error == nil && instance?.processIdentifier == pid)
    }
    let deadline = ProcessInfo.processInfo.systemUptime + 18
    while opened == nil && ProcessInfo.processInfo.systemUptime < deadline {
        RunLoop.current.run(until: Date().addingTimeInterval(0.08))
    }
    guard opened == true else { return "open_failed" }
    // A web composer can expose a Send button during initial layout, before
    // its event handlers are ready. Let the app settle before both checks.
    RunLoop.current.run(until: Date().addingTimeInterval(1.2))
    while ProcessInfo.processInfo.systemUptime < deadline {
        if let (input,button) = inspect(app,process,pid,message) {
            RunLoop.current.run(until: Date().addingTimeInterval(0.45))
            guard let (sameInput,sameButton) = inspect(app,process,pid,message),
                  CFEqual(input,sameInput), CFEqual(button,sameButton),
                  !running.isTerminated, app.signed(pid),
                  NSWorkspace.shared.frontmostApplication?.processIdentifier == pid,
                  hasSendLabel(button), isTrue(input,"AXFocused"), hasValue(input,message,app),
                  ProcessInfo.processInfo.systemUptime < deadline else { return "changed" }
            // The only UI action. Never press again, even on timeout or interruption.
            let sent = AXUIElementPerformAction(button,kAXPressAction as CFString)
            guard sent == .success else { return "uncertain" }
            // AX success alone says nothing about the app consuming the input.
            // Even a cleared field is not a receipt. Only the owner's claim is.
            let checkUntil = ProcessInfo.processInfo.systemUptime + 5
            while ProcessInfo.processInfo.systemUptime < checkUntil {
                RunLoop.current.run(until: Date().addingTimeInterval(0.25))
                guard !running.isTerminated, let active = window(process),
                      CFEqual(active,win) else { return "uncertain" }
                if hasValue(input,"",app) { return "composer_cleared" }
                guard hasValue(input,message,app) else { return "uncertain" }
            }
            return "uncertain"
        }
        RunLoop.current.run(until: Date().addingTimeInterval(0.17))
    }
    return "not_matched"
}

do {
    let data = FileHandle.standardInput.readDataToEndOfFile()
    if data.count > 400 { print("invalid") }
    else { print(deliver(try JSONDecoder().decode(Request.self,from:data))) }
} catch {
    print("invalid")
}
