"""Independent calibrated left/right Quest controller mappings."""
import math

# Per-hand order: gripper, elbow, shoulder roll, shoulder pitch.
REST = {"left": (330, 317, 317, 330), "right": (300, 320, 330, 320)}
END = {"left": (270, 100, 100, 100), "right": (360, 520, 530, 420)}
CHANNELS = {"left": (0, 1, 2, 3), "right": (7, 6, 5, 4)}


def clamp(value, low, high):
    return max(low, min(high, value))


def vector(value, length):
    if not isinstance(value, list) or len(value) != length:
        raise ValueError("Invalid controller vector")
    values = [float(v) for v in value]
    if not all(math.isfinite(v) for v in values):
        raise ValueError("Nonfinite controller vector")
    return values


def quaternion(value):
    q = vector(value, 4)
    length = math.sqrt(sum(v*v for v in q))
    if length < 0.5:
        raise ValueError("Invalid controller quaternion")
    return [v/length for v in q]


def elevation(q):
    x, y, z, w = q
    return math.asin(clamp(2*(w*x-y*z), -1, 1))


class HandControl:
    def __init__(self, side):
        self.side = side
        self.origin = None
        self.pitch = self.yaw = 0.0
        self.targets = REST[side]

    def update(self, hand, head_orientation):
        if not hand or not hand.get("tracked"):
            return None, "HOLD: no tracking"
        trigger, grip = float(hand.get("trigger", 0)), float(hand.get("grip", 0))
        if not math.isfinite(trigger) or not math.isfinite(grip):
            raise ValueError("Invalid button value")
        if trigger < 0.65:
            return None, "HOLD: trigger released"
        p = vector(hand.get("position"), 3)
        q = quaternion(hand.get("orientation"))
        if self.origin is None:
            x, y, z, w = quaternion(head_orientation)
            self.yaw = math.atan2(2*(w*y+x*z), 1-2*(x*x+y*y))
            self.origin = p
            self.pitch = elevation(q)
        dx, _, dz = (p[i]-self.origin[i] for i in range(3))
        forward = -math.sin(self.yaw)*dx-math.cos(self.yaw)*dz
        toward_right = math.cos(self.yaw)*dx-math.sin(self.yaw)*dz
        outward = toward_right if self.side == "right" else -toward_right
        amounts = (
            clamp(grip, 0, 1),
            clamp((elevation(q)-self.pitch)/math.radians(70), 0, 1),
            clamp(outward/0.30, 0, 1),
            clamp(forward/0.40, 0, 1),
        )
        self.targets = tuple(round(clamp(start+(end-start)*amount,
                                         min(start, end), max(start, end)))
                             for start, end, amount in
                             zip(REST[self.side], END[self.side], amounts))
        return self.targets, "ACTIVE"


class ArmControl:
    def __init__(self):
        self.reset()

    def reset(self):
        self.hands = {side: HandControl(side) for side in ("left", "right")}

    @property
    def targets(self):
        return {side: hand.targets for side, hand in self.hands.items()}

    def update(self, data):
        lines, modes = [], []
        head = data.get("headOrientation", [0, 0, 0, 1])
        for side, prefix in (("left", "L"), ("right", "R")):
            hand = next((h for h in data.get("hands", [])
                         if h.get("hand") == side), None)
            values, mode = self.hands[side].update(hand, head)
            lines.append(prefix+" "+" ".join(map(str, values))
                         if values is not None else "H"+prefix)
            modes.append(side.upper()+" "+mode)
        return "\n".join(lines)+"\n", " | ".join(modes)
