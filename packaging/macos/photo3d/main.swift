// quotemem-photo3d: a 3D model of a place from the user's own photos and videos, on this Mac.
//
// RealityKit's PhotogrammetrySession (Object Capture) reconstructs a textured mesh from a
// folder of photos as a USDZ file; this program converts that file to one self-contained
// glTF 2.0 binary (GLB) with ModelIO and ImageIO, all system frameworks. Videos in the folder
// are first cut into sharp, distinct frames with AVFoundation.
//
//   quotemem-photo3d --check
//   quotemem-photo3d --probe FILE
//   quotemem-photo3d --strip IN OUT        (a photo or video without its location)
//   quotemem-photo3d --input DIR --output OUT.glb [--detail preview|reduced|medium|full]
//                    [--work DIR] [--no-object-masking]
//   quotemem-photo3d --from-usdz MODEL.usdz --output OUT.glb [--detail ...]   (convert only)
//
// Standard output carries JSON lines only, one event per line (see README.txt). No line, and
// no line of standard error, ever names a photo, a video or a path; nothing read from a file's
// metadata is printed except by --probe (size, depth, gravity and the GPS position, which the
// caller asks for to propose where the model stands). Exit codes: 0 done, 2 failed,
// 3 unsupported, 130 cancelled (SIGTERM or SIGINT).

import AVFoundation
import CoreGraphics
import Darwin
import Dispatch
import Foundation
import ImageIO
import ModelIO
import RealityKit
import UniformTypeIdentifiers
import simd

// MARK: - Limits

/// Fewer photos (and kept video frames) than this cannot make a model worth keeping.
let minimumPhotos = 10
/// The largest GLB the program writes.
let maximumGLBBytes = 40 * 1024 * 1024
/// The longest side of an embedded texture, and for the two lowest details.
let maximumTextureSide = 4096
let lowDetailTextureSide = 2048
/// Progress lines are at least this far apart (seconds).
let progressInterval = 0.5
let photoExtensions: Set<String> = ["jpg", "jpeg", "png", "heic", "heif"]
let videoExtensions: Set<String> = ["mov", "mp4", "m4v"]
/// Video frames: at most this many per second, and at most this many over all videos.
let frameRate = 2.5
let maximumFrames = 120
/// A frame's longest side, and its JPEG quality.
let frameSide = 2048
let frameQuality = 0.9
/// A frame whose sharpness (variance of the Laplacian) is below this share of the median is
/// blurred; one whose 32x32 grey thumbnail differs from the last kept frame's by less than this
/// mean share of full scale repeats it.
let blurShareOfMedian = 0.35
let duplicateDifference = 0.02

// MARK: - Output

/// A JSON value of an event line.
indirect enum JSONValue {
    case string(String)
    case int(Int)
    case number(Double, decimals: Int)
    case bool(Bool)
    case object([(String, JSONValue)])
    case array([JSONValue])
    case null

    var text: String {
        switch self {
        case .string(let value): return quoted(value)
        case .int(let value): return String(value)
        case .number(let value, let decimals):
            return value.isFinite ? String(format: "%.\(decimals)f", value) : "null"
        case .bool(let value): return value ? "true" : "false"
        case .array(let items):
            return "[" + items.map(\.text).joined(separator: ",") + "]"
        case .object(let pairs):
            return "{" + pairs.map { "\(quoted($0.0)):\($0.1.text)" }.joined(separator: ",") + "}"
        case .null: return "null"
        }
    }
}

func quoted(_ text: String) -> String {
    var out = "\""
    for scalar in text.unicodeScalars {
        switch scalar {
        case "\"": out += "\\\""
        case "\\": out += "\\\\"
        case "\n": out += "\\n"
        case "\r": out += "\\r"
        case "\t": out += "\\t"
        default:
            if scalar.value < 0x20 {
                out += String(format: "\\u%04x", scalar.value)
            } else {
                out.unicodeScalars.append(scalar)
            }
        }
    }
    return out + "\""
}

/// Process-wide state: the event writer, the running session and the files to remove on exit.
/// The signal handler runs on its own queue, so every member is behind one lock.
final class Run: @unchecked Sendable {
    static let shared = Run()

    private let lock = NSLock()
    private var session: AnyObject?
    private var cleanup: [URL] = []
    private var finished = false
    private var events = STDOUT_FILENO
    private var diagnostics = STDERR_FILENO

    /// One event, written with a single write(2) so lines never interleave.
    func emit(_ event: String, _ fields: [(String, JSONValue)] = []) {
        let line = JSONValue.object([("event", .string(event))] + fields).text + "\n"
        lock.lock()
        defer { lock.unlock() }
        if !finished { writeAll(events, line) }
    }

    func diagnose(_ text: String) {
        lock.lock()
        let fd = diagnostics
        lock.unlock()
        writeAll(fd, "quotemem-photo3d: \(text)\n")
    }

    /// The frameworks print to standard output and standard error (temporary paths, Neural
    /// Engine compiler messages); from now on only this program's own events reach standard
    /// output and only its own diagnostics standard error.
    func silenceFrameworkLogs() {
        let savedOut = dup(STDOUT_FILENO)
        let savedErr = dup(STDERR_FILENO)
        let null = open("/dev/null", O_WRONLY)
        guard savedOut >= 0, savedErr >= 0, null >= 0 else { return }
        lock.lock()
        defer { lock.unlock() }
        if dup2(null, STDOUT_FILENO) >= 0 { events = savedOut }
        if dup2(null, STDERR_FILENO) >= 0 { diagnostics = savedErr }
        close(null)
    }

    func setSession(_ value: AnyObject?) {
        lock.lock()
        session = value
        lock.unlock()
    }

    func removeOnExit(_ url: URL) {
        lock.lock()
        cleanup.append(url)
        lock.unlock()
    }

    func keep(_ url: URL) {
        lock.lock()
        cleanup.removeAll { $0 == url }
        lock.unlock()
    }

    /// The last line, then the exit; any later event (from another queue) is dropped.
    func finish(_ event: String, _ fields: [(String, JSONValue)], code: Int32) -> Never {
        emit(event, fields)
        lock.lock()
        finished = true
        let doomed = cleanup
        let running = session
        lock.unlock()
        if code == 130, let running = running as? PhotogrammetrySession {
            running.cancel()
        }
        for url in doomed {
            try? FileManager.default.removeItem(at: url)
        }
        exit(code)
    }

    private func writeAll(_ fd: Int32, _ text: String) {
        let bytes = Array(text.utf8)
        var at = 0
        while at < bytes.count {
            let wrote = bytes.withUnsafeBytes { raw in
                Darwin.write(fd, raw.baseAddress! + at, raw.count - at)
            }
            if wrote < 0 {
                if errno == EINTR { continue }
                return
            }
            at += wrote
        }
    }
}

enum FailCode: String {
    case invalidInput = "invalid_input"
    case tooFewPhotos = "too_few_photos"
    case reconstructionFailed = "reconstruction_failed"
    case insufficientMemory = "insufficient_memory"
    case conversionFailed = "conversion_failed"
    case modelTooLarge = "model_too_large"
    case unsupported = "unsupported"
    case cancelled = "cancelled"

    var exitCode: Int32 {
        switch self {
        case .unsupported: return 3
        case .cancelled: return 130
        default: return 2
        }
    }
}

func fail(_ code: FailCode, _ message: String) -> Never {
    Run.shared.finish("failed", [("code", .string(code.rawValue)), ("message", .string(message))],
                      code: code.exitCode)
}

func warn(_ code: String) {
    Run.shared.emit("warning", [("code", .string(code))])
}

// MARK: - Signals

/// SIGTERM and SIGINT cancel the session and exit 130 at once.
final class Signals: @unchecked Sendable {
    static let shared = Signals()
    private let queue = DispatchQueue(label: "quotemem-photo3d.signals")
    private var sources: [DispatchSourceSignal] = []

    func install() {
        for number in [SIGTERM, SIGINT] {
            signal(number, SIG_IGN)
            let source = DispatchSource.makeSignalSource(signal: number, queue: queue)
            source.setEventHandler {
                fail(.cancelled, "The reconstruction was cancelled.")
            }
            source.resume()
            sources.append(source)
        }
    }
}

// MARK: - Arguments

struct Options {
    var check = false
    var probe: URL?
    var strip: (URL, URL)?
    var input: URL?
    var fromUSDZ: URL?
    var output: URL?
    var work: URL?
    var detail = "reduced"
    var objectMasking = true
}

func parseOptions(_ arguments: [String]) -> Options {
    var options = Options()
    var rest = arguments[...]
    func value(_ flag: String) -> String {
        guard let next = rest.popFirst(), !next.hasPrefix("--") else {
            fail(.invalidInput, "The option \(flag) needs a value.")
        }
        return next
    }
    while let flag = rest.popFirst() {
        switch flag {
        case "--check": options.check = true
        case "--probe": options.probe = URL(fileURLWithPath: value(flag))
        case "--strip":
            let from = URL(fileURLWithPath: value(flag))
            options.strip = (from, URL(fileURLWithPath: value(flag)))
        case "--input": options.input = URL(fileURLWithPath: value(flag), isDirectory: true)
        case "--from-usdz": options.fromUSDZ = URL(fileURLWithPath: value(flag))
        case "--output": options.output = URL(fileURLWithPath: value(flag))
        case "--work": options.work = URL(fileURLWithPath: value(flag), isDirectory: true)
        case "--detail": options.detail = value(flag)
        case "--no-object-masking": options.objectMasking = false
        default: fail(.invalidInput, "An option was not recognised.")
        }
    }
    return options
}

func osVersionText() -> String {
    let version = ProcessInfo.processInfo.operatingSystemVersion
    var text = "\(version.majorVersion).\(version.minorVersion)"
    if version.patchVersion != 0 { text += ".\(version.patchVersion)" }
    return text
}

/// nil when supported; otherwise why not.
func unsupportedReason() -> String? {
    if !ProcessInfo.processInfo.isOperatingSystemAtLeast(
        OperatingSystemVersion(majorVersion: 13, minorVersion: 0, patchVersion: 0)) {
        return "macos_too_old"
    }
    return PhotogrammetrySession.isSupported ? nil : "unsupported_hardware"
}

func detailOf(_ name: String) -> PhotogrammetrySession.Request.Detail? {
    switch name {
    case "preview": return .preview
    case "reduced": return .reduced
    case "medium": return .medium
    case "full": return .full
    default: return nil
    }
}

func extensionOf(_ url: URL) -> String { url.pathExtension.lowercased() }

// MARK: - Probe

/// The size of a video track as shown, after its preferred transform.
func shownSize(_ track: AVAssetTrack) async throws -> CGSize {
    let (natural, transform) = try await track.load(.naturalSize, .preferredTransform)
    let shown = CGRect(origin: .zero, size: natural).applying(transform)
    return CGSize(width: abs(shown.width), height: abs(shown.height))
}

func probeVideo(_ url: URL) async -> [(String, JSONValue)]? {
    let asset = AVURLAsset(url: url)
    guard let duration = try? await asset.load(.duration),
          let track = try? await asset.loadTracks(withMediaType: .video).first,
          let size = try? await shownSize(track),
          duration.seconds.isFinite, duration.seconds > 0
    else { return nil }
    return [("kind", .string("video")), ("duration_s", .number(duration.seconds, decimals: 2)),
            ("width", .int(Int(size.width.rounded()))), ("height", .int(Int(size.height.rounded())))]
}

/// A signed coordinate from an EXIF GPS value and its N/S or E/W reference.
func signedCoordinate(_ value: Any?, _ reference: Any?, negative: String) -> Double? {
    guard let number = (value as? NSNumber)?.doubleValue, number.isFinite else { return nil }
    return (reference as? String)?.uppercased() == negative ? -number : number
}

func probeImage(_ url: URL) -> [(String, JSONValue)]? {
    guard let source = CGImageSourceCreateWithURL(url as CFURL, nil),
          CGImageSourceGetCount(source) > 0,
          let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
          let width = (properties[kCGImagePropertyPixelWidth] as? NSNumber)?.intValue,
          let height = (properties[kCGImagePropertyPixelHeight] as? NSNumber)?.intValue
    else { return nil }
    let orientation = (properties[kCGImagePropertyOrientation] as? NSNumber)?.intValue ?? 1
    let turned = (5...8).contains(orientation)
    let depth = [kCGImageAuxiliaryDataTypeDepth, kCGImageAuxiliaryDataTypeDisparity].contains {
        CGImageSourceCopyAuxiliaryDataInfoAtIndex(source, 0, $0) != nil
    }
    // Apple's maker note keeps the device's acceleration (gravity) vector as tag 8.
    let apple = properties[kCGImagePropertyMakerAppleDictionary] as? [String: Any]
    let gravity = apple?["8"] != nil
    var gps = JSONValue.null
    if let fields = properties[kCGImagePropertyGPSDictionary] as? [CFString: Any],
       let lat = signedCoordinate(fields[kCGImagePropertyGPSLatitude],
                                  fields[kCGImagePropertyGPSLatitudeRef], negative: "S"),
       let lon = signedCoordinate(fields[kCGImagePropertyGPSLongitude],
                                  fields[kCGImagePropertyGPSLongitudeRef], negative: "W"),
       abs(lat) <= 90, abs(lon) <= 180 {
        gps = .object([("lat", .number(lat, decimals: 7)), ("lon", .number(lon, decimals: 7))])
    }
    return [("kind", .string("image")), ("width", .int(turned ? height : width)),
            ("height", .int(turned ? width : height)), ("depth", .bool(depth)),
            ("gravity", .bool(gravity)), ("gps", gps)]
}

/// A USDZ file: a stored zip whose entries include a USD layer.
func isModel(_ url: URL) -> Bool {
    guard let data = try? Data(contentsOf: url, options: .mappedIfSafe) else { return false }
    return zipEntries(data).contains { ["usdc", "usda", "usd"].contains(($0.name as NSString).pathExtension.lowercased()) }
}

func probe(_ url: URL) async -> Never {
    var fields: [(String, JSONValue)]?
    let kind = extensionOf(url)
    if kind == "usdz" {
        if isModel(url) { fields = [("kind", .string("model"))] }
    } else if videoExtensions.contains(kind) {
        fields = await probeVideo(url)
    } else {
        fields = probeImage(url)
        if fields == nil { fields = await probeVideo(url) }
    }
    guard let fields else { fail(.invalidInput, "The file could not be read.") }
    Run.shared.finish("probe", fields, code: 0)
}

// MARK: - Strip: a photo or video without its location

/// Metadata paths cleared from a photo besides GPS: camera and lens identifiers, serial numbers
/// and capture times (ImageIO shows TIFF Software, DateTime and EXIF DateTimeOriginal as
/// xmp:CreatorTool, xmp:ModifyDate and photoshop:DateCreated). Orientation, focal length and the
/// depth image stay; the Apple maker note keeps only `keptMakerTags` (`pruneMakerNotes`).
let identifyingTags = [
    "tiff:Make", "tiff:Model", "tiff:Software", "tiff:HostComputer", "tiff:DateTime",
    "exif:DateTimeOriginal", "exif:DateTimeDigitized", "exif:SubsecTimeOriginal",
    "exif:SubsecTimeDigitized", "exif:OffsetTime", "exif:OffsetTimeOriginal",
    "exif:OffsetTimeDigitized", "exifEX:LensMake", "exifEX:LensModel", "exifEX:BodySerialNumber",
    "exifEX:LensSerialNumber", "exifEX:CameraOwnerName", "xmp:CreatorTool", "xmp:CreateDate",
    "xmp:ModifyDate", "photoshop:DateCreated",
]

/// The photo rewritten to ``temporary`` without re-encoding, its GPS and identifying tags gone.
/// nil: not readable as an image; otherwise the groups that were there and are removed, or an
/// error if the rewrite failed.
func stripImage(_ input: URL, to temporary: URL) -> Result<[String], ConversionError>? {
    guard let source = CGImageSourceCreateWithURL(input as CFURL, nil),
          let type = CGImageSourceGetType(source), CGImageSourceGetCount(source) > 0,
          let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any]
    else { return nil }
    let tiff = properties[kCGImagePropertyTIFFDictionary] as? [CFString: Any] ?? [:]
    let exif = properties[kCGImagePropertyExifDictionary] as? [CFString: Any] ?? [:]
    var removed: [String] = []
    if properties[kCGImagePropertyGPSDictionary] != nil { removed.append("gps") }
    if [kCGImagePropertyTIFFMake, kCGImagePropertyTIFFModel, kCGImagePropertyTIFFSoftware,
        kCGImagePropertyTIFFHostComputer].contains(where: { tiff[$0] != nil }) {
        removed.append("camera")
    }
    if [kCGImagePropertyExifLensMake, kCGImagePropertyExifLensModel,
        kCGImagePropertyExifBodySerialNumber, kCGImagePropertyExifLensSerialNumber,
        kCGImagePropertyExifCameraOwnerName].contains(where: { exif[$0] != nil }) {
        removed.append("lens_serial")
    }
    if tiff[kCGImagePropertyTIFFDateTime] != nil || exif[kCGImagePropertyExifDateTimeOriginal] != nil
        || exif[kCGImagePropertyExifDateTimeDigitized] != nil {
        removed.append("datetime")
    }
    // The photo's own metadata less the identifying tags replaces it (a merge with null values
    // leaves them in place). The maker note and the depth image are not part of it: the depth
    // image stays as it is, and the maker note is pruned in the written file afterwards.
    let kept = CGImageSourceCopyMetadataAtIndex(source, 0, nil)
        .flatMap { CGImageMetadataCreateMutableCopy($0) } ?? CGImageMetadataCreateMutable()
    for path in identifyingTags {
        _ = CGImageMetadataRemoveTagWithPath(kept, nil, path as CFString)
    }
    guard let destination = CGImageDestinationCreateWithURL(
        temporary as CFURL, type, CGImageSourceGetCount(source), nil)
    else { return .failure(ConversionError(what: "no destination")) }
    let options: [CFString: Any] = [
        kCGImageDestinationMetadata: kept,
        kCGImageDestinationMergeMetadata: false,
        kCGImageMetadataShouldExcludeGPS: true,
    ]
    var error: Unmanaged<CFError>?
    guard CGImageDestinationCopyImageSource(destination, source, options as CFDictionary, &error)
    else { return .failure(ConversionError(what: "copy failed")) }
    guard let pruned = pruneMakerNotes(at: temporary)
    else { return .failure(ConversionError(what: "maker note")) }
    if pruned > 0 { removed.append("maker_ids") }
    return .success(removed)
}

/// The Apple maker-note tags a stripped photo keeps. Object Capture's framework reads three:
/// 8 (the acceleration vector, its gravity), 74 (which camera took the photo, a small number)
/// and 3 (the run time, its timestamp). 3 goes: it is the phone's uptime, which links photos to
/// one phone, and only a session with sequential ordering needs it. Every other tag goes too,
/// among them per-photo identifiers (17 content id, 43 photo id) that could link the photo
/// back to the phone's library.
let keptMakerTags: Set<UInt16> = [8, 74]
let makerSignature: [UInt8] = Array("Apple iOS".utf8) + [0]

/// The byte size of one value of a TIFF field type; nil for a type a maker note never uses.
func fieldSize(_ type: UInt16) -> Int? {
    switch type {
    case 1, 2, 6, 7: return 1
    case 3, 8: return 2
    case 4, 9, 11, 13: return 4
    case 5, 10, 12, 16, 17, 18: return 8  // 16-18: the 8-byte integers iPhones also write
    default: return nil
    }
}

/// One maker-note directory entry: where it is, its tag, and the range of its value when the
/// value is stored outside the entry.
struct MakerEntry {
    let slot: Int
    let tag: UInt16
    let data: Range<Int>?
}

/// Read the directory of the Apple maker note that starts at ``start``; nil if it is not one
/// this program can rewrite safely.
func makerEntries(_ bytes: [UInt8], at start: Int) -> (count: Int, entries: [MakerEntry])? {
    let header = start + makerSignature.count + 2
    guard header + 4 <= bytes.count else { return nil }
    let big: Bool
    switch (bytes[header], bytes[header + 1]) {
    case (0x4D, 0x4D): big = true
    case (0x49, 0x49): big = false
    default: return nil
    }
    func u16(_ at: Int) -> UInt16 {
        big ? UInt16(bytes[at]) << 8 | UInt16(bytes[at + 1])
            : UInt16(bytes[at + 1]) << 8 | UInt16(bytes[at])
    }
    func u32(_ at: Int) -> Int {
        big ? Int(u16(at)) << 16 | Int(u16(at + 2)) : Int(u16(at + 2)) << 16 | Int(u16(at))
    }
    let count = Int(u16(header + 2))
    guard count > 0, count < 512, header + 4 + count * 12 + 4 <= bytes.count else { return nil }
    var entries: [MakerEntry] = []
    for index in 0..<count {
        let slot = header + 4 + index * 12
        guard let unit = fieldSize(u16(slot + 2)) else { return nil }
        let size = unit * u32(slot + 4)
        var data: Range<Int>? = nil
        if size > 4 {
            let begin = start + u32(slot + 8)
            guard begin >= header, begin + size <= bytes.count else { return nil }
            data = begin..<(begin + size)
        }
        entries.append(MakerEntry(slot: slot, tag: u16(slot), data: data))
    }
    return (count, entries)
}

/// Rewrite every Apple maker note in the file in place so that its directory lists only
/// `keptMakerTags`; every other entry and its value become zero bytes. Nothing moves, so the
/// image and its auxiliary images (the depth map) stay byte for byte. Returns how many tags were
/// removed; nil when a maker note cannot be read or the result does not check out.
func pruneMakerNotes(at url: URL) -> Int? {
    guard var bytes = try? [UInt8](Data(contentsOf: url)) else { return nil }
    var removed = 0
    var start = 0
    while let found = find(makerSignature, in: bytes, from: start) {
        guard let (count, entries) = makerEntries(bytes, at: found) else { return nil }
        let header = found + makerSignature.count + 2
        let kept = entries.filter { keptMakerTags.contains($0.tag) }
        let keptData = kept.compactMap(\.data)
        let gone = entries.filter { !keptMakerTags.contains($0.tag) }
        let keptSlots = kept.map { Array(bytes[$0.slot..<($0.slot + 12)]) }
        for entry in gone {
            if let data = entry.data, !keptData.contains(where: { $0.overlaps(data) }) {
                bytes.replaceSubrange(data, with: repeatElement(0, count: data.count))
            }
        }
        let table = (header + 4)..<(header + 4 + count * 12 + 4)
        bytes.replaceSubrange(table, with: repeatElement(0, count: table.count))
        for (index, slot) in keptSlots.enumerated() {
            let at = header + 4 + index * 12
            bytes.replaceSubrange(at..<(at + 12), with: slot)
        }
        let big = bytes[header] == 0x4D
        let newCount = UInt16(kept.count)
        bytes[header + 2] = big ? UInt8(newCount >> 8) : UInt8(newCount & 0xFF)
        bytes[header + 3] = big ? UInt8(newCount & 0xFF) : UInt8(newCount >> 8)
        removed += gone.count
        start = found + makerSignature.count
    }
    guard (try? Data(bytes).write(to: url)) != nil, makerTagsLeft(url).isSubset(of: keptMakerTags)
    else { return nil }
    return removed
}

/// The first index of ``needle`` in ``haystack`` at or after ``from``.
func find(_ needle: [UInt8], in haystack: [UInt8], from: Int) -> Int? {
    guard let first = needle.first, haystack.count >= needle.count else { return nil }
    var index = from
    while index <= haystack.count - needle.count {
        if haystack[index] == first, Array(haystack[index..<(index + needle.count)]) == needle {
            return index
        }
        index += 1
    }
    return nil
}

/// The maker-note tags ImageIO still reads from a written photo.
func makerTagsLeft(_ url: URL) -> Set<UInt16> {
    guard let source = CGImageSourceCreateWithURL(url as CFURL, nil),
          let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
          let maker = properties[kCGImagePropertyMakerAppleDictionary] as? [String: Any]
    else { return [] }
    return Set(maker.keys.compactMap { UInt16($0) })
}

func isLocation(_ item: AVMetadataItem) -> Bool {
    if item.commonKey == .commonKeyLocation { return true }
    let names = [item.identifier?.rawValue, item.key.map { "\($0)" }].compactMap { $0?.lowercased() }
    return names.contains { $0.contains("location") || $0.contains("iso6709") || $0.contains("xyz") }
}

func isDevice(_ item: AVMetadataItem) -> Bool {
    if let key = item.commonKey, [.commonKeyMake, .commonKeyModel, .commonKeySoftware].contains(key) {
        return true
    }
    let name = (item.identifier?.rawValue ?? "").lowercased()
    return ["make", "model", "software"].contains { name.hasSuffix($0) }
}

/// The movie header box (``moov``) of a QuickTime or MP4 file, found among the top-level boxes
/// without reading the media data.
func movieBox(_ url: URL) -> Data? {
    guard let file = try? FileHandle(forReadingFrom: url) else { return nil }
    defer { try? file.close() }
    var offset: UInt64 = 0
    while let head = try? file.read(upToCount: 16), head.count >= 8 {
        let bytes = [UInt8](head)
        var size = UInt64(bytes[0]) << 24 | UInt64(bytes[1]) << 16 | UInt64(bytes[2]) << 8 | UInt64(bytes[3])
        var header: UInt64 = 8
        if size == 1, bytes.count >= 16 {
            size = bytes[8..<16].reduce(0) { $0 << 8 | UInt64($1) }
            header = 16
        }
        let type = String(decoding: bytes[4..<8], as: UTF8.self)
        if type == "moov" {
            guard size > header, size < 512 * 1024 * 1024 else { return nil }
            try? file.seek(toOffset: offset + header)
            return try? file.read(upToCount: Int(size - header))
        }
        guard size >= header else { return nil }  // 0: the box runs to the end of the file
        offset += size
        guard (try? file.seek(toOffset: offset)) != nil else { return nil }
    }
    return nil
}

/// Whether the movie header holds a location: a QuickTime ISO 6709 or location key, a ``©xyz``
/// user-data atom or a 3GPP ``loci`` atom.
func hasLocationAtom(_ url: URL) -> Bool {
    guard let movie = movieBox(url) else { return false }
    let markers: [[UInt8]] = [Array("ISO6709".utf8), Array("quicktime.location".utf8),
                              [0xA9] + Array("xyz".utf8), Array("loci".utf8)]
    return markers.contains { movie.range(of: Data($0)) != nil }
}

func exportPassthrough(_ session: AVAssetExportSession, to url: URL, as type: AVFileType) async -> Bool {
    if #available(macOS 15.0, *) {
        do {
            try await session.export(to: url, as: type)
            return true
        } catch {
            Run.shared.diagnose("export: \((error as NSError).domain) \((error as NSError).code)")
            return false
        }
    }
    session.outputURL = url
    session.outputFileType = type
    await withCheckedContinuation { (done: CheckedContinuation<Void, Never>) in
        session.exportAsynchronously { done.resume() }
    }
    if session.status != .completed, let error = session.error {
        Run.shared.diagnose("export: \((error as NSError).domain) \((error as NSError).code)")
    }
    return session.status == .completed
}

/// The video copied to ``temporary`` without re-encoding, without its location and device
/// metadata. nil: not readable as a video.
func stripVideo(_ input: URL, to temporary: URL, as type: AVFileType) async
    -> Result<[String], ConversionError>? {
    let asset = AVURLAsset(url: input)
    guard let tracks = try? await asset.loadTracks(withMediaType: .video), !tracks.isEmpty,
          let metadata = try? await asset.load(.metadata)
    else { return nil }
    var removed: [String] = []
    if metadata.contains(where: isLocation) || hasLocationAtom(input) { removed.append("gps") }
    if metadata.contains(where: isDevice) { removed.append("device") }
    guard let session = AVAssetExportSession(asset: asset, presetName: AVAssetExportPresetPassthrough)
    else { return .failure(ConversionError(what: "no export session")) }
    // The export replaces the file's metadata with a non-empty list only (an empty one copies the
    // source's), so a file with nothing else left gets the program's own name as its software.
    var kept = metadata.filter { !isLocation($0) && !isDevice($0) }
    if kept.isEmpty {
        let software = AVMutableMetadataItem()
        software.identifier = .commonIdentifierSoftware
        software.value = "QuoteMem" as NSString
        kept = [software]
    }
    session.metadata = kept
    session.metadataItemFilter = .forSharing()
    guard await exportPassthrough(session, to: temporary, as: type) else {
        return .failure(ConversionError(what: "export failed"))
    }
    if hasLocationAtom(temporary) {
        return .failure(ConversionError(what: "a location is still there"))
    }
    return .success(removed)
}

/// --strip: ``input`` (a photo or a video) rewritten at ``output`` without its location.
func strip(_ input: URL, _ output: URL) async -> Never {
    guard FileManager.default.isReadableFile(atPath: input.path),
          FileManager.default.fileExists(atPath: output.deletingLastPathComponent().path)
    else { fail(.invalidInput, "The file could not be read.") }
    let kind = extensionOf(input)
    let videoTypes: [String: AVFileType] = ["mov": .mov, "mp4": .mp4, "m4v": .m4v]
    let suffix = videoTypes[kind] != nil ? ".\(kind)" : ""
    let temporary = output.deletingLastPathComponent()
        .appendingPathComponent(".\(output.lastPathComponent).tmp-\(getpid())\(suffix)")
    Run.shared.removeOnExit(temporary)
    let result: Result<[String], ConversionError>?
    if let type = videoTypes[kind] {
        result = await stripVideo(input, to: temporary, as: type)
    } else {
        result = stripImage(input, to: temporary)
    }
    guard let result else { fail(.invalidInput, "The file could not be read.") }
    guard case .success(let removed) = result,
          rename(temporary.path, output.path) == 0,
          let size = (try? FileManager.default.attributesOfItem(atPath: output.path))?[.size] as? NSNumber
    else { fail(.conversionFailed, "The file could not be rewritten.") }
    Run.shared.keep(temporary)
    Run.shared.finish("stripped", [
        ("kind", .string(videoTypes[kind] != nil ? "video" : "image")),
        ("bytes", .int(size.intValue)),
        ("removed", .array(removed.map { .string($0) })),
    ], code: 0)
}

// MARK: - Video frames

/// A grey copy of the image, at most ``side`` pixels on its longer side (or exactly ``fixed``).
func grey(_ image: CGImage, side: Int, fixed: (Int, Int)? = nil) -> (pixels: [UInt8], width: Int, height: Int)? {
    var width = fixed?.0 ?? 0
    var height = fixed?.1 ?? 0
    if fixed == nil {
        let scale = min(1, Double(side) / Double(max(image.width, image.height)))
        width = max(3, Int(Double(image.width) * scale))
        height = max(3, Int(Double(image.height) * scale))
    }
    var pixels = [UInt8](repeating: 0, count: width * height)
    let drawn = pixels.withUnsafeMutableBytes { raw -> Bool in
        guard let context = CGContext(data: raw.baseAddress, width: width, height: height,
                                      bitsPerComponent: 8, bytesPerRow: width,
                                      space: CGColorSpaceCreateDeviceGray(),
                                      bitmapInfo: CGImageAlphaInfo.none.rawValue)
        else { return false }
        context.interpolationQuality = .medium
        context.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
        return true
    }
    return drawn ? (pixels, width, height) : nil
}

/// Sharpness: the variance of the 4-neighbour Laplacian of a grey copy.
func sharpness(_ image: CGImage) -> Double {
    guard let (p, w, h) = grey(image, side: 640) else { return 0 }
    var sum = 0.0
    var squares = 0.0
    for y in 1..<(h - 1) {
        for x in 1..<(w - 1) {
            let at = y * w + x
            let value = Int(p[at - w]) + Int(p[at + w]) + Int(p[at - 1]) + Int(p[at + 1]) - 4 * Int(p[at])
            sum += Double(value)
            squares += Double(value * value)
        }
    }
    let count = Double((w - 2) * (h - 2))
    let mean = sum / count
    return squares / count - mean * mean
}

func thumbnail(_ image: CGImage) -> [UInt8] {
    grey(image, side: 32, fixed: (32, 32))?.pixels ?? []
}

/// Mean absolute difference of two thumbnails, as a share of full scale.
func difference(_ a: [UInt8], _ b: [UInt8]) -> Double {
    guard a.count == b.count, !a.isEmpty else { return 1 }
    var total = 0
    for at in 0..<a.count { total += abs(Int(a[at]) - Int(b[at])) }
    return Double(total) / Double(a.count) / 255
}

struct Candidate {
    let file: URL
    let video: Int
    let score: Double
    let thumb: [UInt8]
}

struct FrameCounts {
    var kept = 0
    var droppedBlur = 0
    var droppedDuplicate = 0
    var videos = 0
}

/// Cuts the videos into frames in ``folder`` (JPEG, no metadata), then drops the blurred ones and
/// the near-repeats of the frame kept before them.
func extractFrames(_ videos: [URL], into folder: URL) async -> FrameCounts {
    var readable: [(AVURLAsset, Double)] = []
    for url in videos {
        let asset = AVURLAsset(url: url)
        guard let duration = try? await asset.load(.duration).seconds, duration.isFinite,
              duration > 0, let tracks = try? await asset.loadTracks(withMediaType: .video),
              !tracks.isEmpty
        else {
            warn("video_unreadable")
            continue
        }
        readable.append((asset, duration))
    }
    let total = readable.reduce(0) { $0 + $1.1 }
    let rate = total > 0 ? min(frameRate, Double(maximumFrames) / total) : frameRate
    var candidates: [Candidate] = []
    for (index, (asset, duration)) in readable.enumerated() {
        let generator = AVAssetImageGenerator(asset: asset)
        generator.appliesPreferredTrackTransform = true
        generator.requestedTimeToleranceBefore = .zero
        generator.requestedTimeToleranceAfter = .zero
        generator.maximumSize = CGSize(width: frameSide, height: frameSide)
        let count = max(1, Int(duration * rate))
        for step in 0..<count {
            let seconds = min(duration, (Double(step) + 0.5) / rate)
            guard let (image, _) = try? await generator.image(
                at: CMTime(seconds: seconds, preferredTimescale: 600)),
                  let jpeg = jpegOf(image, side: frameSide, quality: frameQuality)
            else { continue }
            let file = folder.appendingPathComponent(
                String(format: "quotemem-frame-%04d.jpg", candidates.count + 1))
            guard (try? jpeg.write(to: file)) != nil else { continue }
            candidates.append(Candidate(file: file, video: index, score: sharpness(image),
                                        thumb: thumbnail(image)))
        }
    }
    var counts = FrameCounts(videos: readable.count)
    let scores = candidates.map(\.score).sorted()
    let median = scores.isEmpty ? 0 : scores[scores.count / 2]
    var last: Candidate?
    for candidate in candidates {
        if candidate.score < blurShareOfMedian * median {
            counts.droppedBlur += 1
            try? FileManager.default.removeItem(at: candidate.file)
        } else if let previous = last, previous.video == candidate.video,
                  difference(previous.thumb, candidate.thumb) < duplicateDifference {
            counts.droppedDuplicate += 1
            try? FileManager.default.removeItem(at: candidate.file)
        } else {
            counts.kept += 1
            last = candidate
        }
    }
    return counts
}

// MARK: - Reconstruction

/// The photos, videos and gravity files (``<photo>_gravity.txt``) at the top of the folder.
func inputsIn(_ folder: URL) -> (photos: [URL], videos: [URL], gravity: [URL]) {
    let names = (try? FileManager.default.contentsOfDirectory(atPath: folder.path)) ?? []
    var photos: [URL] = []
    var videos: [URL] = []
    var gravity: [URL] = []
    for name in names.sorted() where !name.hasPrefix(".") {
        let url = folder.appendingPathComponent(name)
        let kind = extensionOf(url)
        if photoExtensions.contains(kind) {
            photos.append(url)
        } else if videoExtensions.contains(kind) {
            videos.append(url)
        } else if name.lowercased().hasSuffix("_gravity.txt") {
            gravity.append(url)
        }
    }
    return (photos, videos, gravity)
}

/// The file in ``folder`` under its own name: a hard link, else a copy.
func place(_ file: URL, in folder: URL) -> Bool {
    let target = folder.appendingPathComponent(file.lastPathComponent)
    if (try? FileManager.default.linkItem(at: file, to: target)) != nil { return true }
    return (try? FileManager.default.copyItem(at: file, to: target)) != nil
}

/// The failure code for a request error, read from its type and domain only.
func failureFor(_ error: Error) -> (FailCode, String) {
    if #available(macOS 14.0, *), let known = error as? PhotogrammetrySession.Error {
        switch known {
        case .invalidImages:
            return (.invalidInput, "The photos could not be read.")
        case .invalidOutput:
            return (.reconstructionFailed, "The model could not be written.")
        case .insufficientStorage:
            return (.reconstructionFailed, "There is not enough free disk space.")
        @unknown default:
            break
        }
    }
    let ns = error as NSError
    if ns.domain == NSPOSIXErrorDomain && ns.code == Int(ENOMEM) {
        return (.insufficientMemory, "There is not enough memory to make the model.")
    }
    let text = "\(ns.localizedDescription) \(ns.localizedFailureReason ?? "")".lowercased()
    if text.contains("memory") {
        return (.insufficientMemory, "There is not enough memory to make the model.")
    }
    return (.reconstructionFailed,
            "The photos could not be combined into a model; take more photos with more overlap.")
}

/// Runs the session on ``input``; it writes the model to ``usdz``.
func reconstruct(input: URL, usdz: URL, detail: PhotogrammetrySession.Request.Detail,
                 objectMasking: Bool) async {
    var configuration = PhotogrammetrySession.Configuration()
    configuration.isObjectMaskingEnabled = objectMasking
    let session: PhotogrammetrySession
    do {
        session = try PhotogrammetrySession(input: input, configuration: configuration)
    } catch {
        Run.shared.diagnose("session: \(type(of: error)) \((error as NSError).domain) \((error as NSError).code)")
        fail(.invalidInput, "The photo folder could not be opened.")
    }
    Run.shared.setSession(session)
    var lastProgress = Date.distantPast
    var eta: Double?
    var completed = false
    do {
        try session.process(requests: [.modelFile(url: usdz, detail: detail)])
        for try await output in session.outputs {
            switch output {
            case .requestProgress(_, let fraction):
                let now = Date()
                if now.timeIntervalSince(lastProgress) >= progressInterval || fraction >= 1 {
                    lastProgress = now
                    Run.shared.emit("progress", [
                        ("stage", .string("reconstructing")),
                        ("fraction", .number(min(max(fraction, 0), 1), decimals: 3)),
                        ("eta_s", eta.map { .number($0, decimals: 1) } ?? .null),
                    ])
                }
            case .requestError(_, let error):
                Run.shared.diagnose("request: \(type(of: error)) \((error as NSError).domain) \((error as NSError).code)")
                let (code, message) = failureFor(error)
                fail(code, message)
            case .requestComplete(_, let result):
                if case .modelFile = result { completed = true }
            case .processingComplete:
                if !completed {
                    fail(.reconstructionFailed, "The reconstruction ended without a model.")
                }
                Run.shared.setSession(nil)
                return
            case .processingCancelled:
                fail(.cancelled, "The reconstruction was cancelled.")
            case .invalidSample, .skippedSample:
                warn("photo_skipped")
            case .automaticDownsampling:
                warn("photos_downsampled")
            case .inputComplete:
                break
            default:
                if #available(macOS 14.0, *) {
                    if case .requestProgressInfo(_, let info) = output {
                        eta = info.estimatedRemainingTime
                    } else if case .stitchingIncomplete = output {
                        warn("stitching_incomplete")
                    }
                }
            }
        }
    } catch {
        Run.shared.diagnose("process: \(type(of: error)) \((error as NSError).domain) \((error as NSError).code)")
        let (code, message) = failureFor(error)
        fail(code, message)
    }
    fail(.reconstructionFailed, "The reconstruction stopped early.")
}

// MARK: - Conversion: USDZ to GLB

/// One material of the GLB: a base colour texture (loaded by ModelIO, or named for the archive
/// fallback) and a base colour.
struct Slot {
    var texture: MDLTexture?
    var textureName: String?
    var color: SIMD4<Float> = SIMD4(1, 1, 1, 1)
}

struct MeshData {
    var positions: [Float] = []  // xyz per vertex
    var normals: [Float] = []
    var uvs: [Float] = []  // glTF convention: v = 0 at the top of the image
    var slots: [Slot] = []
    var groups: [[UInt32]] = []  // the triangle indices of each slot
    var triangles: Int { groups.reduce(0) { $0 + $1.count } / 3 }
}

struct ConversionError: Error {
    let what: String
}

/// The attribute's values, as ``components`` floats per vertex.
func readAttribute(_ mesh: MDLMesh, _ name: String, _ format: MDLVertexFormat,
                   components: Int) -> [Float]? {
    guard let data = mesh.vertexAttributeData(forAttributeNamed: name, as: format) else { return nil }
    var values = [Float](repeating: 0, count: mesh.vertexCount * components)
    let base = data.dataStart
    for vertex in 0..<mesh.vertexCount {
        let element = base.advanced(by: vertex * data.stride).assumingMemoryBound(to: Float.self)
        for component in 0..<components {
            values[vertex * components + component] = element[component]
        }
    }
    return values
}

/// The base colour texture file each material names, before loadTextures() replaces the name.
func textureNames(_ asset: MDLAsset) -> [ObjectIdentifier: String] {
    var names: [ObjectIdentifier: String] = [:]
    for case let mesh as MDLMesh in asset.childObjects(of: MDLMesh.self) {
        for case let submesh as MDLSubmesh in mesh.submeshes ?? [] {
            guard let material = submesh.material,
                  let property = material.property(with: .baseColor) else { continue }
            if let url = property.urlValue {
                names[ObjectIdentifier(material)] = url.lastPathComponent
            } else if property.type == .string, let text = property.stringValue, !text.isEmpty {
                names[ObjectIdentifier(material)] = (text as NSString).lastPathComponent
            }
        }
    }
    return names
}

/// The material's slot and the key that tells equal slots apart.
func slotOf(_ material: MDLMaterial?, names: [ObjectIdentifier: String]) -> (String, Slot) {
    guard let material, let property = material.property(with: .baseColor) else {
        return ("plain", Slot())
    }
    var slot = Slot()
    slot.textureName = names[ObjectIdentifier(material)]
    if property.type == .texture, let texture = property.textureSamplerValue?.texture {
        slot.texture = texture
    }
    switch property.type {
    case .float3: slot.color = SIMD4(property.float3Value, 1)
    case .float4: slot.color = property.float4Value
    case .color:
        if let color = property.color, let rgb = color.converted(
            to: CGColorSpace(name: CGColorSpace.linearSRGB)!, intent: .defaultIntent, options: nil),
           let c = rgb.components, c.count >= 3 {
            slot.color = SIMD4(Float(c[0]), Float(c[1]), Float(c[2]), Float(c.count > 3 ? c[3] : 1))
        }
    default: break
    }
    if let name = slot.textureName { return ("name:" + name, slot) }
    if let texture = slot.texture { return ("texture:\(ObjectIdentifier(texture).hashValue)", slot) }
    if slot.texture == nil && slot.textureName == nil && property.type == .texture {
        return ("missing", slot)
    }
    return ("color:\(slot.color)", slot)
}

/// Every triangle mesh of the asset, its node transform baked in, its triangles grouped by
/// base colour material.
func gatherMeshes(_ asset: MDLAsset, names: [ObjectIdentifier: String]) throws -> MeshData {
    var out = MeshData()
    var slotIndex: [String: Int] = [:]
    // glTF is Y-up; a Z-up asset turns -90 degrees about X: (x, y, z) -> (x, z, -y).
    let upright = asset.upAxis.z > 0.5
        ? simd_float4x4(SIMD4(1, 0, 0, 0), SIMD4(0, 0, -1, 0), SIMD4(0, 1, 0, 0), SIMD4(0, 0, 0, 1))
        : matrix_identity_float4x4
    let meshes = asset.childObjects(of: MDLMesh.self).compactMap { $0 as? MDLMesh }
    for mesh in meshes {
        if mesh.vertexAttributeData(forAttributeNamed: MDLVertexAttributeNormal) == nil {
            mesh.addNormals(withAttributeNamed: MDLVertexAttributeNormal, creaseThreshold: 0.5)
        }
        guard let positions = readAttribute(mesh, MDLVertexAttributePosition, .float3, components: 3),
              let normals = readAttribute(mesh, MDLVertexAttributeNormal, .float3, components: 3)
        else { continue }
        let uvs = readAttribute(mesh, MDLVertexAttributeTextureCoordinate, .float2, components: 2)
            ?? [Float](repeating: 0, count: mesh.vertexCount * 2)
        let transform = upright * MDLTransform.globalTransform(with: mesh, atTime: 0)
        let linear = simd_float3x3(SIMD3(transform.columns.0.x, transform.columns.0.y, transform.columns.0.z),
                                   SIMD3(transform.columns.1.x, transform.columns.1.y, transform.columns.1.z),
                                   SIMD3(transform.columns.2.x, transform.columns.2.y, transform.columns.2.z))
        let normalMatrix = linear.inverse.transpose
        let first = UInt32(out.positions.count / 3)
        for vertex in 0..<mesh.vertexCount {
            let p = transform * SIMD4(positions[vertex * 3], positions[vertex * 3 + 1],
                                      positions[vertex * 3 + 2], 1)
            out.positions += [p.x, p.y, p.z]
            var n = normalMatrix * SIMD3(normals[vertex * 3], normals[vertex * 3 + 1],
                                         normals[vertex * 3 + 2])
            let length = simd_length(n)
            n = length > 1e-12 && length.isFinite ? n / length : SIMD3(0, 1, 0)
            out.normals += [n.x, n.y, n.z]
            // USD texture coordinates start at the bottom of the image, glTF's at the top.
            out.uvs += [uvs[vertex * 2], 1 - uvs[vertex * 2 + 1]]
        }
        for case let submesh as MDLSubmesh in mesh.submeshes ?? [] {
            guard submesh.geometryType == .triangles else { continue }
            let (key, slot) = slotOf(submesh.material, names: names)
            let index: Int
            if let known = slotIndex[key] {
                index = known
            } else {
                index = out.slots.count
                slotIndex[key] = index
                out.slots.append(slot)
                out.groups.append([])
            }
            let map = submesh.indexBuffer(asIndexType: .uInt32).map()
            let indices = map.bytes.assumingMemoryBound(to: UInt32.self)
            for at in 0..<submesh.indexCount {
                let vertex = indices[at]
                guard Int(vertex) < mesh.vertexCount else {
                    throw ConversionError(what: "an index is out of range")
                }
                out.groups[index].append(first + vertex)
            }
        }
    }
    if out.triangles == 0 {
        throw ConversionError(what: "no triangles")
    }
    return out
}

/// A stored (uncompressed) zip entry's bytes, by central directory; USDZ files are such zips.
func zipEntries(_ data: Data) -> [(name: String, bytes: Data)] {
    func u16(_ at: Int) -> Int { Int(data[at]) | Int(data[at + 1]) << 8 }
    func u32(_ at: Int) -> Int { u16(at) | u16(at + 2) << 16 }
    let count = data.count
    guard count >= 22 else { return [] }
    var end = -1
    var at = count - 22
    while at >= max(0, count - 22 - 65_535) {
        if u32(at) == 0x0605_4b50 { end = at; break }
        at -= 1
    }
    guard end >= 0 else { return [] }
    let entries = u16(end + 10)
    var cursor = u32(end + 16)
    var found: [(String, Data)] = []
    for _ in 0..<entries {
        guard cursor + 46 <= count, u32(cursor) == 0x0201_4b50 else { break }
        let method = u16(cursor + 10)
        let size = u32(cursor + 20)
        let nameLength = u16(cursor + 28)
        let extraLength = u16(cursor + 30)
        let commentLength = u16(cursor + 32)
        let local = u32(cursor + 42)
        guard cursor + 46 + nameLength <= count else { break }
        let name = String(decoding: data[(cursor + 46)..<(cursor + 46 + nameLength)], as: UTF8.self)
        cursor += 46 + nameLength + extraLength + commentLength
        guard method == 0, local + 30 <= count, u32(local) == 0x0403_4b50 else { continue }
        let start = local + 30 + u16(local + 26) + u16(local + 28)
        guard start + size <= count else { continue }
        found.append((name, data.subdata(in: start..<(start + size))))
    }
    return found
}

/// A base colour texture read straight from the USDZ archive: the file the material names, or
/// for a model with one material, the largest image that is not a normal, occlusion,
/// roughness or displacement map.
func imageFromArchive(_ entries: [(name: String, bytes: Data)], name: String?,
                      guessLargest: Bool) -> CGImage? {
    let images = entries.filter {
        ["png", "jpg", "jpeg"].contains(($0.name as NSString).pathExtension.lowercased())
    }
    var pick = images.first { name != nil && ($0.name as NSString).lastPathComponent == name }
    if pick == nil && guessLargest {
        let other = ["norm", "ao", "occlusion", "rough", "disp", "metal", "spec", "emissive"]
        pick = images.filter { entry in
            let base = (entry.name as NSString).lastPathComponent.lowercased()
            return !other.contains { base.contains($0) }
        }.max { $0.bytes.count < $1.bytes.count }
    }
    guard let bytes = pick?.bytes,
          let source = CGImageSourceCreateWithData(bytes as CFData, nil)
    else { return nil }
    return CGImageSourceCreateImageAtIndex(source, 0, nil)
}

/// The image as a JPEG at most ``side`` pixels on its longer side (sRGB, no metadata).
func jpegOf(_ image: CGImage, side: Int, quality: Double = 0.85) -> Data? {
    let scale = min(1, Double(side) / Double(max(image.width, image.height)))
    let width = max(1, Int((Double(image.width) * scale).rounded()))
    let height = max(1, Int((Double(image.height) * scale).rounded()))
    guard let space = CGColorSpace(name: CGColorSpace.sRGB),
          let context = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8,
                                  bytesPerRow: 0, space: space,
                                  bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)
    else { return nil }
    context.interpolationQuality = .high
    context.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
    guard let scaled = context.makeImage() else { return nil }
    let data = NSMutableData()
    guard let destination = CGImageDestinationCreateWithData(
        data as CFMutableData, UTType.jpeg.identifier as CFString, 1, nil)
    else { return nil }
    CGImageDestinationAddImage(destination, scaled,
                               [kCGImageDestinationLossyCompressionQuality: quality] as CFDictionary)
    guard CGImageDestinationFinalize(destination) else { return nil }
    return data as Data
}

/// The glTF 2.0 binary of the mesh: one primitive and one material per slot, each slot's
/// texture embedded as JPEG (``jpegs``, nil for a slot without one); no uri anywhere.
func glbOf(_ mesh: MeshData, jpegs: [Data?]) throws -> Data {
    var binary = Data()
    var views: [[String: Any]] = []
    func append(_ bytes: Data, target: Int?) -> Int {
        while binary.count % 4 != 0 { binary.append(0) }
        var view: [String: Any] = ["buffer": 0, "byteOffset": binary.count, "byteLength": bytes.count]
        if let target { view["target"] = target }
        binary.append(bytes)
        views.append(view)
        return views.count - 1
    }
    func bytesOf<T>(_ values: [T]) -> Data { values.withUnsafeBufferPointer { Data(buffer: $0) } }

    let vertexCount = mesh.positions.count / 3
    var low = SIMD3<Float>(repeating: .infinity)
    var high = SIMD3<Float>(repeating: -.infinity)
    for vertex in 0..<vertexCount {
        let p = SIMD3(mesh.positions[vertex * 3], mesh.positions[vertex * 3 + 1],
                      mesh.positions[vertex * 3 + 2])
        guard p.x.isFinite, p.y.isFinite, p.z.isFinite else {
            throw ConversionError(what: "a position is not finite")
        }
        low = simd_min(low, p)
        high = simd_max(high, p)
    }
    var accessors: [[String: Any]] = [
        ["bufferView": append(bytesOf(mesh.positions), target: 34962), "componentType": 5126,
         "count": vertexCount, "type": "VEC3",
         "min": [low.x, low.y, low.z].map(Double.init), "max": [high.x, high.y, high.z].map(Double.init)],
        ["bufferView": append(bytesOf(mesh.normals), target: 34962), "componentType": 5126,
         "count": vertexCount, "type": "VEC3"],
        ["bufferView": append(bytesOf(mesh.uvs), target: 34962), "componentType": 5126,
         "count": vertexCount, "type": "VEC2"],
    ]
    var primitives: [[String: Any]] = []
    var materials: [[String: Any]] = []
    var images: [[String: Any]] = []
    for index in mesh.slots.indices where !mesh.groups[index].isEmpty {
        let slot = mesh.slots[index]
        let indices = mesh.groups[index]
        accessors.append(["bufferView": append(bytesOf(indices), target: 34963),
                          "componentType": 5125, "count": indices.count, "type": "SCALAR"])
        var pbr: [String: Any] = ["metallicFactor": 0, "roughnessFactor": 1]
        if let jpeg = jpegs[index] {
            images.append(["bufferView": append(jpeg, target: nil), "mimeType": "image/jpeg"])
            pbr["baseColorTexture"] = ["index": images.count - 1]
        } else {
            pbr["baseColorFactor"] = [slot.color.x, slot.color.y, slot.color.z, slot.color.w]
                .map { Double(min(max($0, 0), 1)) }
        }
        materials.append(["name": "material\(materials.count)", "pbrMetallicRoughness": pbr])
        primitives.append(["attributes": ["POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2],
                           "indices": accessors.count - 1, "material": materials.count - 1,
                           "mode": 4])
    }
    var json: [String: Any] = [
        "asset": ["version": "2.0", "generator": "quotemem-photo3d"],
        "scene": 0,
        "scenes": [["nodes": [0]]],
        "nodes": [["mesh": 0, "name": "place"]],
        "meshes": [["primitives": primitives]],
        "materials": materials,
        "accessors": accessors,
    ]
    if !images.isEmpty {
        json["images"] = images
        json["samplers"] = [["magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497]]
        json["textures"] = images.indices.map { ["sampler": 0, "source": $0] }
    }
    while binary.count % 4 != 0 { binary.append(0) }
    json["bufferViews"] = views
    json["buffers"] = [["byteLength": binary.count]]
    var text = try JSONSerialization.data(withJSONObject: json, options: [.sortedKeys])
    while text.count % 4 != 0 { text.append(0x20) }
    let total = 12 + 8 + text.count + 8 + binary.count
    var glb = Data(capacity: total)
    func put(_ value: UInt32) { withUnsafeBytes(of: value.littleEndian) { glb.append(contentsOf: $0) } }
    put(0x4654_6C67)  // "glTF"
    put(2)
    put(UInt32(total))
    put(UInt32(text.count))
    put(0x4E4F_534A)  // "JSON"
    glb.append(text)
    put(UInt32(binary.count))
    put(0x004E_4942)  // "BIN\0"
    glb.append(binary)
    return glb
}

/// Converts the USDZ at ``usdz`` to the GLB at ``output`` (temp file, then rename).
func convert(usdz: URL, output: URL, textureSide: Int, started: Date) -> Never {
    Run.shared.emit("stage", [("stage", .string("converting"))])
    let asset = MDLAsset(url: usdz)
    let names = textureNames(asset)
    asset.loadTextures()
    let mesh: MeshData
    do {
        mesh = try gatherMeshes(asset, names: names)
    } catch let error as ConversionError {
        Run.shared.diagnose("conversion: \(error.what)")
        fail(.conversionFailed, "The model could not be converted.")
    } catch {
        fail(.conversionFailed, "The model could not be converted.")
    }
    var entries: [(name: String, bytes: Data)]?
    var jpegs: [Data?] = []
    var missing = false
    for slot in mesh.slots {
        var image = slot.texture?.imageFromTexture()?.takeUnretainedValue()
        let wanted = slot.textureName != nil || slot.texture != nil
        if image == nil && (wanted || mesh.slots.count == 1) {
            if entries == nil {
                entries = (try? Data(contentsOf: usdz, options: .mappedIfSafe)).map(zipEntries) ?? []
            }
            image = imageFromArchive(entries ?? [], name: slot.textureName,
                                     guessLargest: mesh.slots.count == 1)
            if image != nil { Run.shared.diagnose("texture read from the archive") }
        }
        let jpeg = image.flatMap { jpegOf($0, side: textureSide) }
        if jpeg == nil && wanted { missing = true }
        jpegs.append(jpeg)
    }
    if missing { warn("texture_missing") }
    let glb: Data
    do {
        glb = try glbOf(mesh, jpegs: jpegs)
    } catch {
        Run.shared.diagnose("glb: \(error)")
        fail(.conversionFailed, "The model could not be converted.")
    }
    if glb.count > maximumGLBBytes {
        fail(.modelTooLarge, "The model is too large; use a lower detail.")
    }
    let temporary = output.deletingLastPathComponent()
        .appendingPathComponent(".\(output.lastPathComponent).tmp-\(getpid())")
    Run.shared.removeOnExit(temporary)
    do {
        try glb.write(to: temporary)
    } catch {
        fail(.conversionFailed, "The model file could not be written.")
    }
    guard rename(temporary.path, output.path) == 0 else {
        fail(.conversionFailed, "The model file could not be written.")
    }
    Run.shared.keep(temporary)
    Run.shared.finish("done", [
        ("bytes", .int(glb.count)),
        ("triangles", .int(mesh.triangles)),
        ("vertices", .int(mesh.positions.count / 3)),
        ("seconds", .number(Date().timeIntervalSince(started), decimals: 1)),
    ], code: 0)
}

// MARK: - Main

@main
struct Photo3D {
    static func main() async {
        let started = Date()
        let options = parseOptions(Array(CommandLine.arguments.dropFirst()))
        if options.check {
            let reason = unsupportedReason()
            Run.shared.finish("capability", [
                ("supported", .bool(reason == nil)),
                ("reason", reason.map { .string($0) } ?? .null),
                ("os", .string(osVersionText())),
            ], code: 0)
        }
        Signals.shared.install()
        Run.shared.silenceFrameworkLogs()
        if let (from, to) = options.strip {
            await strip(from, to)
        }
        if let file = options.probe {
            await probe(file)
        }
        guard let output = options.output,
              FileManager.default.fileExists(atPath: output.deletingLastPathComponent().path)
        else { fail(.invalidInput, "An output file in an existing folder is needed.") }
        guard let detail = detailOf(options.detail) else {
            fail(.invalidInput, "The detail must be preview, reduced, medium or full.")
        }
        let textureSide = ["preview", "reduced"].contains(options.detail)
            ? lowDetailTextureSide : maximumTextureSide
        if let usdz = options.fromUSDZ {
            guard FileManager.default.isReadableFile(atPath: usdz.path) else {
                fail(.invalidInput, "The model file could not be read.")
            }
            convert(usdz: usdz, output: output, textureSide: textureSide, started: started)
        }
        if let reason = unsupportedReason() {
            fail(.unsupported, reason == "macos_too_old"
                 ? "This version of macOS cannot make 3D models."
                 : "This Mac cannot make 3D models.")
        }
        guard let input = options.input else { fail(.invalidInput, "A photo folder is needed.") }
        var isFolder: ObjCBool = false
        guard FileManager.default.fileExists(atPath: input.path, isDirectory: &isFolder),
              isFolder.boolValue
        else { fail(.invalidInput, "The photo folder does not exist.") }
        let inputs = inputsIn(input)
        if inputs.photos.isEmpty && inputs.videos.isEmpty {
            fail(.invalidInput, "The folder holds no photos or videos.")
        }
        if inputs.videos.isEmpty && inputs.photos.count < minimumPhotos {
            fail(.tooFewPhotos, "At least \(minimumPhotos) photos are needed.")
        }
        let fileManager = FileManager.default
        let work = (options.work ?? fileManager.temporaryDirectory)
            .appendingPathComponent("quotemem-photo3d-\(getpid())", isDirectory: true)
        do {
            try fileManager.createDirectory(at: work, withIntermediateDirectories: true)
        } catch {
            fail(.invalidInput, "The work folder could not be made.")
        }
        Run.shared.removeOnExit(work)
        var source = input
        var count = inputs.photos.count
        if !inputs.videos.isEmpty {
            // The session reads one folder: the frames, with the photos (and their gravity
            // files) linked beside them under their own names.
            source = work.appendingPathComponent("frames", isDirectory: true)
            do {
                try fileManager.createDirectory(at: source, withIntermediateDirectories: true)
            } catch {
                fail(.invalidInput, "The work folder could not be made.")
            }
            Run.shared.emit("stage", [("stage", .string("extracting"))])
            let frames = await extractFrames(inputs.videos, into: source)
            Run.shared.emit("frames", [
                ("kept", .int(frames.kept)), ("dropped_blur", .int(frames.droppedBlur)),
                ("dropped_duplicate", .int(frames.droppedDuplicate)), ("videos", .int(frames.videos)),
            ])
            for file in inputs.photos + inputs.gravity where !place(file, in: source) {
                fail(.invalidInput, "The photos could not be prepared.")
            }
            count += frames.kept
            if count < minimumPhotos {
                fail(.tooFewPhotos, "At least \(minimumPhotos) photos or sharp video frames are needed.")
            }
        }
        Run.shared.emit("started", [("photos", .int(count))])
        let usdz = work.appendingPathComponent("model.usdz")
        await reconstruct(input: source, usdz: usdz, detail: detail,
                          objectMasking: options.objectMasking)
        convert(usdz: usdz, output: output, textureSide: textureSide, started: started)
    }
}
