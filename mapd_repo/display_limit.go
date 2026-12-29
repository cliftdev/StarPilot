package main

import (
	"log/slog"
	"math"

	"pfeifer.dev/mapd/cereal/custom"
	"pfeifer.dev/mapd/cereal/log"
	"pfeifer.dev/mapd/maps"
	m "pfeifer.dev/mapd/math"
	ms "pfeifer.dev/mapd/settings"
)

// The limit for a sign that only shows it (--display-limit). GetCurrentWay stays silent as soon as a second road is near, because its
// answer may drive a speed control: on a Ram 2500's drives that was 60% of the driving. A sign needs the number, not the road, so this
//   - leaves out roads that cross the truck's heading,
//   - answers when all the roads that are left have the same limit, or none has one,
//   - stays with its last number while a road with that limit fits best, without a break.
//
// It is never a match: roadStatus, wayId, names, previews and curves don't know about it.
//
// The angles are what 385 minutes of drives showed. On its own road the truck was within 9 degrees of the road's direction for 99% of
// the time at 30-45 mph and within 21 degrees at 20-30 mph. A road is left out only when it clearly crosses and believed only when it
// clearly runs along; in between (a turn, a junction at an angle) it still counts as another road.
const (
	displayCrossingDeg = 45
	displayAlongDeg    = 15
	displayNearerM     = 3.0           // stay: the nearest road with another limit is at least this much (10 feet) farther away
	displayStayNs      = 1_000_000_000 // stay: only while the number has fitted without a break
	displayHeadingMps  = 2.2           // below 5 mph the GPS heading wanders: keep the last one
	displaySameMps     = 0.1
	// 125 mph. The highest limits on roads are 160 km/h and 85 mph, and "none" on an Autobahn is no number. What is above it is a typing
	// error (OpenStreetMap has "351 mph" and "2525 mph").
	displayMostMps = 56
)

type DisplayLimit struct {
	Status    custom.MapdOut_DisplayLimitStatus
	Mps       float32
	OtherRoad bool // unknown, and the last number is no longer around
}

type displayMatcher struct {
	heading    float64 // degrees
	hasHeading bool
	limit      float64 // the last number, 0 none
	limitAt    uint64
}

type displayRoad struct {
	limit    float64 // in the truck's direction, 0 none
	distance float32
	fits     bool // close enough for a match, and along the heading
}

func (s *State) clearDisplayLimit() {
	s.displayMatcher = displayMatcher{}
	s.Display = DisplayLimit{}
	if s.ForDisplay {
		s.Display.Status = custom.MapdOut_DisplayLimitStatus_unknown
	}
}

var displayMatch = (*displayMatcher).match // replaced in a test

// matchDisplay must not be able to stop the program: the strict answer comes after it, in the same message, and on a car that isn't let
// off a dead map program switches openpilot off. After an error there is no willing answer until the next start.
func (s *State) matchDisplay(location log.GpsLocationData, fixMono uint64) {
	defer func() {
		if failure := recover(); failure != nil {
			s.ForDisplay = false
			s.clearDisplayLimit()
			slog.Error("display limit failed, going on without it", "error", failure)
		}
	}()
	s.Display = displayMatch(&s.displayMatcher, &s.Data, location, fixMono)
}

// roads are the ones GetCurrentWay would call plausible, except those that cross the heading.
func (d *displayMatcher) roads(tile *maps.Offline, location log.GpsLocationData) []displayRoad {
	pos := m.PosFromLocation(location)
	candidates, indexed := tile.WaysNear(pos)
	count := len(candidates)
	if !indexed {
		count = tile.Ways.Len()
	}
	roads := make([]displayRoad, 0, 4)
	seen := make(map[int64]struct{}, 4)
	for c := range count {
		i := c
		if indexed {
			i = int(candidates[c])
		}
		if !tile.WayMayMatch(i, location, 2) {
			continue
		}
		way := tile.Ways.At(i)
		if _, exists := seen[way.Id()]; exists || way.Id() <= 0 || way.Nodes.Len() < 2 {
			continue
		}
		on, err := way.DistanceFrom(pos)
		if err != nil || on.Distance >= maps.MatchDistance(location, way.Width(), 2) {
			continue
		}
		seen[way.Id()] = struct{}{}
		axis := on.LineStart.VectorTo(on.LineEnd)
		along := math.Cos(d.heading*ms.TO_RADIANS - axis.Bearing())
		if along < 0 && way.OneWay() || math.Abs(along) < math.Cos(displayCrossingDeg*ms.TO_RADIANS) {
			continue
		}
		road := CurrentWay{Way: way, OnWay: maps.OnWayResult{IsForward: along >= 0}}
		roads = append(roads, displayRoad{limit: road.EffectiveMaxSpeed(), distance: on.Distance,
			fits: math.Abs(along) >= math.Cos(displayAlongDeg*ms.TO_RADIANS) &&
				on.Distance < maps.MatchDistance(location, way.Width(), way.DistanceMultiplier())})
	}
	return roads
}

func (d *displayMatcher) match(tile *maps.Offline, location log.GpsLocationData, fixMono uint64) DisplayLimit {
	if location.Speed() >= displayHeadingMps || !d.hasHeading {
		d.heading, d.hasHeading = float64(location.BearingDeg()), true
	}
	roads := d.roads(tile, location)
	limit, known := d.limitOf(roads, fixMono)
	if !known || !possibleLimit(limit) {
		return DisplayLimit{Status: custom.MapdOut_DisplayLimitStatus_unknown, OtherRoad: d.onOtherRoad(roads)}
	}
	if limit == 0 {
		return DisplayLimit{Status: custom.MapdOut_DisplayLimitStatus_noLimit}
	}
	d.limit, d.limitAt = limit, fixMono
	return DisplayLimit{Status: custom.MapdOut_DisplayLimitStatus_limit, Mps: float32(limit)}
}

func (d *displayMatcher) limitOf(roads []displayRoad, fixMono uint64) (limit float64, known bool) {
	if len(roads) == 0 {
		return 0, false
	}
	same, fits := true, false
	for _, road := range roads {
		same = same && sameLimit(road.limit, roads[0].limit)
		fits = fits || road.fits
	}
	if same {
		return roads[0].limit, fits
	}
	if d.limit <= 0 || fixMono < d.limitAt || fixMono-d.limitAt > displayStayNs {
		return 0, false
	}
	own, other := float32(math.MaxFloat32), float32(math.MaxFloat32)
	for _, road := range roads {
		if !sameLimit(road.limit, d.limit) {
			other = min(other, road.distance)
		} else if road.fits {
			own = min(own, road.distance)
		}
	}
	return d.limit, own < math.MaxFloat32 && other-own >= displayNearerM
}

// onOtherRoad: on the truck's drives the last number never came back after this.
func (d *displayMatcher) onOtherRoad(roads []displayRoad) bool {
	for _, road := range roads {
		if sameLimit(road.limit, d.limit) || !possibleLimit(road.limit) {
			return false
		}
	}
	return d.limit > 0 && len(roads) > 0
}

func possibleLimit(mps float64) bool { return mps >= 0 && mps <= displayMostMps } // false for NaN

func sameLimit(a, b float64) bool { return math.Abs(a-b) < displaySameMps }
