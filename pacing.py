"""KickFrame Noob — playback in step with the monitor.

Each time the screen refreshes, Cadence says which frame to show next. It moves by exactly the
right amount per refresh (one frame per refresh for 60 fps on a 60 Hz screen; 3-2-3-2 refreshes per
frame for 24 fps), so frames never double up or get skipped by chance. It follows the playback clock
(the sound's, when there's sound) only gently: small wobbles in that clock are ignored, a real drift
is eased out, and a big jump (a stall, the sound starting late) is taken at once."""
import math

DEAD = 0.35    # frames of steady difference from the clock that are left alone
EASE = 0.1     # how much of a bigger difference is taken out per refresh
JUMP = 2.5     # frames off: give up easing and jump to the clock


class Cadence:
    def __init__(self):
        self.start()

    def start(self):
        self.pos = None     # where playback is, in frames since the start (the shown frame is floor(pos))
        self.last = None    # time of the last refresh
        self.dt = None      # the screen's refresh interval, measured (smoothed)
        self.err = 0.0      # the difference from the clock, smoothed

    def refresh_interval(self):
        return self.dt

    def step(self, now, clock_frames, fps):
        """now: seconds (any steady clock); clock_frames: frames played by the clock (float);
        fps: frames per second of playback (clip rate x preview speed). Returns the frame count to show."""
        if self.last is not None:
            d = min(max(now - self.last, 0.002), 0.1)
            self.dt = d if self.dt is None else self.dt * 0.95 + d * 0.05
        self.last = now
        if self.pos is None or self.dt is None:
            self.pos = math.floor(clock_frames) + 0.5  # in the middle of a frame: away from the edges
            return math.floor(self.pos)
        self.pos += self.dt * fps
        off = clock_frames + 0.5 - self.pos
        if abs(off) > JUMP:
            self.pos, self.err = math.floor(clock_frames) + 0.5, 0.0
        else:
            self.err = self.err * 0.9 + off * 0.1
            if abs(self.err) > DEAD:
                self.pos += self.err * EASE
        return math.floor(self.pos)
