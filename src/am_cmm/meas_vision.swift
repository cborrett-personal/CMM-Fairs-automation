// Local OCR provider. Accept one JSON-encoded file path per line.
import CoreGraphics
import Foundation
import ImageIO
import Vision

func recognize(_ path: String) throws -> [[String: Any]] {
    let url = URL(fileURLWithPath: path)
    guard let source = CGImageSourceCreateWithURL(url as CFURL, nil),
          let image = CGImageSourceCreateImageAtIndex(source, 0, nil) else {
        throw CocoaError(.fileReadCorruptFile)
    }
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = false
    request.recognitionLanguages = ["en-US"]
    try VNImageRequestHandler(cgImage: image).perform([request])
    return (request.results ?? []).compactMap { observation in
        let candidates = observation.topCandidates(3)
        guard let top = candidates.first else { return nil }
        let bbox = observation.boundingBox
        let coordinates = [
            Double(bbox.minX) * Double(image.width),
            Double(1 - bbox.maxY) * Double(image.height),
            Double(bbox.maxX) * Double(image.width),
            Double(1 - bbox.minY) * Double(image.height),
        ]
        return [
            "raw": top.string,
            "confidence": top.confidence,
            "bbox_px": coordinates,
            "bbox_space": "crop_pixels_top_left",
            "engine": "Apple Vision",
            "revision": request.revision,
            "alternatives": candidates.dropFirst().map { ["raw": $0.string, "confidence": $0.confidence] },
        ]
    }
}

while let line = readLine() {
    var message: [String: Any]
    do {
        let path = try JSONDecoder().decode(String.self, from: Data(line.utf8))
        message = ["tokens": try recognize(path)]
    } catch {
        message = ["error": error.localizedDescription]
    }
    let data = try JSONSerialization.data(withJSONObject: message, options: [.sortedKeys])
    print(String(decoding: data, as: UTF8.self))
}
