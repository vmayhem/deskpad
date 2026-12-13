// DeskPad: iPhone side.
// Replace the whole contents of DeskPadApp.swift in a new Xcode "iOS App" (SwiftUI) project
// with this file, and delete ContentView.swift. Everything lives here.
// Needs Info key: "Privacy - Bluetooth Always Usage Description".

import SwiftUI
import CoreBluetooth
import UIKit
import Combine

// MARK: - Bluetooth IDs (must match deskpad_ble.py)

let serviceUUID = CBUUID(string: "6E1A0001-7B5C-4C1E-9D2A-1F3B5D7C9A01")
let commandUUID = CBUUID(string: "6E1A0002-7B5C-4C1E-9D2A-1F3B5D7C9A01") // iPhone -> Mac (notify)
let inboxUUID   = CBUUID(string: "6E1A0003-7B5C-4C1E-9D2A-1F3B5D7C9A01") // Mac -> iPhone (write)

// MARK: - Messages from the Mac

struct PadButton: Codable, Identifiable, Hashable {
    let id: String
    let label: String
    let emoji: String
    let group: String
}

struct MacStatus: Codable {
    var battery: Int?
    var charging: Bool?
    var cpu: Int?
    var mic_on: Bool?
    var volume: Int?
    var muted: Bool?
    var front_app: String?
    var host: String?
}

struct Envelope: Codable {
    let type: String
    let buttons: [PadButton]?
    let status: MacStatus?
}

// MARK: - Bluetooth peripheral

@MainActor
final class PadLink: NSObject, ObservableObject {
    @Published var bluetoothReady = false
    @Published var connected = false
    @Published var buttons: [PadButton] = []
    @Published var status = MacStatus()
    @Published var lastStatusAt: Date?

    private var manager: CBPeripheralManager!
    private var commandChar: CBMutableCharacteristic?
    private var subscribers: [UUID] = []
    private var buffer = Data()
    private var pending: [Data] = []

    override init() {
        super.init()
        manager = CBPeripheralManager(delegate: self, queue: nil)
    }

    func peripheralManagerDidUpdateState(_ p: CBPeripheralManager) {
        bluetoothReady = (p.state == .poweredOn)
        guard p.state == .poweredOn else { connected = false; return }

        let command = CBMutableCharacteristic(type: commandUUID,
                                              properties: [.notify],
                                              value: nil,
                                              permissions: [.readable])
        let inbox = CBMutableCharacteristic(type: inboxUUID,
                                            properties: [.write],
                                            value: nil,
                                            permissions: [.writeable])
        let service = CBMutableService(type: serviceUUID, primary: true)
        service.characteristics = [command, inbox]
        commandChar = command

        p.removeAllServices()
        p.add(service)
    }

    func peripheralManager(_ p: CBPeripheralManager, didAdd service: CBService, error: Error?) {
        if p.isAdvertising { p.stopAdvertising() }
        p.startAdvertising([
            CBAdvertisementDataServiceUUIDsKey: [serviceUUID],
            CBAdvertisementDataLocalNameKey: "DeskPad"
        ])
    }

    func peripheralManager(_ p: CBPeripheralManager, central: CBCentral,
                           didSubscribeTo characteristic: CBCharacteristic) {
        if !subscribers.contains(central.identifier) { subscribers.append(central.identifier) }
        connected = true
    }

    func peripheralManager(_ p: CBPeripheralManager, central: CBCentral,
                           didUnsubscribeFrom characteristic: CBCharacteristic) {
        subscribers.removeAll { $0 == central.identifier }
        connected = !subscribers.isEmpty
    }

    func peripheralManager(_ p: CBPeripheralManager, didReceiveWrite requests: [CBATTRequest]) {
        for r in requests where r.characteristic.uuid == inboxUUID {
            if let v = r.value { buffer.append(v) }
        }
        if let first = requests.first { p.respond(to: first, withResult: .success) }
        drainBuffer()
    }

    private func drainBuffer() {
        while let nl = buffer.firstIndex(of: 0x0A) {
            let line = Data(buffer[buffer.startIndex..<nl])
            buffer.removeSubrange(buffer.startIndex...nl)
            guard let env = try? JSONDecoder().decode(Envelope.self, from: line) else { continue }
            if let b = env.buttons { buttons = b }
            if let s = env.status { status = s; lastStatusAt = Date() }
            connected = true
        }
        if buffer.count > 64_000 { buffer.removeAll() } // safety
    }

    func press(_ id: String) {
        guard let char = commandChar, let data = id.data(using: .utf8) else { return }
        if !manager.updateValue(data, for: char, onSubscribedCentrals: nil) {
            pending.append(data)
        }
    }

    func peripheralManagerIsReady(toUpdateSubscribers p: CBPeripheralManager) {
        guard let char = commandChar else { return }
        while let next = pending.first {
            if p.updateValue(next, for: char, onSubscribedCentrals: nil) {
                pending.removeFirst()
            } else { break }
        }
    }
}

// Callbacks arrive on the main queue (queue: nil), so main-actor conformance is safe.
extension PadLink: @preconcurrency CBPeripheralManagerDelegate {}

// MARK: - UI

struct ContentView: View {
    @EnvironmentObject var link: PadLink
    @State private var flashed: String?

    private let columns = Array(repeating: GridItem(.flexible(), spacing: 10), count: 3)

    private var groups: [(String, [PadButton])] {
        var order: [String] = []
        var byGroup: [String: [PadButton]] = [:]
        for b in link.buttons {
            if byGroup[b.group] == nil { order.append(b.group) }
            byGroup[b.group, default: []].append(b)
        }
        return order.map { ($0, byGroup[$0] ?? []) }
    }

    private var macOnline: Bool {
        guard let t = link.lastStatusAt else { return false }
        return link.connected && Date().timeIntervalSince(t) < 10
    }

    var body: some View {
        ZStack {
            Color(red: 0.04, green: 0.05, blue: 0.06).ignoresSafeArea()
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    header
                    if link.buttons.isEmpty {
                        waiting
                    } else {
                        ForEach(groups, id: \.0) { name, items in
                            Text(name.uppercased())
                                .font(.system(size: 11, weight: .semibold))
                                .tracking(1.4)
                                .foregroundColor(.gray)
                                .padding(.top, 18).padding(.bottom, 8).padding(.leading, 4)
                            LazyVGrid(columns: columns, spacing: 10) {
                                ForEach(items) { b in tile(b) }
                            }
                        }
                    }
                    if let app = link.status.front_app, !app.isEmpty, macOnline {
                        Text("Front app: \(app)")
                            .font(.system(size: 11)).foregroundColor(.gray)
                            .frame(maxWidth: .infinity).padding(.top, 18)
                    }
                }
                .padding(.horizontal, 12).padding(.bottom, 20)
            }
        }
        .preferredColorScheme(.dark)
    }

    private var header: some View {
        HStack(alignment: .bottom) {
            TimelineView(.periodic(from: .now, by: 1)) { ctx in
                VStack(alignment: .leading, spacing: 4) {
                    Text(ctx.date, format: .dateTime.hour(.twoDigits(amPM: .omitted)).minute())
                        .font(.system(size: 52, weight: .thin))
                        .monospacedDigit()
                    Text(ctx.date, format: .dateTime.weekday(.wide).day().month(.wide))
                        .font(.system(size: 13)).foregroundColor(.gray)
                }
            }
            Spacer()
            VStack(alignment: .trailing, spacing: 4) {
                if !link.bluetoothReady {
                    Text("Bluetooth off").foregroundColor(.red)
                } else if !macOnline {
                    Text("Waiting for Mac…").foregroundColor(.gray)
                } else {
                    Text(link.status.host ?? "Mac").fontWeight(.semibold)
                    HStack(spacing: 8) {
                        Text("🔋 \(link.status.battery.map { "\($0)%" } ?? "–")\(link.status.charging == true ? " ⚡" : "")")
                        Text("CPU \(link.status.cpu.map { "\($0)%" } ?? "–")")
                    }
                    HStack(spacing: 6) {
                        Text(link.status.muted == true ? "🔊 muted" : "🔊 \(link.status.volume.map { "\($0)%" } ?? "–")")
                        let micOn = link.status.mic_on == true
                        Text(micOn ? "mic on" : "mic off")
                            .padding(.horizontal, 8).padding(.vertical, 2)
                            .background(micOn ? Color.green.opacity(0.2) : Color.red.opacity(0.25))
                            .foregroundColor(micOn ? .green : .red)
                            .clipShape(Capsule())
                    }
                }
            }
            .font(.system(size: 13))
        }
        .padding(.top, 8).padding(.horizontal, 4).padding(.bottom, 6)
    }

    private var waiting: some View {
        VStack(spacing: 10) {
            Image(systemName: "dot.radiowaves.left.and.right").font(.system(size: 40))
            Text("Run deskpad_ble.py on the Mac").font(.headline)
            Text("The buttons appear once it connects.").font(.subheadline).foregroundColor(.gray)
        }
        .frame(maxWidth: .infinity).padding(.top, 80)
    }

    private func tile(_ b: PadButton) -> some View {
        let isMic = b.id == "mic"
        let micOn = link.status.mic_on == true
        return Button {
            UIImpactFeedbackGenerator(style: .medium).impactOccurred()
            link.press(b.id)
            flashed = b.id
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.3) {
                if flashed == b.id { flashed = nil }
            }
        } label: {
            VStack(spacing: 6) {
                Text(b.emoji).font(.system(size: 30))
                Text(b.label).font(.system(size: 13, weight: .medium)).lineLimit(1).minimumScaleFactor(0.7)
            }
            .foregroundColor(.white)
            .frame(maxWidth: .infinity)
            .aspectRatio(1.15, contentMode: .fit)
            .background(flashed == b.id ? Color.green.opacity(0.3) : Color(white: 0.11))
            .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 18, style: .continuous)
                    .stroke(isMic && macOnline ? (micOn ? Color.green : Color.red) : Color.clear, lineWidth: 2)
            )
        }
        .buttonStyle(.plain)
        .disabled(!link.connected)
        .opacity(link.connected ? 1 : 0.4)
    }
}

// MARK: - App

@main
struct DeskPadApp: App {
    @StateObject private var link = PadLink()

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environmentObject(link)
                .statusBarHidden(true)
                .persistentSystemOverlays(.hidden)
                .onAppear { UIApplication.shared.isIdleTimerDisabled = true }
        }
    }
}
