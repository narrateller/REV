"""Optional dosing and flow-priority inputs for the hydraulic tail."""

from bisect import bisect_right
from dataclasses import dataclass
from itertools import pairwise
from math import prod


DEFAULT_TAIL_ORDER = ("main", "gate", "pre")
TAIL_BRANCH = {"eject": "main", "return": "main", "gate_close": "gate", "pre_up": "pre"}
SEQUENCE_SOURCE = "T-0.4e, круг 2"


@dataclass(frozen=True)
class Prechamber:
    area_mm2: float
    window_z_mm: float
    window_start_x_mm: float
    park_z_mm: float
    freeboard_mm: float
    inlet_top_z_mm: float
    punch_top_z_mm: float
    start_after: str
    cam_stroke_mm: float

    @classmethod
    def from_params(cls, params, option):
        cfg = params["cycle_model"]["mechanics"]
        width_mm, window_z_mm = params["chamber"]["section_mm"]
        window_mm = (width_mm, cfg["feed_length_mm"])
        if sorted(window_mm) != sorted(params["precompaction"]["section_mm"]):
            raise ValueError("rectangular_prechamber_section_must_match_window")
        park_z_mm = window_z_mm + cfg["shoe_travel_mm"]
        if abs(option["shoe_park_z_mm"] - park_z_mm) > 1e-6:
            raise ValueError("shoe_park_z_mm_disagrees_with_shoe_travel")
        geometry = cls(prod(window_mm), window_z_mm, params["chamber"]["approach_stroke_mm"],
                       park_z_mm, option["freeboard_mm"], option["feed_inlet_top_z_mm"],
                       option["punch_top_z_mm"], option.get("feed_start_after", "shoe_clears_inlet"),
                       cfg["cam_stroke_mm"])
        if geometry.capacity_L(park_z_mm, False) <= 0:
            raise ValueError("nonpositive_usable_prechamber_capacity")
        if geometry.punch_top_z_mm > window_z_mm:
            raise ValueError("punch_sweep_above_window")
        if not window_z_mm < geometry.inlet_top_z_mm <= park_z_mm:
            raise ValueError("shoe_below_feed_inlet_or_invalid_opening")
        return geometry

    def capacity_L(self, shoe_z_mm, window_clear):
        floor_z_mm = 0. if window_clear else self.window_z_mm
        return max(0., shoe_z_mm - floor_z_mm - self.freeboard_mm) * self.area_mm2 / 1e6

    @staticmethod
    def reached_s(points, travel_mm):
        # Claim the signal at the first completed step that reached the
        # threshold. Delivery during a step uses its starting capacity.
        for time_s, position_mm in points:
            if position_mm + 1e-7 >= travel_mm:
                return time_s
        raise RuntimeError("feed_overlap_position_not_reached")

    def schedule(self, motion_steps, tail_end_s, main_travel_mm, dose_kg, bulk_kg_m3, feed_s):
        shoe = motion_steps["pre_up"]
        lift = [(shoe[0][0], 0.), *((start + step, x) for start, step, *_, x in shoe)]
        times = [time_s for time_s, _ in lift]
        retract = [(start + step, x) for start, step, *_, x in motion_steps["return"]]
        window_clear_s = self.reached_s(retract, main_travel_mm - self.window_start_x_mm)
        inlet_clear_s = self.reached_s(lift, self.inlet_top_z_mm - self.window_z_mm + self.cam_stroke_mm)
        release_s = {"shoe_clears_inlet": inlet_clear_s, "pre_up": times[-1],
                     "return_window_clear": window_clear_s}[self.start_after]
        if release_s < inlet_clear_s - 1e-9:
            raise RuntimeError("feed_starts_with_shoe_below_inlet")
        dose_L = dose_kg * 1000 / bulk_kg_m3
        if dose_L > self.capacity_L(self.park_z_mm, True) + 1e-9:
            raise RuntimeError("loose_dose_exceeds_capacity_with_window_clear")
        rate_L_s = dose_L / feed_s
        stop_s = max(tail_end_s, release_s) + feed_s
        edges = sorted({release_s, stop_s, *(t for t in times if t > release_s),
                        *(t for t in (window_clear_s,) if t > release_s)})
        feed_start_s = None
        delivered_L = before_clear_L = 0.
        for start_s, end_s in pairwise(edges):
            index = bisect_right(times, start_s) - 1
            lift_mm = max(0., lift[index][1] - self.cam_stroke_mm)
            shoe_z_mm = self.window_z_mm + lift_mm
            window_clear = start_s >= window_clear_s
            capacity_L = self.capacity_L(shoe_z_mm, window_clear)
            volume_L = min((end_s - start_s) * rate_L_s, capacity_L - delivered_L, dose_L - delivered_L)
            if volume_L <= 0.:
                continue
            if feed_start_s is None:
                feed_start_s = start_s
            delivered_L += volume_L
            if not window_clear:
                before_clear_L += volume_L
            if delivered_L >= dose_L - 1e-9:
                feed_end_s = start_s + volume_L / rate_L_s
                return dict(feed_start_s=feed_start_s, feed_end_s=feed_end_s, inlet_clear_s=inlet_clear_s,
                            window_clear_s=window_clear_s, shoe_park_s=times[-1],
                            precompaction_ready_s=max(feed_end_s, tail_end_s),
                            feed_pause_s=max(0., feed_end_s - feed_start_s - feed_s),
                            window_plane_z_mm=self.window_z_mm, window_area_mm2=self.area_mm2,
                            shoe_park_z_mm=self.park_z_mm, feed_inlet_top_z_mm=self.inlet_top_z_mm,
                            feed_rate_L_s=rate_L_s, loose_dose_L=dose_L,
                            prechamber_capacity_L=self.area_mm2 * (self.park_z_mm - self.window_z_mm) / 1e6,
                            usable_prechamber_capacity_L=self.capacity_L(self.park_z_mm, False),
                            fed_before_window_clear_L=before_clear_L, fed_after_window_clear_L=dose_L - before_clear_L)
        raise RuntimeError("feed_overlap_could_not_deliver_dose")
