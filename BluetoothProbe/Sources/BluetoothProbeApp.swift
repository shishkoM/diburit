import SwiftUI
import IOBluetooth
import AppKit

@main
struct BluetoothProbeApp: App {
    @StateObject private var probe = BluetoothProbe()

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environmentObject(probe)
                .frame(minWidth: 720, minHeight: 620)
        }
        .windowStyle(.titleBar)
    }
}

struct BluetoothItem: Identifiable {
    let device: IOBluetoothDevice
    var id: String { device.addressString ?? UUID().uuidString }
    var name: String { device.name ?? "התקן ללא שם" }
    var address: String { device.addressString ?? "לא ידוע" }
}

@MainActor
final class BluetoothProbe: NSObject, ObservableObject, IOBluetoothHandsFreeDeviceDelegate {
    @Published var devices: [BluetoothItem] = []
    @Published var selectedID: String?
    @Published var logText = ""
    @Published var hfpConnected = false
    @Published var scoConnected = false
    @Published var busy = false

    private var handsFree: IOBluetoothHandsFreeDevice?
    private var selectedDevice: IOBluetoothDevice?
    private var hfpTimeoutWorkItem: DispatchWorkItem?

    var selectedItem: BluetoothItem? {
        devices.first { $0.id == selectedID }
    }

    override init() {
        super.init()
        logText = ""
        append("Diburit Bluetooth Probe הופעל.")
        append("גרסת macOS: \(ProcessInfo.processInfo.operatingSystemVersionString)")
        append("ארכיטקטורה: \(Self.architecture)")
        refreshDevices()
    }

    static var architecture: String {
        #if arch(arm64)
        return "Apple Silicon (arm64)"
        #elseif arch(x86_64)
        return "Intel (x86_64)"
        #else
        return "לא מזוהה"
        #endif
    }

    func append(_ message: String) {
        let formatter = DateFormatter()
        formatter.dateFormat = "HH:mm:ss"
        logText += "[\(formatter.string(from: Date()))] \(message)\n"
    }

    func refreshDevices() {
        let paired = (IOBluetoothDevice.pairedDevices() as? [IOBluetoothDevice]) ?? []
        devices = paired.map { BluetoothItem(device: $0) }.sorted {
            $0.name.localizedCaseInsensitiveCompare($1.name) == .orderedAscending
        }
        append("נמצאו \(devices.count) התקני Bluetooth מצומדים.")
        for item in devices {
            append("התקן: \(item.name) | \(item.address) | מחובר: \(item.device.isConnected())")
        }
        if selectedID == nil { selectedID = devices.first?.id }
    }

    func connectHFP() {
        guard let item = selectedItem else {
            append("שגיאה: יש לבחור התקן.")
            return
        }
        selectedDevice = item.device
        append("יוצר מנהל HFP עבור \(item.name) (\(item.address)).")
        guard let manager = IOBluetoothHandsFreeDevice(device: item.device, delegate: self) else {
            append("שגיאה: לא ניתן ליצור אובייקט IOBluetoothHandsFreeDevice.")
            return
        }
        handsFree = manager
        busy = true
        hfpTimeoutWorkItem?.cancel()
        let timeout = DispatchWorkItem { [weak self] in
            guard let self, self.busy, !self.hfpConnected else { return }
            self.busy = false
            self.append("TIMEOUT: לא התקבל אירוע התחברות HFP בתוך 20 שניות. ייתכן שההתקן לא מגיב, ששירות HFP אינו זמין, או שאירועי delegate אינם מגיעים. אפשר לנסות שוב לאחר ניתוק/צימוד מחדש.")
        }
        hfpTimeoutWorkItem = timeout
        DispatchQueue.main.asyncAfter(deadline: .now() + 20, execute: timeout)
        manager.connect()
        append("נשלחה בקשת התחברות לשירות HFP. יופעל Timeout אוטומטי לאחר 20 שניות אם לא תתקבל תשובה.")
    }

    func connectSCO() {
        guard let handsFree else {
            append("שגיאה: יש להתחבר תחילה לשירות HFP.")
            return
        }
        guard handsFree.isConnected else {
            append("שגיאה: חיבור HFP עדיין אינו פעיל.")
            return
        }
        append("מבקש פתיחת חיבור שמע SCO.")
        handsFree.connectSCO()
    }

    func transferAudioToComputer() {
        guard let handsFree, handsFree.isConnected else {
            append("שגיאה: אין חיבור HFP פעיל.")
            return
        }
        append("מבקש להעביר את שמע השיחה למחשב באמצעות transferAudioToComputer().")
        handsFree.transferAudioToComputer()
    }

    func disconnect() {
        guard let handsFree else { return }
        append("מבקש ניתוק HFP ו-SCO.")
        handsFree.disconnect()
        hfpConnected = false
        scoConnected = false
    }

    func copyLog() {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(logText, forType: .string)
        append("יומן האבחון הועתק ללוח.")
    }

    // MARK: IOBluetoothHandsFreeDelegate

    nonisolated func handsFree(_ device: IOBluetoothHandsFree!, connected: NSNumber!) {
        Task { @MainActor in
            self.hfpTimeoutWorkItem?.cancel()
            self.busy = false
            self.hfpConnected = connected?.boolValue ?? true
            self.append("אירוע HFP connected: \(connected?.stringValue ?? "true").")
            if self.hfpConnected {
                self.append("חיבור שירות HFP/SLC פעיל.")
            }
        }
    }

    nonisolated func handsFree(_ device: IOBluetoothHandsFree!, disconnected: NSNumber!) {
        Task { @MainActor in
            self.hfpTimeoutWorkItem?.cancel()
            self.hfpConnected = false
            self.scoConnected = false
            self.busy = false
            self.append("אירוע HFP disconnected: \(disconnected?.stringValue ?? "true").")
        }
    }

    nonisolated func handsFree(_ device: IOBluetoothHandsFree!, scoConnectionOpened: NSNumber!) {
        Task { @MainActor in
            self.scoConnected = true
            self.append("אירוע SCO נפתח: \(scoConnectionOpened?.stringValue ?? "true").")
        }
    }

    nonisolated func handsFree(_ device: IOBluetoothHandsFree!, scoConnectionClosed: NSNumber!) {
        Task { @MainActor in
            self.scoConnected = false
            self.append("אירוע SCO נסגר: \(scoConnectionClosed?.stringValue ?? "true").")
        }
    }
}

struct ContentView: View {
    @EnvironmentObject private var probe: BluetoothProbe

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                VStack(alignment: .leading, spacing: 4) {
                    Text("Diburit Bluetooth Probe").font(.largeTitle.bold())
                    Text("כלי אבחון Bluetooth HFP / SCO למחשבי Mac").foregroundStyle(.secondary)
                }
                Spacer()
                Image(systemName: "antenna.radiowaves.left.and.right")
                    .font(.system(size: 42))
                    .foregroundStyle(.blue)
            }

            GroupBox("פרטי המחשב") {
                HStack {
                    Label(ProcessInfo.processInfo.operatingSystemVersionString, systemImage: "desktopcomputer")
                    Spacer()
                    Text(BluetoothProbe.architecture).foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }

            GroupBox("התקני Bluetooth מצומדים") {
                HStack {
                    Picker("התקן", selection: $probe.selectedID) {
                        Text("בחר התקן").tag(String?.none)
                        ForEach(probe.devices) { item in
                            Text("\(item.name) — \(item.address)").tag(Optional(item.id))
                        }
                    }
                    .labelsHidden()
                    .frame(maxWidth: .infinity)
                    Button("רענן התקנים", systemImage: "arrow.clockwise") { probe.refreshDevices() }
                }
                if let item = probe.selectedItem {
                    Text("מצב Bluetooth: \(item.device.isConnected() ? "מחובר" : "לא מחובר")")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }

            GroupBox("בדיקת HFP ושמע") {
                VStack(alignment: .leading, spacing: 10) {
                    HStack {
                        status("שירות HFP", active: probe.hfpConnected)
                        Spacer()
                        status("ערוץ SCO", active: probe.scoConnected)
                    }
                    HStack {
                        Button("התחבר לשירות HFP") { probe.connectHFP() }
                            .disabled(probe.selectedItem == nil || probe.busy)
                        Button("בדוק חיבור שמע SCO") { probe.connectSCO() }
                            .disabled(!probe.hfpConnected)
                        Button("העבר שמע למחשב") { probe.transferAudioToComputer() }
                            .disabled(!probe.hfpConnected)
                    }
                    HStack {
                        Button("נתק") { probe.disconnect() }
                            .disabled(!probe.hfpConnected)
                        Spacer()
                        if probe.busy { ProgressView().controlSize(.small) }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }

            GroupBox("יומן אבחון") {
                VStack(alignment: .trailing, spacing: 8) {
                    ScrollView {
                        Text(probe.logText.isEmpty ? "יומן האבחון יופיע כאן." : probe.logText)
                            .font(.system(.caption, design: .monospaced))
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(8)
                    }
                    .frame(minHeight: 190)
                    HStack {
                        Button("העתק יומן") { probe.copyLog() }
                        Spacer()
                        Text("היומן נשמר בחלון בלבד עד לסגירת האפליקציה.")
                            .font(.caption2).foregroundStyle(.secondary)
                    }
                }
            }
            Text("הכלי אינו מחייג, עונה או מנתק שיחות. בדיקת SCO וניתוב השמע תלויות בתמיכת הטלפון ובגרסת macOS.")
                .font(.caption).foregroundStyle(.secondary)
        }
        .padding(20)
        .environment(\.layoutDirection, .rightToLeft)
    }

    private func status(_ title: String, active: Bool) -> some View {
        Label(title + (active ? " — פעיל" : " — לא פעיל"),
              systemImage: active ? "checkmark.circle.fill" : "circle")
            .foregroundStyle(active ? .green : .secondary)
    }
}
