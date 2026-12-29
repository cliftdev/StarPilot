package main

import (
	"bytes"
	"log/slog"
	"math"
	"strings"
	"testing"
	"time"

	"pfeifer.dev/mapd/cereal"
	"pfeifer.dev/mapd/cereal/custom"
	"pfeifer.dev/mapd/cereal/log"
	"pfeifer.dev/mapd/maps"
	m "pfeifer.dev/mapd/math"
	ms "pfeifer.dev/mapd/settings"
)

const (
	noAnswer = custom.MapdOut_DisplayLimitStatus_unknown
	noLimit  = custom.MapdOut_DisplayLimitStatus_noLimit
	hasLimit = custom.MapdOut_DisplayLimitStatus_limit
)

// road is a straight two-lane road through the fix (or meters to its right), at an angle to north.
func road(id int64, speed, angle, meters float64, oneWay bool) syntheticWay {
	lat, lon := 35.15, -97.9+meters/91_000
	north, east := math.Cos(angle*math.Pi/180)*0.02, math.Sin(angle*math.Pi/180)*0.02/math.Cos(35.15*math.Pi/180)
	return syntheticWay{id, speed, lat - north, lon - east, lat + north, lon + east, oneWay, 2}
}

// truck drives north; every call is one fix, 100 ms after the last one.
type truck struct {
	t    *testing.T
	s    State
	mono uint64
	boot uint64
}

func newTruck(t *testing.T, forDisplay bool) *truck {
	d := &truck{t: t, mono: 10_000_000_000, s: State{ShadowOnly: true, ForDisplay: forDisplay, ProducerSession: 7}}
	d.s.Init()
	d.s.ProducerSession = 7
	d.s.bootNow = func() uint64 { return d.boot }
	return d
}

func (d *truck) sample(heading, speed float32) cereal.GpsSample {
	sample := syntheticSample(d.t, cereal.GpsSourceExternal, d.mono, 1, false, true)
	sample.Location.SetBearingDeg(heading)
	sample.Location.SetSpeed(speed)
	return sample
}

func (d *truck) fix(heading, speed float32, ways ...syntheticWay) (log.Event, custom.MapdOut) {
	d.mono += 100_000_000
	d.boot = d.mono + 50_000_000
	d.s.Data = packedRoadTile(d.t, ways)
	d.s.ProcessGps(d.sample(heading, speed), true, nil, time.Unix(0, int64(d.mono)))
	return decodedOutput(d.t, &d.s)
}

func (d *truck) expect(what string, status custom.MapdOut_DisplayLimitStatus, mps float32) {
	d.t.Helper()
	_, out := decodedOutput(d.t, &d.s)
	if out.DisplayLimitStatus() != status || out.DisplayLimit() != mps {
		d.t.Fatalf("%s: %v %v, expected %v %v", what, out.DisplayLimitStatus(), out.DisplayLimit(), status, mps)
	}
}

func TestDisplayLeavesOutCrossingRoads(t *testing.T) {
	own := road(1, 20, 0, 0, false)
	for _, tc := range []struct {
		name    string
		heading float32
		ways    []syntheticWay
		status  custom.MapdOut_DisplayLimitStatus
		mps     float32
	}{
		{"alone", 0, []syntheticWay{own}, hasLimit, 20},
		{"southbound on it", 180, []syntheticWay{own}, hasLimit, 20},
		{"a two-way road across", 0, []syntheticWay{own, road(2, 11, 90, 0, false)}, hasLimit, 20},
		{"two of them", 0, []syntheticWay{own, road(2, 11, 90, 0, false), road(3, 15, 60, 5, false)}, hasLimit, 20},
		{"a junction at an angle still counts", 0, []syntheticWay{own, road(2, 11, 40, 0, false)}, noAnswer, 0},
		{"a parallel road with another limit", 0, []syntheticWay{own, road(2, 11, 0, 10, false)}, noAnswer, 0},
		{"turning off it", 20, []syntheticWay{own}, noAnswer, 0},
		{"turned off it, onto a driveway", 80, []syntheticWay{own}, noAnswer, 0},
		{"only across", 0, []syntheticWay{road(2, 11, 90, 0, false)}, noAnswer, 0},
		{"too far for a match", 0, []syntheticWay{road(1, 20, 0, 18, false)}, noAnswer, 0},
		{"the wrong way of a one-way road", 180, []syntheticWay{road(1, 20, 0, 0, true)}, noAnswer, 0},
		{"no limit on the map", 0, []syntheticWay{road(1, 0, 0, 0, false), road(2, 11, 90, 0, false)}, noLimit, 0},
		{"nothing near", 0, nil, noAnswer, 0},
	} {
		t.Run(tc.name, func(t *testing.T) {
			d := newTruck(t, true)
			d.fix(tc.heading, 20, tc.ways...)
			d.expect(tc.name, tc.status, tc.mps)
		})
	}
}

func TestDisplayKeepsTheLastHeadingWhileSlow(t *testing.T) {
	own, across := road(1, 20, 0, 0, false), road(2, 11, 90, 0, false)
	d := newTruck(t, true)
	d.fix(0, 10, own, across)
	for range 30 {
		d.fix(90, 0.5, own, across) // standing at the junction, the GPS heading wanders
		d.expect("standing", hasLimit, 20)
	}
	d.fix(90, 5, own, across)
	d.expect("turned", hasLimit, 11)
}

// The strict answer is what drives speed controls on other cars, and what names the road.
func TestDisplayChangesNothingElse(t *testing.T) {
	own := road(1, 20, 0, 0, false)
	for name, ways := range map[string][]syntheticWay{
		"match": {own}, "crossing": {own, road(2, 11, 90, 0, false)}, "same limit": {own, road(2, 20, 0, 10, false)},
		"other limit": {own, road(2, 11, 0, 10, false)}, "no limit": {road(1, 0, 0, 0, false)}, "nothing": nil,
	} {
		plain, willing := newTruck(t, false), newTruck(t, true)
		for range 3 {
			_, a := plain.fix(0, 20, ways...)
			_, b := willing.fix(0, 20, ways...)
			if a.DisplayLimitStatus() != custom.MapdOut_DisplayLimitStatus_notComputed || a.DisplayLimit() != 0 {
				t.Fatalf("%s: answered without the flag", name)
			}
			if b.DisplayLimitStatus() == custom.MapdOut_DisplayLimitStatus_notComputed {
				t.Fatalf("%s: the flag did nothing", name)
			}
			willing.s.Display = DisplayLimit{}
			x, y := messageBytes(t, &plain.s), messageBytes(t, &willing.s)
			if !bytes.Equal(x, y) {
				t.Fatalf("%s: the willing answer changed another field", name)
			}
		}
	}
}

func messageBytes(t *testing.T, s *State) []byte {
	t.Helper()
	msg, err := s.BuildMessage()
	if err != nil {
		t.Fatal(err)
	}
	data, err := msg.Marshal()
	if err != nil {
		t.Fatal(err)
	}
	return data
}

func TestDisplayAnswerNeverOutlivesItsFix(t *testing.T) {
	own := road(1, 20, 0, 0, false)
	d := newTruck(t, true)
	d.fix(0, 20, own)
	d.expect("driving", hasLimit, 20)
	d.boot += 2_000_000_000 // the same fix, too old by now
	d.s.ProcessGps(func() cereal.GpsSample { x := d.sample(0, 20); x.NewFix = false; return x }(), true, nil, time.Unix(0, 0))
	d.expect("old fix", noAnswer, 0)
	d.fix(0, 20, own)
	d.expect("again", hasLimit, 20)
	d.s.ProcessGps(cereal.GpsSample{}, false, nil, time.Unix(0, 0))
	d.expect("no GPS", noAnswer, 0)
	d.fix(0, 20, own)
	d.s.Data = maps.Offline{}
	d.mono += 100_000_000
	d.s.ProcessGps(d.sample(0, 20), true, func(m.Position) (maps.Offline, error) { return maps.Offline{}, nil }, time.Unix(100, 0))
	d.expect("off the map", noAnswer, 0)
}

func TestDisplayFlag(t *testing.T) {
	for _, tc := range []struct {
		args []string
		want bool
	}{{[]string{"--offline-root", "/x"}, false}, {[]string{"--offline-root", "/x", "--display-limit"}, true}} {
		rest, got := displayFlag(tc.args)
		if got != tc.want || len(rest) != 2 || rest[0] != "--offline-root" || rest[1] != "/x" {
			t.Fatalf("%v: %v %v", tc.args, rest, got)
		}
	}
	rest, _ := displayFlag([]string{"--offline-root", t.TempDir(), "--anything"})
	if _, _, err := shadowRoot(rest); err == nil {
		t.Fatal("an unknown argument passed")
	}
}

func TestDisplaySameLimitOnEveryRoad(t *testing.T) {
	own := road(1, 20, 0, 0, false)
	for _, tc := range []struct {
		name   string
		ways   []syntheticWay
		status custom.MapdOut_DisplayLimitStatus
		mps    float32
	}{
		{"both sides of a divided road", []syntheticWay{own, road(2, 20, 0, 10, false)}, hasLimit, 20},
		{"three, and one across", []syntheticWay{own, road(2, 20, 5, 4, false), road(3, 20, 30, 8, false), road(4, 11, 80, 0, false)}, hasLimit, 20},
		{"none has one", []syntheticWay{road(1, 0, 0, 0, false), road(2, 0, 0, 10, false)}, noLimit, 0},
		{"one has none", []syntheticWay{own, road(2, 0, 0, 10, false)}, noAnswer, 0},
		{"5 mph apart", []syntheticWay{own, road(2, 22.2, 0, 10, false)}, noAnswer, 0},
		{"none runs along", []syntheticWay{road(1, 20, 25, 0, false), road(2, 20, -25, 0, false)}, noAnswer, 0},
		{"none close enough", []syntheticWay{road(1, 20, 0, 18, false), road(2, 20, 0, -18, false)}, noAnswer, 0},
	} {
		t.Run(tc.name, func(t *testing.T) {
			d := newTruck(t, true)
			event, out := d.fix(0, 20, tc.ways...)
			d.expect(tc.name, tc.status, tc.mps)
			if event.Valid() || out.WayId() != 0 || out.SpeedLimit() != 0 {
				t.Fatal("the road must stay unknown")
			}
		})
	}
}

func TestDisplayStaysWithItsNumber(t *testing.T) {
	own := road(1, 20, 0, 0, false)
	beside := func(meters float64) syntheticWay { return road(2, 11, 0, meters, false) }
	d := newTruck(t, true)
	d.fix(0, 20, own, beside(10))
	d.expect("never sure yet", noAnswer, 0)
	d.fix(0, 20, own)
	for range 600 {
		d.fix(0, 20, own, beside(10))
		d.expect("a minute beside another road", hasLimit, 20)
	}
	d.fix(0, 20, road(1, 20, 0, 0, false), beside(2))
	d.expect("too close to tell", noAnswer, 0)
	d.fix(0, 20, own, beside(10))
	d.expect("clear again within a second", hasLimit, 20)
	d.fix(0, 20, road(1, 20, 0, 10, false), beside(0))
	d.expect("nearer to the other road", noAnswer, 0)
	for range 11 {
		d.fix(0, 20, road(1, 20, 0, 5, false), beside(4))
	}
	d.fix(0, 20, own, beside(10))
	d.expect("a second without it", noAnswer, 0)
	d.fix(0, 20, beside(0))
	d.expect("the other road alone", hasLimit, 11)
	d.fix(0, 20, own, beside(10))
	d.expect("its number is the last one now", noAnswer, 0)
}

func TestDisplayStayNeedsTheHeadingAndTheSameSource(t *testing.T) {
	own, beside := road(1, 20, 0, 0, false), road(2, 11, 0, 10, false)
	d := newTruck(t, true)
	d.fix(0, 20, own)
	d.fix(20, 20, own, beside)
	d.expect("turning off", noAnswer, 0)
	d.fix(0, 20, own, beside)
	d.expect("back", hasLimit, 20)
	d.mono += 100_000_000
	d.boot = d.mono + 50_000_000
	sample := d.sample(0, 20)
	sample.SourceChanged = true
	tile := packedRoadTile(t, []syntheticWay{own, beside})
	d.s.ProcessGps(sample, true, func(m.Position) (maps.Offline, error) { return tile, nil }, time.Unix(0, 0))
	d.expect("another GPS", noAnswer, 0)
}

// An error in the willing answer costs only the willing answer: the strict one is in the same message and in all that follow.
func TestDisplayErrorKeepsTheStrictAnswer(t *testing.T) {
	defer func(f func(*displayMatcher, *maps.Offline, log.GpsLocationData, uint64) DisplayLimit) {
		displayMatch = f
	}(displayMatch)
	calls, logged := 0, bytes.Buffer{}
	defer slog.SetDefault(slog.Default())
	slog.SetDefault(slog.New(slog.NewTextHandler(&logged, nil)))
	own := road(1, 20, 0, 0, false)
	plain, d := newTruck(t, false), newTruck(t, true)
	plain.fix(0, 20, own)
	d.fix(0, 20, own)
	d.expect("before", hasLimit, 20)
	displayMatch = func(d *displayMatcher, _ *maps.Offline, _ log.GpsLocationData, _ uint64) DisplayLimit {
		calls++
		d.limit = 99
		var none []displayRoad
		return DisplayLimit{Mps: float32(none[calls].limit)}
	}
	for range 5 {
		_, strict := plain.fix(0, 20, own)
		_, out := d.fix(0, 20, own)
		if out.RoadStatus() != custom.MapdOut_SampleStatus_matchedLimit || out.SpeedLimit() != 20 || out.WayId() != strict.WayId() {
			t.Fatalf("the strict answer is gone: %v %v", out.RoadStatus(), out.SpeedLimit())
		}
		d.expect("after", custom.MapdOut_DisplayLimitStatus_notComputed, 0)
		if x, y := messageBytes(t, &plain.s), messageBytes(t, &d.s); !bytes.Equal(x, y) {
			t.Fatal("not the message of a program without the flag")
		}
	}
	if calls != 1 || strings.Count(logged.String(), "\n") != 1 || !strings.Contains(logged.String(), "display limit failed") {
		t.Fatalf("%d calls, log: %s", calls, logged.String())
	}
}

func TestDisplayLeavesOutWhatCannotBeALimit(t *testing.T) {
	kph, mph := ms.KPH_TO_MS, ms.MPH_TO_MS
	for _, limit := range []float64{160 * kph, 85 * mph, 200 * kph, 125 * mph} {
		d := newTruck(t, true)
		d.fix(0, 20, road(1, limit, 0, 0, false))
		d.expect("the highest there are", hasLimit, float32(limit))
	}
	for _, limit := range []float64{126 * mph, 351 * mph, 900 * mph, 5050 * mph} {
		plain, d := newTruck(t, false), newTruck(t, true)
		_, strict := plain.fix(0, 20, road(1, limit, 0, 0, false))
		_, out := d.fix(0, 20, road(1, limit, 0, 0, false))
		d.expect("not a limit", noAnswer, 0)
		if out.RoadStatus() != strict.RoadStatus() || out.SpeedLimit() != strict.SpeedLimit() {
			t.Fatalf("%v: the strict answer changed", limit)
		}
		d.fix(0, 20, road(2, 20, 0, 0, false))
		_, out = d.fix(0, 20, road(1, limit, 0, 0, false))
		if d.expect("after a real one", noAnswer, 0); out.DisplayOtherRoad() {
			t.Fatalf("%v: a typing error is not another road", limit)
		}
	}
}

func TestDisplaySaysWhenTheLastLimitIsNotAroundAnyMore(t *testing.T) {
	old, a, b := road(1, 20, 0, 0, false), road(2, 11, 0, 0, false), road(3, 15, 0, 10, false)
	for _, tc := range []struct {
		name  string
		ways  []syntheticWay
		other bool
	}{
		{"two other roads", []syntheticWay{a, b}, true},
		{"an other one and one without a limit", []syntheticWay{a, road(4, 0, 0, 10, false)}, true},
		{"the old road is still near", []syntheticWay{a, b, road(1, 20, 0, 10, false)}, false},
		{"another road with the old limit", []syntheticWay{a, b, road(5, 20, 0, 10, false)}, false},
		{"the old road crosses", []syntheticWay{a, b, road(1, 20, 90, 0, false)}, true},
		{"no road near", nil, false},
		{"only crossing roads", []syntheticWay{road(2, 11, 90, 0, false)}, false},
	} {
		d := newTruck(t, true)
		if _, out := d.fix(0, 20, tc.ways...); out.DisplayOtherRoad() {
			t.Fatalf("%s: there is no last limit yet", tc.name)
		}
		d.fix(0, 20, old)
		d.mono += 2_000_000_000
		_, out := d.fix(0, 20, tc.ways...)
		d.expect(tc.name, noAnswer, 0)
		if out.DisplayOtherRoad() != tc.other {
			t.Fatalf("%s: %v", tc.name, out.DisplayOtherRoad())
		}
		if _, out = d.fix(0, 20, old); out.DisplayOtherRoad() {
			t.Fatalf("%s: still said with an answer", tc.name)
		}
	}
}
