from __future__ import annotations

import json
import math
import random
from pathlib import Path

from PyQt6.QtCore import QPoint, QPointF, QRect, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QGuiApplication, QImage, QPainter, QRegion
from PyQt6.QtWidgets import QMenu, QWidget
from kitt.core.i18n import t

ANIMS = ("idle", "drive", "turbo", "ram", "hit", "win", "sleep")
LOOPS = frozenset({"idle", "drive", "sleep", "talk", "low_power", "reverse"})
MOVING = {"turbo": 4.4, "super_pursuit": 5.2, "overdrive": 5.2, "drift": 1.8, "burnout": 0.4}
FLOURISHES = (
    "scan", "engine_rev", "burnout", "drift", "jump_land", "lifted", "nano_repair", "stealth",
    "taunt", "glitch", "exosuit",
)
PET_MODES = ("ikisi", "persona", "kitt", "karr")
FIGHT_RATES = {"kapali": 0.0, "az": 0.5, "normal": 1.0, "sik": 2.5}
PET_SCALES = (0.5, 1.0, 2.0)
SPRITES_PATH = Path(__file__).resolve().parents[2] / "assets" / "pet" / "sprites.json"
GRIP_PATH = (
    (0, 0, 111, 68, 17, 68), (4, 2, 112, 72, 18, 70), (10, 5, 113, 78, 22, 75), (18, 8, 114, 89, 27, 82),
    (27, 10, 115, 99, 32, 87), (34, 12, 116, 110, 39, 92, 158, 110), (35, 12, 116, 110, 43, 94, 158, 110),
    (32, 11, 115, 103, 48, 92, 148, 103), (27, 9, 114, 96, 51, 89, 135, 94), (21, 6, 112, 89, 52, 84, 120, 85),
    (15, 4, 110, 81, 48, 79, 105, 77), (9, 2, 107, 72, 43, 72, 91, 68), (5, 0, 104, 63, 38, 63, 78, 58),
    (2, -2, 100, 52, 30, 52, 65, 47), (0, -4, 95, 42, 24, 42, 59, 37), (0, -5, 91, 34, 20, 34, 55, 29),
    (1, -5, 91, 32, 20, 32, 55, 27), (4, -3, 96, 34, 25, 34, 61, 29), (8, 3, 107, 38, 43, 38, 79, 33),
    (12, 8, 115, 42, 68, 42, 103, 37), (16, 11, 116, 44, 84, 46, 126, 41), (19, 13, 116, 51, 88, 52),
    (21, 13, 115, 60, 84, 60), (19, 10, 114, 68, 74, 68), (15, 7, 113, 73, 60, 72), (10, 4, 112, 76, 43, 75),
    (5, 1, 111, 73, 27, 73), (0, 0, 111, 68, 17, 68),
)
THROW_RELEASE = 20
THROW_FLIGHT = 1.16
THROW_LOAD = 94.0
THROW_DIST = 330.0


def ease(u: float) -> float:
    u = min(max(u, 0.0), 1.0)
    return u * u * (3.0 - 2.0 * u)


def mix(a: float, b: float, u: float) -> float:
    return a + (b - a) * u


def load_sprites(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    w, h = int(data["frameW"]), int(data["frameH"])
    for name in ("kitt", "karr"):
        car = data["cars"][name]
        keys = set(car["palette"])
        missing = [a for a in ANIMS if a not in car["anims"]]
        if missing:
            raise ValueError(f"{name} eksik animasyon {missing}")
        for anim, frames in car["anims"].items():
            if not frames:
                raise ValueError(f"{name}.{anim} boş")
            if float(data["fps"].get(anim, 0)) <= 0:
                raise ValueError(f"fps.{anim} geçersiz")
            for i, frame in enumerate(frames):
                if len(frame) != h or any(len(row) != w for row in frame):
                    raise ValueError(f"{name}.{anim}[{i}] {w}x{h} değil")
                bad = {c for row in frame for c in row} - keys - {"."}
                if bad:
                    raise ValueError(f"{name}.{anim}[{i}] paletsiz renk {sorted(bad)}")
    return data


class Car:
    def __init__(self, name: str, x: float, direction: int, anims: set[str]) -> None:
        self.name = name
        self.x = x
        self.dir = direction
        self.anims = anims
        self.anim = "idle"
        self.t = 0.0
        self.target: float | None = None
        self.wait = 0.0
        self.hop = -1.0
        self.knock = 0.0
        self.held = False
        self.y = 0.0
        self.rot = 0.0
        self.lock: int | None = None

    def has(self, anim: str) -> bool:
        return anim in self.anims

    def play(self, anim: str) -> None:
        self.lock = None
        if self.anim != anim:
            self.anim = anim
            self.t = 0.0


class PetBrain:
    HOP_PX = 12.0
    HOP_S = 0.9
    STANDOFF = 50.0
    FINALE_S = 1.6
    THROW_CHANCE = 0.6

    def __init__(
        self,
        fps: dict,
        counts: dict,
        width: float,
        rng: random.Random | None = None,
        frame_w: int = 64,
        body_w: float | None = None,
    ) -> None:
        self.fps = {k: float(v) for k, v in fps.items()}
        self.counts = {car: dict(c) for car, c in counts.items()} if "kitt" in counts else {"kitt": dict(counts), "karr": dict(counts)}
        self.rng = rng or random.Random()
        self.fw = float(frame_w)
        self.unit = self.fw / 64.0
        self.base_speed = 38.0 * self.unit
        self.drive_speed = self.base_speed
        self.active = {"kitt", "karr"}
        self.fight_rate = 1.0
        self.gap = (body_w if body_w is not None else self.fw * 0.84) + 2.0
        self.width = max(width, self.fw * 4)
        self.cars = {
            "kitt": Car("kitt", self.width * 0.25, 1, set(self.counts["kitt"])),
            "karr": Car("karr", self.width * 0.70, -1, set(self.counts["karr"])),
        }
        self.sleeping = False
        self.talker: str | None = None
        self.fight: dict | None = None
        self.fight_in = self.rng.uniform(35.0, 80.0)
        for car in self.cars.values():
            if car.has("startup"):
                car.play("startup")

    def duration(self, car: Car, anim: str | None = None) -> float:
        anim = anim or car.anim
        return self.counts[car.name][anim] / self.fps[anim]

    def finished(self, car: Car) -> bool:
        return car.anim not in LOOPS and car.t >= self.duration(car)

    def busy(self, car: Car) -> bool:
        return car.anim not in LOOPS and not self.finished(car)

    def frame(self, car: Car) -> int:
        n = self.counts[car.name][car.anim]
        if car.lock is not None:
            return min(max(car.lock, 0), n - 1)
        i = int(car.t * self.fps[car.anim])
        return i % n if car.anim in LOOPS else min(i, n - 1)

    def set_width(self, width: float) -> None:
        self.width = max(width, self.fw * 4)
        for car in self.cars.values():
            car.x = self._clamp(car.x)

    def configure(self, active: set[str], speed: float = 1.0, fight_rate: float = 1.0) -> None:
        self.active = {n for n in active if n in self.cars} or {"kitt"}
        self.drive_speed = self.base_speed * max(0.25, min(speed, 3.0))
        self.fight_rate = max(0.0, fight_rate)
        if len(self.active) < 2 or self.fight_rate <= 0.0:
            if self.fight is not None:
                for car in self.cars.values():
                    car.play("idle")
                    car.hop = -1.0
            self.fight = None

    def visible(self) -> list[Car]:
        return [c for n, c in self.cars.items() if n in self.active]

    def set_sleeping(self, on: bool) -> None:
        self.sleeping = on
        if on:
            self.fight = None

    def set_talker(self, name: str | None) -> None:
        self.talker = name

    def _pick(self, car: Car, *options: str) -> str:
        for anim in options:
            if car.has(anim):
                return anim
        return options[-1]

    def turbo(self) -> None:
        if self.sleeping or self.fight is not None:
            return
        for car in self.visible():
            car.target = None
            car.play(self._pick(car, "super_pursuit" if car.name == "kitt" else "overdrive", "turbo"))

    def start_fight(self, forced: bool = False) -> None:
        if self.sleeping or self.fight is not None or len(self.active) < 2 or (self.fight_rate <= 0.0 and not forced):
            return
        rounds = [self.rng.choice(("kitt", "karr")) for _ in range(self.rng.randint(3, 5))]
        winner = self.rng.choice(("kitt", "karr"))
        self.fight = {"phase": "approach", "rounds": rounds, "i": 0, "winner": winner, "intro": 0, "pause": 0.0, "t": 0.0, "end": 0.0}
        for car in self.cars.values():
            car.target = None
            car.play("idle")

    def grab(self, name: str) -> None:
        car = self.cars[name]
        if self.fight is not None:
            self.fight = None
            self.fight_in = self.rng.uniform(45.0, 110.0)
            for other in self.cars.values():
                other.play("idle")
                other.hop = -1.0
                other.y = other.rot = 0.0
        car.held = True
        car.target = None
        car.knock = 0.0
        car.play(self._pick(car, "lifted", "idle"))

    def drag(self, name: str, x: float) -> None:
        car = self.cars[name]
        if car.held:
            if abs(x - car.x) > 0.5:
                car.dir = 1 if x > car.x else -1
            car.x = self._clamp(x)

    def release(self, name: str) -> None:
        car = self.cars[name]
        car.held = False
        car.wait = 1.5
        car.play(self._pick(car, "jump_land", "idle"))
        other = next((c for c in self.visible() if c.name != name), None)
        if other is not None and abs(other.x - car.x) < self.gap * 0.8:
            self.start_fight(forced=True)

    def perform(self, name: str, anim: str) -> None:
        car = self.cars[name]
        if car.held or self.fight is not None or not car.has(anim):
            return
        if name == "karr" and anim in ("throw", "exosuit") and len(self.active) == 2 and self.can_throw():
            self.sleeping = False
            self.start_fight(forced=True)
            if self.fight is not None:
                self.begin_throw()
                return
        self.sleeping = False
        car.target = None
        car.play(anim)
        car.wait = max(self.duration(car, anim), 3.0 if anim in LOOPS else 0.0) + 0.5

    def poke(self, name: str, toward: float | None = None) -> None:
        car = self.cars[name]
        if car.held or self.fight is not None or self.sleeping:
            return
        car.target = None
        car.wait = 2.0
        if toward is not None:
            car.dir = 1 if toward > car.x + self.fw / 2.0 else -1
        if car.name == "kitt":
            car.play(self._pick(car, self.rng.choice(("scan", "engine_rev")), "scan", "engine_rev", "win"))
        else:
            car.play(self._pick(car, self.rng.choice(("taunt", "glitch")), "taunt", "glitch", "win"))

    def boost(self, name: str) -> None:
        car = self.cars[name]
        if car.held or self.fight is not None or self.sleeping:
            return
        car.target = None
        car.play(self._pick(car, "super_pursuit" if car.name == "kitt" else "overdrive", "turbo"))

    def lift(self, car: Car) -> float:
        if car.held:
            return 40.0
        if car.hop < 0.0:
            return car.y
        return car.y + self.HOP_PX * math.sin(math.pi * min(car.hop / self.HOP_S, 1.0))

    def _clamp(self, x: float) -> float:
        return min(max(x, 0.0), self.width - self.fw)

    def step(self, dt: float) -> None:
        for car in self.cars.values():
            car.t += dt
            speed = MOVING.get(car.anim)
            if speed and self.busy(car):
                car.x += car.dir * self.drive_speed * speed * dt
                if car.x <= 0.0 or car.x >= self.width - self.fw:
                    car.dir = -car.dir
            elif car.anim == "hit":
                car.x -= car.dir * 26.0 * self.unit * dt
            elif car.anim == "reverse":
                car.x -= car.dir * self.drive_speed * 0.6 * dt
            if car.knock > 0.0:
                m = min(car.knock, 140.0 * dt)
                car.x -= car.dir * m
                car.knock -= m
            if car.hop >= 0.0:
                car.hop += dt
                if car.hop >= self.HOP_S:
                    car.hop = -1.0
            car.x = self._clamp(car.x)
        if self.sleeping:
            for car in self.visible():
                car.play("sleep")
            return
        if self.fight is not None:
            self._fight_step(dt)
            return
        self.fight_in -= dt * self.fight_rate
        if self.fight_in <= 0.0 and len(self.active) == 2 and self.fight_rate > 0.0:
            self.start_fight()
            return
        for car in self.visible():
            if car.held:
                continue
            if self.talker == car.name and car.has("talk") and not self.busy(car):
                car.target = None
                car.play("talk")
                continue
            if car.anim == "talk":
                car.play("idle")
            self._wander(car, dt)

    def _drive_to(self, car: Car, goal: float, dt: float) -> bool:
        d = goal - car.x
        if abs(d) < 1.5:
            return True
        car.dir = 1 if d > 0 else -1
        car.x = self._clamp(car.x + car.dir * min(abs(d), self.drive_speed * dt))
        car.play("drive")
        return abs(goal - car.x) < 1.5

    def _wander(self, car: Car, dt: float) -> None:
        if self.busy(car):
            return
        if car.target is None:
            if car.wait > 0.0:
                car.wait -= dt
                if car.anim not in LOOPS or car.anim == "drive":
                    car.play("idle")
                return
            car.target = self.rng.uniform(0.0, self.width - self.fw)
        if self._drive_to(car, car.target, dt):
            car.target = None
            car.wait = self.rng.uniform(1.5, 4.0)
            options = [a for a in FLOURISHES if car.has(a)]
            if options and self.rng.random() < 0.45:
                car.play(self.rng.choice(options))
            elif car.has("brake"):
                car.play("brake")
            else:
                car.play("idle")

    def _close(self, left: Car, right: Car, dist: float, dt: float) -> bool:
        half = dist / 2.0 + self.fw / 2.0
        mid = (left.x + right.x) / 2.0 + self.fw / 2.0
        mid = min(max(mid, half), self.width - half)
        a = self._drive_to(left, mid - dist / 2.0 - self.fw / 2.0, dt)
        b = self._drive_to(right, mid + dist / 2.0 - self.fw / 2.0, dt)
        if a and b:
            left.dir, right.dir = 1, -1
            left.play("idle")
            right.play("idle")
        return a and b

    def _fight_step(self, dt: float) -> None:
        f = self.fight
        f["t"] += dt
        if f["phase"] == "throw":
            self._throw_step(dt)
            return
        kitt, karr = self.cars["kitt"], self.cars["karr"]
        left, right = (kitt, karr) if kitt.x <= karr.x else (karr, kitt)
        winner = self.cars[f["winner"]]
        loser = karr if winner is kitt else kitt
        if f["phase"] == "finale":
            if winner.anim == "win" and not self.busy(winner):
                winner.play("idle")
                winner.hop = 0.0
            if f["t"] >= f["end"] and winner.hop < 0.0 and not self.busy(winner):
                f["phase"] = "recover"
                if loser.has("nano_repair"):
                    loser.play("nano_repair")
            return
        if self.busy(left) or self.busy(right):
            return
        if f["pause"] > 0.0:
            f["pause"] -= dt
            return
        if f["phase"] == "approach":
            if self._close(left, right, self.gap + self.STANDOFF, dt):
                f["phase"] = "intro"
            return
        if f["phase"] == "intro":
            intro = [a for a in ("taunt", "rage") if karr.has(a)]
            if f["intro"] < len(intro):
                karr.play(intro[f["intro"]])
                kitt.play(self._pick(kitt, "scan", "idle") if f["intro"] == 0 else "idle")
                f["intro"] += 1
                return
            f["phase"] = "exchange"
        if f["phase"] == "exchange":
            if right.x - left.x > self.gap + 3.0:
                self._close(left, right, self.gap, dt)
                return
            left.dir, right.dir = 1, -1
            if f["i"] < len(f["rounds"]):
                attacker = self.cars[f["rounds"][f["i"]]]
                defender = karr if attacker is kitt else kitt
                if attacker is karr:
                    special = [a for a in ("emp",) if karr.has(a)]
                    move = self.rng.choice(special) if special and self.rng.random() < 0.4 else "ram"
                else:
                    move = "ram"
                attacker.play(move)
                if defender is kitt and kitt.has("shield") and self.rng.random() < 0.3:
                    defender.play("shield")
                elif move == "emp" and defender.has("glitch"):
                    defender.play("glitch")
                else:
                    defender.play("hit")
                f["i"] += 1
                f["pause"] = 0.35
                return
            if winner is karr and self.can_throw() and self.rng.random() < self.THROW_CHANCE:
                self.begin_throw()
                return
            winner.play("win")
            loser.play(self._pick(loser, "disabled", "hit"))
            loser.knock = 20.0
            f["phase"] = "finale"
            f["end"] = f["t"] + self.FINALE_S
            return
        self.fight = None
        self.fight_in = self.rng.uniform(45.0, 110.0)
        for car in (kitt, karr):
            car.target = None
            car.wait = self.rng.uniform(0.5, 1.0)
            car.y = car.rot = 0.0
            car.play("idle")

    def can_throw(self) -> bool:
        kitt, karr = self.cars["kitt"], self.cars["karr"]
        return (
            karr.has("exosuit") and karr.has("throw") and kitt.has("jump_land") and kitt.has("disabled")
            and self.counts["karr"]["throw"] >= len(GRIP_PATH)
        )

    def throw_times(self) -> tuple[float, float, float, float, float]:
        unfold = 1.8
        release = unfold + THROW_RELEASE / self.fps["throw"]
        impact = release + THROW_FLIGHT
        fold = impact + 0.88
        return unfold, release, impact, fold, fold + 1.58

    def begin_throw(self) -> None:
        kitt, karr = self.cars["kitt"], self.cars["karr"]
        half = self.fw / 2.0
        d = 1 if kitt.x >= karr.x else -1
        cx = karr.x + half
        reach = THROW_LOAD + half
        if not reach <= cx + d * THROW_LOAD <= self.width - reach:
            d = -d
        kitt.x = cx + d * THROW_LOAD - half
        kitt.held = False
        self.fight.update({
            "phase": "throw", "ts": 0.0, "d": d, "cx": cx, "k0": cx + d * THROW_LOAD,
            "impact": min(max(cx + d * THROW_DIST, half), self.width - half),
        })
        karr.target = kitt.target = None
        kitt.knock = karr.knock = 0.0

    def throw_claws(self) -> list[tuple[int, int, int, int]]:
        f = self.fight
        karr = self.cars["karr"]
        if f is None or f["phase"] != "throw" or karr.anim != "throw" or karr.lock is None:
            return []
        unfold, release, *_ = self.throw_times()
        i = karr.lock
        if i < 5 or i + 1 >= len(GRIP_PATH) or f["ts"] >= release + 0.04:
            return []
        u = min(max((f["ts"] - unfold) * self.fps["throw"] - i, 0.0), 1.0)
        p, n = GRIP_PATH[i], GRIP_PATH[i + 1]
        return [
            (p[k] - 10, p[k + 1] - 9, round(mix(p[k], n[k], u)) - 10, round(mix(p[k + 1], n[k + 1], u)) - 9)
            for k in ((2,) if i < 10 else (2, 4))
        ]

    def _throw_step(self, dt: float) -> None:
        f = self.fight
        f["ts"] += dt
        ts, d, cx = f["ts"], f["d"], f["cx"]
        kitt, karr = self.cars["kitt"], self.cars["karr"]
        half = self.fw / 2.0
        unfold, release, impact, fold, end = self.throw_times()
        ft, fe = self.fps["throw"], self.fps["exosuit"]
        last = self.counts["karr"]["exosuit"] - 1
        step = int((ts - unfold) * ft)
        karr.dir, kitt.dir = d, -d
        karr.x = cx - half
        if ts < unfold or ts >= fold:
            karr.play("exosuit")
            karr.lock = min(last, int(ts * fe)) if ts < unfold else max(0, last - int((ts - fold) * fe))
        else:
            karr.play("throw")
            karr.lock = min(max(step, 0), len(GRIP_PATH) - 1)
        kitt.y = kitt.rot = 0.0
        if ts < release and step < 5:
            center = f["k0"]
            kitt.play(self._pick(kitt, "shield", "idle"))
        elif ts < release:
            p, n = GRIP_PATH[step], GRIP_PATH[step + 1]
            u = (ts - unfold) * ft - step
            center = cx + d * (mix(p[6], n[6], u) - 64.0)
            kitt.y = 110.0 - mix(p[7], n[7], u)
            kitt.play("idle")
        elif ts < impact:
            u = (ts - release) / THROW_FLIGHT
            launch = GRIP_PATH[THROW_RELEASE]
            center = mix(cx + d * (launch[6] - 64.0), f["impact"], u)
            kitt.y = (110.0 - launch[7]) * (1.0 - u) + 190.0 * u * (1.0 - u)
            kitt.rot = -0.29 * math.sin(math.pi * u) + 0.12 * math.sin(math.pi * 2.0 * u)
            kitt.play("drive")
        else:
            e = ts - impact
            center = f["impact"] + d * 14.0 * ease(e / 0.37)
            if e < 0.325:
                kitt.play("jump_land")
                kitt.lock = min(5, 2 + int(e * 12))
            elif e < 0.62:
                u = (e - 0.325) / 0.295
                kitt.play("idle")
                kitt.y = 20.0 * u * (1.0 - u)
            elif kitt.anim != "disabled":
                kitt.play("disabled")
        kitt.x = self._clamp(center - half)
        if ts >= end:
            karr.play("idle")
            kitt.y = kitt.rot = 0.0
            f["phase"] = "recover"
            if kitt.has("nano_repair"):
                kitt.play("nano_repair")


def body_width(frame: list[str]) -> int:
    cols = [x for x in range(len(frame[0])) if any(row[x] != "." for row in frame)]
    return cols[-1] - cols[0] + 1 if cols else len(frame[0])


def build_frames(car: dict) -> dict[str, list[tuple[QImage, QImage]]]:
    colors = {k: QColor(v) for k, v in car["palette"].items()}
    out: dict[str, list[tuple[QImage, QImage]]] = {}
    for anim, rows_list in car["anims"].items():
        frames = []
        for rows in rows_list:
            img = QImage(len(rows[0]), len(rows), QImage.Format.Format_ARGB32)
            img.fill(Qt.GlobalColor.transparent)
            for y, row in enumerate(rows):
                for x, ch in enumerate(row):
                    if ch != ".":
                        img.setPixelColor(x, y, colors[ch])
            frames.append((img, img.mirrored(True, False)))
        out[anim] = frames
    return out


class PetWindow(QWidget):
    _sig_mode = pyqtSignal(str, float)
    _sig_state = pyqtSignal(str)

    def __init__(self, bus, sprites: dict, rng: random.Random | None = None) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)
        self.on_command = None
        self.on_screen = None
        self._press: tuple[str, QPoint, float] | None = None
        self._dragging = False
        self._mask = QRegion()
        self._frames = {name: build_frames(sprites["cars"][name]) for name in ("kitt", "karr")}
        counts = {n: {a: len(f) for a, f in sprites["cars"][n]["anims"].items()} for n in ("kitt", "karr")}
        self._fw, self._fh = int(sprites["frameW"]), int(sprites["frameH"])
        self.scale = 1.0
        self.mode = "ikisi"
        self.screen_name = ""
        self._karr = False
        body = max(body_width(sprites["cars"][n]["anims"]["idle"][0]) for n in ("kitt", "karr"))
        self.brain = PetBrain(sprites["fps"], counts, 800.0, rng, frame_w=self._fw, body_w=float(body))
        self._place()
        self._sig_mode.connect(self._apply_mode)
        self._sig_state.connect(self._apply_state)
        bus.subscribe_mode(lambda name, value: self._sig_mode.emit(name, value))
        bus.subscribe_state(lambda state, _detail: self._sig_state.emit(getattr(state, "value", str(state))))
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(33)
        app = QGuiApplication.instance()
        if app is not None:
            app.screenAdded.connect(lambda _s: self._place())
            app.screenRemoved.connect(lambda _s: QTimer.singleShot(0, self._place))

    def configure(self, mode: str, scale: float = 1.0, speed: float = 1.0, fights: str = "normal") -> None:
        self.mode = mode if mode in PET_MODES else "ikisi"
        self.scale = scale if scale in PET_SCALES else 1.0
        self._speed, self._fights = speed, FIGHT_RATES.get(fights, 1.0)
        self._place()
        self._refresh_active()

    def _refresh_active(self) -> None:
        if self.mode == "ikisi":
            active = {"kitt", "karr"}
        elif self.mode == "persona":
            active = {"karr" if self._karr else "kitt"}
        else:
            active = {self.mode}
        self.brain.configure(active, getattr(self, "_speed", 1.0), getattr(self, "_fights", 1.0))

    def _screen(self):
        screens = QGuiApplication.screens()
        return next((sc for sc in screens if sc.name() == self.screen_name), None) or QGuiApplication.primaryScreen()

    def move_to_screen(self, name: str) -> None:
        self.screen_name = name
        self._place()

    def _place(self) -> None:
        screen = self._screen()
        area = screen.availableGeometry() if screen is not None else QRect(0, 0, 1600, 900)
        h = int(self._fh * self.scale)
        self.setGeometry(area.left(), area.bottom() - h + 1, area.width(), h)
        self.brain.set_width(area.width() / self.scale)

    def _apply_mode(self, name: str, value: float) -> None:
        if name == "turbo" and value >= 0.5:
            self.brain.turbo()
        elif name == "scan":
            self.brain.set_sleeping(value >= 0.5)
        elif name == "karr":
            self._karr = value >= 0.5
            if self.mode == "persona":
                self._refresh_active()

    def _apply_state(self, state: str) -> None:
        self.brain.set_talker(("karr" if self._karr else "kitt") if state == "speaking" else None)

    def _car_rect(self, car: Car) -> QRect:
        s = self.scale
        return QRect(int(car.x * s), int(-self.brain.lift(car) * s), int(self._fw * s), int(self._fh * s))

    def car_at(self, pos: QPoint) -> str | None:
        for car in sorted(self.brain.visible(), key=lambda c: c.anim in LOOPS):
            rect = self._car_rect(car)
            if not rect.contains(pos):
                continue
            right, left = self._frames[car.name][car.anim][self.brain.frame(car)]
            img = right if car.dir >= 0 else left
            px = int((pos.x() - rect.x()) / self.scale)
            py = int((pos.y() - rect.y()) / self.scale)
            if 0 <= px < img.width() and 0 <= py < img.height() and img.pixelColor(px, py).alpha() > 0:
                return car.name
        return None

    def _update_mask(self) -> None:
        region = QRegion()
        for car in self.brain.visible():
            pad = 26 if car.rot else 2
            region = region.united(QRegion(self._car_rect(car).adjusted(-pad, -pad, pad, pad)))
        if region != self._mask:
            self._mask = region
            self.setMask(region if not region.isEmpty() else QRegion(0, 0, 1, 1))

    def mousePressEvent(self, ev) -> None:
        pos = ev.position().toPoint()
        name = self.car_at(pos)
        if ev.button() == Qt.MouseButton.RightButton:
            self._menu(ev.globalPosition().toPoint(), name)
            return
        if name is not None and ev.button() == Qt.MouseButton.LeftButton:
            car = self.brain.cars[name]
            self._press = (name, pos, pos.x() / self.scale - car.x)
            self._dragging = False

    def mouseMoveEvent(self, ev) -> None:
        pos = ev.position().toPoint()
        if self._press is None:
            over = self.car_at(pos) is not None
            self.setCursor(Qt.CursorShape.PointingHandCursor if over else Qt.CursorShape.ArrowCursor)
            return
        name, start, grip = self._press
        if not self._dragging and (pos - start).manhattanLength() > 6:
            self._dragging = True
            self.brain.grab(name)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        if self._dragging:
            self.brain.drag(name, pos.x() / self.scale - grip)

    def mouseReleaseEvent(self, ev) -> None:
        if self._press is None:
            return
        name, _start, grip = self._press
        if self._dragging:
            target = QGuiApplication.screenAt(ev.globalPosition().toPoint())
            if target is not None and target is not self._screen():
                self.move_to_screen(target.name())
                local = ev.globalPosition().x() - target.availableGeometry().left()
                self.brain.drag(name, local / self.scale - grip)
                self._command("pet_screen", target.name())
            self.brain.release(name)
        else:
            self.brain.poke(name, ev.position().x() / self.scale)
        self._press = None
        self._dragging = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseDoubleClickEvent(self, ev) -> None:
        name = self.car_at(ev.position().toPoint())
        if name is not None:
            self.brain.boost(name)

    def _menu(self, at: QPoint, name: str | None) -> None:
        menu = QMenu(self)
        accent = "255,196,26" if self._karr else "255,38,38"
        menu.setStyleSheet(
            "QMenu{background:#0c0c0e;color:#ebe8e4;border:1px solid rgba(%s,170);padding:4px;"
            "font-family:Bahnschrift;font-size:10pt;}"
            "QMenu::item{padding:5px 22px 5px 14px;}"
            "QMenu::item:selected{background:rgba(%s,60);color:#ffffff;}"
            "QMenu::separator{height:1px;background:rgba(%s,70);margin:4px 8px;}"
            "QMenu::indicator:checked{background:rgb(%s);width:6px;height:6px;margin-left:4px;}" % (accent, accent, accent, accent)
        )
        items: list[tuple[str, object]] = []
        if name is not None:
            items.append((t("Turbo"), lambda: self.brain.boost(name)))
            anims = menu.addMenu(t("Animasyonlar"))
            for anim in sorted(self.brain.cars[name].anims):
                act = QAction(anim.replace("_", " ").capitalize(), anims)
                act.triggered.connect(lambda _c=False, a=anim: self.brain.perform(name, a))
                anims.addAction(act)
        if len(self.brain.active) == 2:
            items.append((t("Kavga başlat"), self.brain.start_fight))
        items.append((t("Uyandır") if self.brain.sleeping else t("Uyut"), lambda: self.brain.set_sleeping(not self.brain.sleeping)))
        for label, fn in items:
            act = QAction(label, menu)
            act.triggered.connect(fn)
            menu.addAction(act)
        modes = menu.addMenu(t("Mod"))
        for label, key in (("İkisi", "ikisi"), ("Kişiliğe göre", "persona"), ("Yalnız K.I.T.T.", "kitt"), ("Yalnız K.A.R.R.", "karr")):
            act = QAction(t(label), modes)
            act.setCheckable(True)
            act.setChecked(self.mode == key)
            act.triggered.connect(lambda _c=False, k=key: self._command("pet_mode", k))
            modes.addAction(act)
        screens = QGuiApplication.screens()
        if len(screens) > 1:
            where = menu.addMenu(t("Ekran"))
            current = self._screen()
            for i, sc in enumerate(screens, 1):
                act = QAction(f"{i} · {sc.name()} · {sc.size().width()}×{sc.size().height()}", where)
                act.setCheckable(True)
                act.setChecked(sc is current)
                act.triggered.connect(lambda _c=False, n=sc.name(): (self.move_to_screen(n), self._command("pet_screen", n)))
                where.addAction(act)
        menu.addSeparator()
        hide = QAction(t("Pet'i kapat"), menu)
        hide.triggered.connect(lambda: self._command("pet_off", ""))
        menu.addAction(hide)
        menu.exec(at)

    def _command(self, action: str, arg: str) -> None:
        if action == "pet_screen":
            if self.on_screen is not None:
                self.on_screen(arg)
            return
        if self.on_command is not None:
            self.on_command(action, arg)
        elif action == "pet_mode":
            self.configure(arg, self.scale, getattr(self, "_speed", 1.0), "normal")
        else:
            self.hide()

    def showEvent(self, ev) -> None:
        if not self._timer.isActive():
            self._timer.start(33)
        super().showEvent(ev)

    def hideEvent(self, ev) -> None:
        self._timer.stop()
        super().hideEvent(ev)

    def _tick(self) -> None:
        self.brain.step(0.033)
        self._update_mask()
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        s = self.scale
        fight = self.brain.fight
        throwing = fight is not None and fight["phase"] == "throw"
        if throwing:
            order = [c for c in (self.brain.cars["karr"], self.brain.cars["kitt"]) if c in self.brain.visible()]
        else:
            order = sorted(self.brain.visible(), key=lambda c: c.anim not in LOOPS)
        for car in order:
            right, left = self._frames[car.name][car.anim][self.brain.frame(car)]
            img = right if car.dir >= 0 else left
            rect = QRect(int(car.x * s), int(-self.brain.lift(car) * s), int(img.width() * s), int(img.height() * s))
            if car.rot:
                p.save()
                pivot = QPointF(rect.x() + rect.width() / 2.0, rect.y() + rect.height() - 18 * s)
                p.translate(pivot)
                p.rotate(math.degrees(car.rot) * car.dir)
                p.translate(-pivot)
                p.drawImage(rect, img)
                p.restore()
            else:
                p.drawImage(rect, img)
        if throwing:
            karr = self.brain.cars["karr"]
            right, left = self._frames["karr"][karr.anim][self.brain.frame(karr)]
            img = right if karr.dir >= 0 else left
            for sx, sy, tx, ty in self.brain.throw_claws():
                if karr.dir < 0:
                    sx, tx = self._fw - sx - 20, self._fw - tx - 20
                p.drawImage(
                    QRect(int((karr.x + tx) * s), int((ty - self.brain.lift(karr)) * s), int(20 * s), int(18 * s)),
                    img,
                    QRect(sx, sy, 20, 18),
                )
        p.end()
