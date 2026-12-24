// maps-eta: ask Apple Maps how long a drive takes right now, between two coordinates.
//
//   chief-maps-eta --from LAT,LON --to LAT,LON
//
// It prints exactly one line of JSON and exits 0:
//   {"distance_m":27000,"ok":true,"travel_s":1500}      or      {"error":"...","ok":false}
//
// What it does not do: it reads and writes no files, starts no other program, takes no other
// arguments, and sends nothing but the two coordinates (cos rounds them to about 100 m first).
// Error text never contains the coordinates.
import Foundation
import MapKit

func reply(_ object: [String: Any]) -> Never {
    let data = (try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])) ?? Data("{\"ok\":false}".utf8)
    print(String(decoding: data, as: UTF8.self))
    exit(0)
}

func fail(_ text: String) -> Never {
    reply(["ok": false, "error": String(text.prefix(100))])
}

func coordinate(_ text: String) -> CLLocationCoordinate2D? {
    let parts = text.split(separator: ",", omittingEmptySubsequences: false)
        .map { Double($0.trimmingCharacters(in: .whitespaces)) }
    guard parts.count == 2, let lat = parts[0], let lon = parts[1],
          (-90.0...90.0).contains(lat), (-180.0...180.0).contains(lon) else { return nil }
    return CLLocationCoordinate2D(latitude: lat, longitude: lon)
}

let args = Array(CommandLine.arguments.dropFirst())
guard args.count == 4, args[0] == "--from", args[2] == "--to",
      let from = coordinate(args[1]), let to = coordinate(args[3]) else {
    fail("usage: chief-maps-eta --from LAT,LON --to LAT,LON")
}

let request = MKDirections.Request()
request.source = MKMapItem(placemark: MKPlacemark(coordinate: from))
request.destination = MKMapItem(placemark: MKPlacemark(coordinate: to))
request.transportType = .automobile
request.departureDate = Date()

var outcome: [String: Any]? = nil
MKDirections(request: request).calculateETA { response, error in
    if let response = response {
        outcome = ["ok": true,
                   "travel_s": Int(response.expectedTravelTime.rounded()),
                   "distance_m": Int(response.distance.rounded())]
    } else {
        outcome = ["ok": false, "error": String((error?.localizedDescription ?? "no route").prefix(100))]
    }
}

// The answer arrives on the main run loop, so spin it (a semaphore wait would block it) for at most 15 s.
let deadline = Date().addingTimeInterval(15)
while outcome == nil && Date() < deadline {
    RunLoop.main.run(until: Date().addingTimeInterval(0.1))
}
reply(outcome ?? ["ok": false, "error": "timed out asking Apple Maps"])
