"""Плагин динамической векторной геометрии для среды SiriusGate Toolkit.

Один автономный файл плагина без внешних зависимостей, БД, сетевых/файловых вызовов
и браузерного кода. Полностью совместим с контрактом TaskFamily / Transition
репозитория sirius_gate.

Ключевые особенности:
  - чисто геометрические построения в стиле GeoGebra без координат;
  - иерархический граф зависимостей (DAG) с 60 FPS локальным пересчётом при драге;
  - предустановленные скрытые построения (always_hidden=True), невидимые даже
    в «Невидимом режиме» (уровень 1 по умолчанию — идеальный квадрат ABCD);
  - строгая цветовая кодировка точек (цвет точек менять нельзя):
      * независимые точки условия — голубые (#29B6F6),
      * независимые точки игрока — синие (#1565C0),
      * зависимые точки (пересечения, включая C и D квадрата) — чёрные (#000000),
      * объекты сложных (вспомогательных) инструментов и всё, что от них зависит — красные (#D32F2F),
      * подвижная точка на красном объекте — тёмно-красная (#8B0000);
  - сложные геометрические инструменты (середина, серединный перпендикуляр,
    перпендикуляр, параллельная прямая, биссектриса угла, описанная и вписанная
    окружности): помечаются красным и НЕ засчитываются в качестве решения;
  - «очищение» красной точки при перепривязке к пересечению двух некрасных фигур;
  - стабильное поучастковое скрытие без повторного спавна участков.
"""

from __future__ import annotations

import copy
import math
import random
import re
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Literal, Union

from app.task_support.family import FamilyCard, State, TaskFamily, Transition

# ==============================================================================
# Метаданные плагина
# ==============================================================================
FAMILY_KEY = "dynamic_geometry"
PLUGIN_NAME = "Интерактивная геометрия"
PLUGIN_VERSION = "4.0.0"
TASK_VERSION = "dynamic_geometry-v1"
PLUGIN_AUTHOR = "Команда хакатона SiriusGate"
PLUGIN_DESCRIPTION = (
    "Чисто геометрические векторные построения в стиле GeoGebra с графом "
    "зависимостей, живым перетаскиванием, скрытыми условиями, вспомогательными "
    "построениями и динамической проверкой инвариантов."
)
TOOLKIT_VERSION = "sirius_gate-1.0"

PLUGIN_META: dict[str, Any] = {
    "key": FAMILY_KEY,
    "name": PLUGIN_NAME,
    "version": PLUGIN_VERSION,
    "task_version": TASK_VERSION,
    "author": PLUGIN_AUTHOR,
    "description": PLUGIN_DESCRIPTION,
    "toolkit_version": TOOLKIT_VERSION,
    "supported_primitives": (
        "point",
        "line",
        "polygon",
        "circle",
        "ellipse",
        "sector",
        "arc",
        "text",
    ),
    "supports_drag_and_drop": True,
}

# ==============================================================================
# 1. Чистая 2D-аналитическая геометрия (внутренний солвер)
# ==============================================================================
EPS = 1e-9
INCIDENT_TOL = 1e-4
TAU = 2.0 * math.pi

DEFAULT_VIEWPORT: dict[str, float] = {
    "xmin": -6.0,
    "xmax": 6.0,
    "ymin": -4.5,
    "ymax": 4.5,
}
INFINITE_CLIP_BOX: dict[str, float] = {
    "xmin": -80.0,
    "xmax": 80.0,
    "ymin": -80.0,
    "ymax": 80.0,
}

# Кодирование позиций курсора без цифр и координат (6 строчных латинских букв a..z)
_B26_RANGE = 20.0
_B26_MAX = 26**3 - 1


def _decode_b26_scalar(chunk: str, lo: float = -_B26_RANGE, hi: float = _B26_RANGE) -> float:
    if len(chunk) != 3 or not chunk.isalpha():
        raise InvalidConstructionError("Некорректный маркер положения.")
    val = 0
    for ch in chunk.lower():
        val = val * 26 + (ord(ch) - ord("a"))
    ratio = val / _B26_MAX
    return lo + ratio * (hi - lo)


def _decode_b26_point(token: str) -> tuple[float, float]:
    if len(token) != 6 or not token.isalpha():
        raise InvalidConstructionError("Некорректный маркер точки.")
    return _decode_b26_scalar(token[:3]), _decode_b26_scalar(token[3:])


def _encode_b26_scalar(value: float, lo: float = -_B26_RANGE, hi: float = _B26_RANGE) -> str:
    ratio = min(1.0, max(0.0, (value - lo) / (hi - lo)))
    n = int(round(ratio * _B26_MAX))
    chars = []
    for _ in range(3):
        chars.append(chr(ord("a") + (n % 26)))
        n //= 26
    return "".join(reversed(chars))


def _encode_b26_point(x: float, y: float) -> str:
    return _encode_b26_scalar(x) + _encode_b26_scalar(y)


@dataclass(frozen=True)
class PointVal:
    x: float
    y: float


@dataclass(frozen=True)
class LineVal:
    p0: PointVal
    dx: float
    dy: float

    def point_at(self, t: float) -> PointVal:
        return PointVal(self.p0.x + t * self.dx, self.p0.y + t * self.dy)

    def project_t(self, p: PointVal) -> float:
        return (p.x - self.p0.x) * self.dx + (p.y - self.p0.y) * self.dy

    def distance_to(self, p: PointVal) -> float:
        return abs((p.x - self.p0.x) * (-self.dy) + (p.y - self.p0.y) * self.dx)


@dataclass(frozen=True)
class RayVal:
    origin: PointVal
    dx: float
    dy: float

    def point_at(self, t: float) -> PointVal:
        return PointVal(self.origin.x + t * self.dx, self.origin.y + t * self.dy)

    def project_t(self, p: PointVal) -> float:
        return (p.x - self.origin.x) * self.dx + (p.y - self.origin.y) * self.dy

    def distance_to(self, p: PointVal) -> float:
        t = max(0.0, self.project_t(p))
        return dist(p, self.point_at(t))


@dataclass(frozen=True)
class SegmentVal:
    a: PointVal
    b: PointVal

    @property
    def length(self) -> float:
        return dist(self.a, self.b)

    @property
    def direction(self) -> tuple[float, float]:
        length = self.length
        return (self.b.x - self.a.x) / length, (self.b.y - self.a.y) / length

    def point_at_t(self, t: float) -> PointVal:
        dx, dy = self.direction
        return PointVal(self.a.x + t * dx, self.a.y + t * dy)

    def point_at_u(self, u: float) -> PointVal:
        return PointVal(
            self.a.x + u * (self.b.x - self.a.x),
            self.a.y + u * (self.b.y - self.a.y),
        )

    def project_t(self, p: PointVal) -> float:
        dx, dy = self.direction
        return (p.x - self.a.x) * dx + (p.y - self.a.y) * dy

    def distance_to(self, p: PointVal) -> float:
        t = min(max(0.0, self.project_t(p)), self.length)
        return dist(p, self.point_at_t(t))


@dataclass(frozen=True)
class CircleVal:
    center: PointVal
    radius: float

    def point_at_angle(self, angle: float) -> PointVal:
        return PointVal(
            self.center.x + self.radius * math.cos(angle),
            self.center.y + self.radius * math.sin(angle),
        )

    def angle_of(self, p: PointVal) -> float:
        return normalize_angle(math.atan2(p.y - self.center.y, p.x - self.center.x))

    def distance_to(self, p: PointVal) -> float:
        return abs(dist(p, self.center) - self.radius)


@dataclass(frozen=True)
class AngleVal:
    vertex: PointVal
    start_rad: float
    sweep_rad: float
    degrees: float


LineLike = Union[LineVal, RayVal, SegmentVal]
CurveVal = Union[LineVal, RayVal, SegmentVal, CircleVal]
GeomValue = Union[PointVal, LineVal, RayVal, SegmentVal, CircleVal, AngleVal]


def dist(a: PointVal, b: PointVal) -> float:
    return math.hypot(b.x - a.x, b.y - a.y)


def normalize_angle(rad: float) -> float:
    res = rad % TAU
    return res if res >= 0.0 else res + TAU


def make_line(p1: PointVal, p2: PointVal) -> LineVal | None:
    d = dist(p1, p2)
    if d < EPS:
        return None
    return LineVal(p1, (p2.x - p1.x) / d, (p2.y - p1.y) / d)


def make_ray(origin: PointVal, through: PointVal) -> RayVal | None:
    d = dist(origin, through)
    if d < EPS:
        return None
    return RayVal(origin, (through.x - origin.x) / d, (through.y - origin.y) / d)


def make_segment(a: PointVal, b: PointVal) -> SegmentVal | None:
    if dist(a, b) < EPS:
        return None
    return SegmentVal(a, b)


def make_circle_cr(center: PointVal, r1: PointVal, r2: PointVal) -> CircleVal | None:
    r = dist(r1, r2)
    if r < EPS:
        return None
    return CircleVal(center, r)


def make_circle_cp(center: PointVal, on_circle: PointVal) -> CircleVal | None:
    return make_circle_cr(center, center, on_circle)


def make_midpoint(p1: PointVal, p2: PointVal) -> PointVal:
    return PointVal(0.5 * (p1.x + p2.x), 0.5 * (p1.y + p2.y))


def make_perp_bisector(p1: PointVal, p2: PointVal) -> LineVal | None:
    d = dist(p1, p2)
    if d < EPS:
        return None
    dx = (p2.x - p1.x) / d
    dy = (p2.y - p1.y) / d
    mid = make_midpoint(p1, p2)
    return LineVal(mid, -dy, dx)


def _line_direction(obj: LineLike) -> tuple[float, float]:
    if isinstance(obj, SegmentVal):
        return obj.direction
    return obj.dx, obj.dy


def make_perp_line(p: PointVal, line_obj: LineLike) -> LineVal:
    dx, dy = _line_direction(line_obj)
    return LineVal(p, -dy, dx)


def make_parallel_line(p: PointVal, line_obj: LineLike) -> LineVal:
    dx, dy = _line_direction(line_obj)
    return LineVal(p, dx, dy)


def make_angle_bisector(p1: PointVal, vertex: PointVal, p2: PointVal) -> LineVal | None:
    d1 = dist(p1, vertex)
    d2 = dist(p2, vertex)
    if d1 < EPS or d2 < EPS:
        return None
    u1x, u1y = (p1.x - vertex.x) / d1, (p1.y - vertex.y) / d1
    u2x, u2y = (p2.x - vertex.x) / d2, (p2.y - vertex.y) / d2
    bx, by = u1x + u2x, u1y + u2y
    blen = math.hypot(bx, by)
    if blen < EPS:
        return LineVal(vertex, -u1y, u1x)
    return LineVal(vertex, bx / blen, by / blen)


def make_circumcircle(p1: PointVal, p2: PointVal, p3: PointVal) -> CircleVal | None:
    d = 2.0 * (p1.x * (p2.y - p3.y) + p2.x * (p3.y - p1.y) + p3.x * (p1.y - p2.y))
    if abs(d) < EPS:
        return None
    p1_sq = p1.x * p1.x + p1.y * p1.y
    p2_sq = p2.x * p2.x + p2.y * p2.y
    p3_sq = p3.x * p3.x + p3.y * p3.y
    ux = (p1_sq * (p2.y - p3.y) + p2_sq * (p3.y - p1.y) + p3_sq * (p1.y - p2.y)) / d
    uy = (p1_sq * (p3.x - p2.x) + p2_sq * (p1.x - p3.x) + p3_sq * (p2.x - p1.x)) / d
    center = PointVal(ux, uy)
    r = dist(center, p1)
    if r < EPS:
        return None
    return CircleVal(center, r)


def make_incircle(p1: PointVal, p2: PointVal, p3: PointVal) -> CircleVal | None:
    a = dist(p2, p3)
    b = dist(p3, p1)
    c = dist(p1, p2)
    perim = a + b + c
    if perim < EPS:
        return None
    area2 = abs((p2.x - p1.x) * (p3.y - p1.y) - (p2.y - p1.y) * (p3.x - p1.x))
    r = area2 / perim
    if r < EPS:
        return None
    ix = (a * p1.x + b * p2.x + c * p3.x) / perim
    iy = (a * p1.y + b * p2.y + c * p3.y) / perim
    return CircleVal(PointVal(ix, iy), r)


def make_angle(p1: PointVal, vertex: PointVal, p2: PointVal) -> AngleVal | None:
    if dist(p1, vertex) < EPS or dist(p2, vertex) < EPS:
        return None
    a1 = normalize_angle(math.atan2(p1.y - vertex.y, p1.x - vertex.x))
    a2 = normalize_angle(math.atan2(p2.y - vertex.y, p2.x - vertex.x))
    diff = (a2 - a1) % TAU
    if diff <= math.pi:
        start, sweep = a1, diff
    else:
        start, sweep = a2, TAU - diff
    return AngleVal(
        vertex=vertex,
        start_rad=start,
        sweep_rad=sweep,
        degrees=math.degrees(sweep),
    )


def _line_like_params(
    obj: LineLike,
) -> tuple[PointVal, float, float, float | None, float | None]:
    if isinstance(obj, LineVal):
        return obj.p0, obj.dx, obj.dy, None, None
    if isinstance(obj, RayVal):
        return obj.origin, obj.dx, obj.dy, 0.0, None
    dx, dy = obj.direction
    return obj.a, dx, dy, 0.0, obj.length


def _in_t_range(t: float, t_min: float | None, t_max: float | None) -> bool:
    if t_min is not None and t < t_min - EPS:
        return False
    if t_max is not None and t > t_max + EPS:
        return False
    return True


def intersect_pair(
    v1: CurveVal, v2: CurveVal
) -> tuple[PointVal | None, PointVal | None]:
    is_line1 = isinstance(v1, (LineVal, RayVal, SegmentVal))
    is_line2 = isinstance(v2, (LineVal, RayVal, SegmentVal))

    if is_line1 and is_line2:
        p1, dx1, dy1, min1, max1 = _line_like_params(v1)  # type: ignore[arg-type]
        p2, dx2, dy2, min2, max2 = _line_like_params(v2)  # type: ignore[arg-type]
        det = dx1 * dy2 - dy1 * dx2
        if abs(det) < EPS:
            return None, None
        rx = p2.x - p1.x
        ry = p2.y - p1.y
        t1 = (rx * dy2 - ry * dx2) / det
        t2 = (rx * dy1 - ry * dx1) / det
        if not (_in_t_range(t1, min1, max1) and _in_t_range(t2, min2, max2)):
            return None, None
        return PointVal(p1.x + t1 * dx1, p1.y + t1 * dy1), None

    if is_line1 and isinstance(v2, CircleVal):
        return _intersect_line_circle(v1, v2)  # type: ignore[arg-type]

    if isinstance(v1, CircleVal) and is_line2:
        return _intersect_line_circle(v2, v1)  # type: ignore[arg-type]

    if isinstance(v1, CircleVal) and isinstance(v2, CircleVal):
        return _intersect_circle_circle(v1, v2)

    return None, None


def _intersect_line_circle(
    line_obj: LineLike, circle: CircleVal
) -> tuple[PointVal | None, PointVal | None]:
    p0, dx, dy, t_min, t_max = _line_like_params(line_obj)
    cx, cy = circle.center.x, circle.center.y
    tc = (cx - p0.x) * dx + (cy - p0.y) * dy
    hx = p0.x + tc * dx
    hy = p0.y + tc * dy
    h_sq = (cx - hx) ** 2 + (cy - hy) ** 2
    r_sq = circle.radius ** 2
    if h_sq > r_sq + EPS:
        return None, None
    delta = math.sqrt(max(0.0, r_sq - h_sq))
    if delta < EPS:
        pt = PointVal(hx, hy) if _in_t_range(tc, t_min, t_max) else None
        return pt, None
    t0 = tc - delta
    t1 = tc + delta
    pt0 = (
        PointVal(p0.x + t0 * dx, p0.y + t0 * dy)
        if _in_t_range(t0, t_min, t_max)
        else None
    )
    pt1 = (
        PointVal(p0.x + t1 * dx, p0.y + t1 * dy)
        if _in_t_range(t1, t_min, t_max)
        else None
    )
    return pt0, pt1


def _intersect_circle_circle(
    c1: CircleVal, c2: CircleVal
) -> tuple[PointVal | None, PointVal | None]:
    dx = c2.center.x - c1.center.x
    dy = c2.center.y - c1.center.y
    d = math.hypot(dx, dy)
    if d < EPS or d > c1.radius + c2.radius + EPS or d < abs(c1.radius - c2.radius) - EPS:
        return None, None

    a = (c1.radius ** 2 - c2.radius ** 2 + d ** 2) / (2.0 * d)
    h_sq = c1.radius ** 2 - a ** 2
    if h_sq < -EPS:
        return None, None
    h = math.sqrt(max(0.0, h_sq))

    ex, ey = dx / d, dy / d
    nx, ny = -ey, ex
    mx = c1.center.x + a * ex
    my = c1.center.y + a * ey
    if h < EPS:
        return PointVal(mx, my), None
    return PointVal(mx + h * nx, my + h * ny), PointVal(mx - h * nx, my - h * ny)


def project_param_on_curve(curve: CurveVal, p: PointVal) -> float:
    if isinstance(curve, LineVal):
        return curve.project_t(p)
    if isinstance(curve, RayVal):
        return max(0.0, curve.project_t(p))
    if isinstance(curve, SegmentVal):
        length = curve.length
        if length < EPS:
            return 0.5
        return min(max(0.0, curve.project_t(p) / length), 1.0)
    return curve.angle_of(p)


def point_from_curve_param(curve: CurveVal, param: float) -> PointVal:
    if isinstance(curve, LineVal):
        return curve.point_at(param)
    if isinstance(curve, RayVal):
        return curve.point_at(max(0.0, param))
    if isinstance(curve, SegmentVal):
        return curve.point_at_u(min(max(0.0, param), 1.0))
    return curve.point_at_angle(param)


def _clip_parametric_line_to_box(
    p0: PointVal,
    dx: float,
    dy: float,
    t_min: float | None,
    t_max: float | None,
    box: dict[str, float],
) -> tuple[PointVal, PointVal] | None:
    lo = -1e9 if t_min is None else t_min
    hi = 1e9 if t_max is None else t_max

    for p, q in (
        (-dx, p0.x - box["xmin"]),
        (dx, box["xmax"] - p0.x),
        (-dy, p0.y - box["ymin"]),
        (dy, box["ymax"] - p0.y),
    ):
        if abs(p) < EPS:
            if q < -EPS:
                return None
        else:
            r = q / p
            if p < 0:
                if r > hi:
                    return None
                if r > lo:
                    lo = r
            else:
                if r < lo:
                    return None
                if r < hi:
                    hi = r

    if hi - lo < EPS:
        return None
    return (
        PointVal(p0.x + lo * dx, p0.y + lo * dy),
        PointVal(p0.x + hi * dx, p0.y + hi * dy),
    )


# ==============================================================================
# 2. Модель узлов графа (DAG), палитра GeoGebra и «красные» (вспомогательные) типы
# ==============================================================================
ObjId = str
OwnerKind = Literal["system", "player"]

POINT_KINDS = frozenset({"free_point", "intersect", "point_on_object", "midpoint"})
MOVABLE_POINT_KINDS = frozenset({"free_point", "point_on_object"})
LINE_LIKE_KINDS = frozenset({
    "line_2p",
    "segment_2p",
    "ray_2p",
    "perp_bisector",
    "perp_line",
    "parallel_line",
    "angle_bisector",
})
CIRCLE_LIKE_KINDS = frozenset({"circle_cr", "circle_cp", "circumcircle", "incircle"})
CURVE_KINDS = LINE_LIKE_KINDS | CIRCLE_LIKE_KINDS
ALL_KINDS = POINT_KINDS | CURVE_KINDS | frozenset({"angle_3p"})

# Сложные геометрические построения: помечаются красным и НЕ засчитываются в решение
HELPER_MACRO_KINDS = frozenset({
    "midpoint",
    "perp_bisector",
    "perp_line",
    "parallel_line",
    "angle_bisector",
    "circumcircle",
    "incircle",
})

ALL_TOOLS: tuple[str, ...] = (
    "move",
    "free_point",
    "point_on_object",
    "intersect",
    "line_2p",
    "segment_2p",
    "ray_2p",
    "circle_cp",
    "circle_cr",
    "angle_3p",
    "polygon",
    "midpoint",
    "perp_bisector",
    "perp_line",
    "parallel_line",
    "angle_bisector",
    "circumcircle",
    "incircle",
    "color",
    "hide",
    "show",
    "delete",
)

# Строгие цвета точек и фигур GeoGebra
COLOR_SYSTEM_INDEPENDENT_POINT = "#29B6F6"   # голубой — независимые точки условия
COLOR_PLAYER_INDEPENDENT_POINT = "#1565C0"   # синий — независимые точки игрока
COLOR_DEPENDENT_POINT = "#000000"            # чёрный — все зависимые (пересечения) точки
COLOR_RED_TAINTED = "#D32F2F"                # красный — сложные построения и их потомки
COLOR_DARK_RED_MOVABLE = "#8B0000"           # тёмно-красный — подвижная точка на красном объекте

GEOGEBRA_COLORS: dict[str, str] = {
    "line_2p": "#212121",
    "segment_2p": "#212121",
    "ray_2p": "#212121",
    "circle_cp": "#212121",
    "circle_cr": "#212121",
    "angle_3p": "#2E7D32",
}

PALETTE_BY_NAME: dict[str, str] = {
    "black": "#212121",
    "blue": "#1565C0",
    "green": "#2E7D32",
    "orange": "#EF6C00",
    "purple": "#6A1B9A",
    "teal": "#00838F",
}

LABEL_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


class GeometryEngineError(Exception):
    """Базовая ошибка движка динамической геометрии."""


class TooCloseError(GeometryEngineError):
    """Независимые точки расположены ближе допустимого порога min_free_dist."""


class ToolNotAllowedError(GeometryEngineError):
    """Инструмент недоступен на текущем уровне."""


class ProtectedObjectError(GeometryEngineError):
    """Попытка удалить защищённый объект условия задачи."""


class InvalidConstructionError(GeometryEngineError):
    """Неверные родители, типы или вырожденное построение."""


@dataclass
class VisualStyle:
    color: str = "#212121"
    visible: bool = True
    always_hidden: bool = False
    hidden_pieces: list[str] = field(default_factory=list)
    stroke_width: float = 1.9

    def to_dict(self) -> dict[str, Any]:
        return {
            "color": self.color,
            "visible": self.visible,
            "always_hidden": self.always_hidden,
            "hidden_pieces": list(self.hidden_pieces),
            "stroke_width": self.stroke_width,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VisualStyle:
        raw_pieces = data.get("hidden_pieces")
        pieces = [str(p) for p in raw_pieces] if isinstance(raw_pieces, list) else []
        return cls(
            color=data.get("color", "#212121"),
            visible=bool(data.get("visible", True)),
            always_hidden=bool(data.get("always_hidden", False)),
            hidden_pieces=pieces,
            stroke_width=float(data.get("stroke_width", 1.9)),
        )


@dataclass
class GeoNode:
    id: ObjId
    kind: str
    parents: tuple[ObjId, ...] = ()
    params: dict[str, Any] = field(default_factory=dict)
    style: VisualStyle = field(default_factory=VisualStyle)
    owner: OwnerKind = "player"
    deletable: bool = True
    label: str = ""

    @property
    def is_free(self) -> bool:
        return self.kind == "free_point"

    @property
    def is_movable(self) -> bool:
        return self.kind in MOVABLE_POINT_KINDS

    @property
    def is_point(self) -> bool:
        return self.kind in POINT_KINDS

    @property
    def is_curve(self) -> bool:
        return self.kind in CURVE_KINDS

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "parents": list(self.parents),
            "params": dict(self.params),
            "style": self.style.to_dict(),
            "owner": self.owner,
            "deletable": self.deletable,
            "label": self.label,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GeoNode:
        return cls(
            id=data["id"],
            kind=data["kind"],
            parents=tuple(data.get("parents", ())),
            params=dict(data.get("params", {})),
            style=VisualStyle.from_dict(data.get("style", {})),
            owner=data.get("owner", "player"),
            deletable=bool(data.get("deletable", True)),
            label=data.get("label", ""),
        )


def _canonical_piece_key(piece_key: str) -> str:
    parts = piece_key.split(":")
    if len(parts) == 3 and parts[0] == "seg":
        a, b = sorted((parts[1], parts[2]))
        return f"seg:{a}:{b}"
    return piece_key


# ==============================================================================
# 3. Ядро сцены (иерархический DAG, транзитивная «краснота», пересчёт, удаление)
# ==============================================================================
class GeometryScene:
    """Граф зависимостей векторных геометрических объектов (полностью сериализуемый)."""

    def __init__(
        self,
        min_free_dist: float = 0.35,
        allowed_tools: tuple[str, ...] | list[str] | None = None,
        viewport: dict[str, float] | None = None,
    ) -> None:
        self.min_free_dist = float(min_free_dist)
        self.allowed_tools: list[str] = list(
            ALL_TOOLS if allowed_tools is None else allowed_tools
        )
        self.viewport: dict[str, float] = dict(viewport or DEFAULT_VIEWPORT)

        self.nodes: dict[ObjId, GeoNode] = {}
        self.order: list[ObjId] = []
        self.children: dict[ObjId, set[ObjId]] = {}
        self.values: dict[ObjId, GeomValue | None] = {}

        self._id_counter = 0
        self._rand_counter = 0
        self._undo_stack: list[dict[str, Any]] = []
        self._redo_stack: list[dict[str, Any]] = []
        self._max_history = 50

    def _capture_raw(self) -> dict[str, Any]:
        return {
            "nodes": [self.nodes[oid].to_dict() for oid in self.order],
            "id_counter": self._id_counter,
            "rand_counter": self._rand_counter,
        }

    def _restore_raw(self, raw: dict[str, Any]) -> None:
        self.nodes.clear()
        self.order.clear()
        self.children.clear()
        self.values.clear()
        self._id_counter = int(raw.get("id_counter", 0))
        self._rand_counter = int(raw.get("rand_counter", 0))
        for item in raw["nodes"]:
            node = GeoNode.from_dict(item)
            self.nodes[node.id] = node
            self.order.append(node.id)
            self.children[node.id] = set()
        for oid in self.order:
            for pid in self.nodes[oid].parents:
                if pid in self.children:
                    self.children[pid].add(oid)
        self.recompute()

    def _save_history(self) -> None:
        self._undo_stack.append(self._capture_raw())
        if len(self._undo_stack) > self._max_history:
            self._undo_stack.pop(0)
        self._redo_stack.clear()

    def undo(self) -> bool:
        if not self._undo_stack:
            return False
        self._redo_stack.append(self._capture_raw())
        self._restore_raw(self._undo_stack.pop())
        return True

    def redo(self) -> bool:
        if not self._redo_stack:
            return False
        self._undo_stack.append(self._capture_raw())
        self._restore_raw(self._redo_stack.pop())
        return True

    def clear_history(self) -> None:
        self._undo_stack.clear()
        self._redo_stack.clear()

    def _next_id(self, prefix: str) -> ObjId:
        self._id_counter += 1
        while f"{prefix}_{self._id_counter}" in self.nodes:
            self._id_counter += 1
        return f"{prefix}_{self._id_counter}"

    def _next_point_label(self) -> str:
        used = {
            n.label
            for n in self.nodes.values()
            if n.label and not n.style.always_hidden
        }
        idx = 0
        while True:
            letter = LABEL_ALPHABET[idx % len(LABEL_ALPHABET)]
            suffix = idx // len(LABEL_ALPHABET)
            cand = letter if suffix == 0 else f"{letter}{suffix}"
            if cand not in used:
                return cand
            idx += 1

    def _check_tool(self, tool_name: str, owner: OwnerKind) -> None:
        if owner != "system" and tool_name not in self.allowed_tools:
            raise ToolNotAllowedError(f"Инструмент '{tool_name}' недоступен на этом уровне.")

    def _require_node(self, obj_id: ObjId) -> GeoNode:
        if obj_id not in self.nodes:
            raise InvalidConstructionError(f"Объект '{obj_id}' не найден.")
        return self.nodes[obj_id]

    def _require_point(self, obj_id: ObjId) -> GeoNode:
        node = self._require_node(obj_id)
        if not node.is_point:
            raise InvalidConstructionError(f"Объект '{obj_id}' не является точкой.")
        return node

    def _require_curve(self, obj_id: ObjId) -> GeoNode:
        node = self._require_node(obj_id)
        if not node.is_curve:
            raise InvalidConstructionError(
                f"Объект '{obj_id}' не является прямой, лучом, отрезком или окружностью."
            )
        return node

    def _require_line_like(self, obj_id: ObjId) -> GeoNode:
        node = self._require_node(obj_id)
        if node.kind not in LINE_LIKE_KINDS:
            raise InvalidConstructionError(f"Объект '{obj_id}' не является прямой, лучом или отрезком.")
        return node

    def resolve_ref(self, ref: str) -> ObjId:
        if ref in self.nodes:
            return ref
        matches = [
            oid
            for oid in self.order
            if self.nodes[oid].label == ref and not self.nodes[oid].style.always_hidden
        ]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise InvalidConstructionError(f"Неоднозначная метка '{ref}': используйте ID.")
        raise InvalidConstructionError(f"Объект '{ref}' не найден.")

    def compute_tainted_map(self) -> dict[ObjId, bool]:
        """Вычисляет для каждого узла, является ли он «красным» (использует сложные построения)."""
        tainted: dict[ObjId, bool] = {}
        for oid in self.order:
            node = self.nodes[oid]
            if node.owner == "system":
                tainted[oid] = False
            elif node.kind in HELPER_MACRO_KINDS:
                tainted[oid] = True
            else:
                tainted[oid] = any(tainted.get(pid, False) for pid in node.parents)
        return tainted

    def effective_color(self, oid: ObjId, tainted: dict[ObjId, bool] | None = None) -> str:
        node = self.nodes[oid]
        t_map = self.compute_tainted_map() if tainted is None else tainted
        is_red = t_map.get(oid, False)
        if is_red:
            if node.kind == "point_on_object":
                return COLOR_DARK_RED_MOVABLE
            return COLOR_RED_TAINTED
        if node.is_point:
            if node.is_movable:
                return (
                    COLOR_SYSTEM_INDEPENDENT_POINT
                    if node.owner == "system"
                    else COLOR_PLAYER_INDEPENDENT_POINT
                )
            return COLOR_DEPENDENT_POINT
        return node.style.color

    def _free_points(self, exclude: ObjId | None = None) -> list[tuple[ObjId, PointVal]]:
        out: list[tuple[ObjId, PointVal]] = []
        for oid in self.order:
            if oid == exclude:
                continue
            node = self.nodes[oid]
            if node.is_free and not node.style.always_hidden:
                out.append((oid, PointVal(float(node.params["x"]), float(node.params["y"]))))
        return out

    def _check_free_distance(
        self, x: float, y: float, exclude: ObjId | None = None
    ) -> list[tuple[ObjId, PointVal, float]]:
        cand = PointVal(x, y)
        conflicts: list[tuple[ObjId, PointVal, float]] = []
        for oid, pt in self._free_points(exclude=exclude):
            d = dist(cand, pt)
            if d < self.min_free_dist - 1e-12:
                conflicts.append((oid, pt, d))
        return conflicts

    def _default_color(self, kind: str, owner: OwnerKind) -> str:
        if kind in POINT_KINDS:
            if kind in MOVABLE_POINT_KINDS:
                return (
                    COLOR_SYSTEM_INDEPENDENT_POINT
                    if owner == "system"
                    else COLOR_PLAYER_INDEPENDENT_POINT
                )
            return COLOR_DEPENDENT_POINT
        if kind in HELPER_MACRO_KINDS:
            return COLOR_RED_TAINTED
        return GEOGEBRA_COLORS.get(kind, "#212121")

    def _register_node(self, node: GeoNode, record_history: bool = True) -> ObjId:
        if node.kind not in ALL_KINDS:
            raise InvalidConstructionError(f"Неизвестный тип узла: {node.kind}")
        if node.id in self.nodes:
            raise InvalidConstructionError(f"Узел '{node.id}' уже существует.")
        for pid in node.parents:
            if pid not in self.nodes:
                raise InvalidConstructionError(f"Родитель '{pid}' не существует.")
        if record_history:
            self._save_history()
        self.nodes[node.id] = node
        self.order.append(node.id)
        self.children[node.id] = set()
        for pid in node.parents:
            self.children[pid].add(node.id)
        self.values[node.id] = self._eval_node(node)
        return node.id

    # --- Создание базовых примитивов ---
    def add_free_point(
        self,
        x: float,
        y: float,
        *,
        owner: OwnerKind = "player",
        deletable: bool = True,
        visible: bool = True,
        always_hidden: bool = False,
        color: str | None = None,
        label: str | None = None,
        node_id: ObjId | None = None,
        record_history: bool = True,
    ) -> ObjId:
        self._check_tool("free_point", owner)
        xf, yf = float(x), float(y)
        if not (math.isfinite(xf) and math.isfinite(yf)):
            raise InvalidConstructionError("Некорректное положение точки.")
        if not always_hidden and self._check_free_distance(xf, yf):
            raise TooCloseError(
                "Нельзя поставить независимую точку вплотную к другой независимой точке."
            )
        lbl = ("" if always_hidden else self._next_point_label()) if label is None else label
        oid = node_id or (lbl if lbl and lbl not in self.nodes else self._next_id("P"))
        return self._register_node(
            GeoNode(
                id=oid,
                kind="free_point",
                parents=(),
                params={"x": xf, "y": yf},
                style=VisualStyle(
                    color=color or self._default_color("free_point", owner),
                    visible=visible and not always_hidden,
                    always_hidden=always_hidden,
                ),
                owner=owner,
                deletable=deletable,
                label=lbl,
            ),
            record_history=record_history,
        )

    def add_random_free_point(
        self,
        *,
        owner: OwnerKind = "player",
        record_history: bool = True,
    ) -> ObjId:
        self._check_tool("free_point", owner)
        self._rand_counter += 1
        rng = random.Random(10007 * self._rand_counter + len(self.order) * 97)
        vp = self.viewport
        for _ in range(80):
            x = rng.uniform(vp["xmin"] + 1.0, vp["xmax"] - 1.0)
            y = rng.uniform(vp["ymin"] + 0.8, vp["ymax"] - 0.8)
            if not self._check_free_distance(x, y):
                return self.add_free_point(x, y, owner=owner, record_history=record_history)
        raise TooCloseError("На поле не нашлось свободного места для новой точки.")

    def add_line(
        self,
        p1_id: ObjId,
        p2_id: ObjId,
        *,
        owner: OwnerKind = "player",
        deletable: bool = True,
        visible: bool = True,
        always_hidden: bool = False,
        color: str | None = None,
        label: str = "",
        node_id: ObjId | None = None,
        record_history: bool = True,
    ) -> ObjId:
        self._check_tool("line_2p", owner)
        self._require_point(p1_id)
        self._require_point(p2_id)
        if p1_id == p2_id:
            raise InvalidConstructionError("Для прямой нужны две разные точки.")
        return self._register_node(
            GeoNode(
                id=node_id or self._next_id("L"),
                kind="line_2p",
                parents=(p1_id, p2_id),
                style=VisualStyle(
                    color=color or self._default_color("line_2p", owner),
                    visible=visible and not always_hidden,
                    always_hidden=always_hidden,
                ),
                owner=owner,
                deletable=deletable,
                label=label,
            ),
            record_history=record_history,
        )

    def add_segment(
        self,
        p1_id: ObjId,
        p2_id: ObjId,
        *,
        owner: OwnerKind = "player",
        deletable: bool = True,
        visible: bool = True,
        always_hidden: bool = False,
        color: str | None = None,
        label: str = "",
        node_id: ObjId | None = None,
        record_history: bool = True,
    ) -> ObjId:
        self._check_tool("segment_2p", owner)
        self._require_point(p1_id)
        self._require_point(p2_id)
        if p1_id == p2_id:
            raise InvalidConstructionError("Для отрезка нужны две разные точки.")
        return self._register_node(
            GeoNode(
                id=node_id or self._next_id("S"),
                kind="segment_2p",
                parents=(p1_id, p2_id),
                style=VisualStyle(
                    color=color or self._default_color("segment_2p", owner),
                    visible=visible and not always_hidden,
                    always_hidden=always_hidden,
                    stroke_width=2.0,
                ),
                owner=owner,
                deletable=deletable,
                label=label,
            ),
            record_history=record_history,
        )

    def add_ray(
        self,
        origin_id: ObjId,
        through_id: ObjId,
        *,
        owner: OwnerKind = "player",
        deletable: bool = True,
        visible: bool = True,
        always_hidden: bool = False,
        color: str | None = None,
        label: str = "",
        node_id: ObjId | None = None,
        record_history: bool = True,
    ) -> ObjId:
        self._check_tool("ray_2p", owner)
        self._require_point(origin_id)
        self._require_point(through_id)
        if origin_id == through_id:
            raise InvalidConstructionError("Для луча нужны две разные точки.")
        return self._register_node(
            GeoNode(
                id=node_id or self._next_id("R"),
                kind="ray_2p",
                parents=(origin_id, through_id),
                style=VisualStyle(
                    color=color or self._default_color("ray_2p", owner),
                    visible=visible and not always_hidden,
                    always_hidden=always_hidden,
                ),
                owner=owner,
                deletable=deletable,
                label=label,
            ),
            record_history=record_history,
        )

    def add_circle_cp(
        self,
        center_id: ObjId,
        on_circle_id: ObjId,
        *,
        owner: OwnerKind = "player",
        deletable: bool = True,
        visible: bool = True,
        always_hidden: bool = False,
        color: str | None = None,
        label: str = "",
        node_id: ObjId | None = None,
        record_history: bool = True,
    ) -> ObjId:
        self._check_tool("circle_cp", owner)
        self._require_point(center_id)
        self._require_point(on_circle_id)
        if center_id == on_circle_id:
            raise InvalidConstructionError("Центр и точка на окружности должны различаться.")
        return self._register_node(
            GeoNode(
                id=node_id or self._next_id("C"),
                kind="circle_cp",
                parents=(center_id, on_circle_id),
                style=VisualStyle(
                    color=color or self._default_color("circle_cp", owner),
                    visible=visible and not always_hidden,
                    always_hidden=always_hidden,
                ),
                owner=owner,
                deletable=deletable,
                label=label,
            ),
            record_history=record_history,
        )

    def add_circle_cr(
        self,
        center_id: ObjId,
        r1_id: ObjId,
        r2_id: ObjId,
        *,
        owner: OwnerKind = "player",
        deletable: bool = True,
        visible: bool = True,
        always_hidden: bool = False,
        color: str | None = None,
        label: str = "",
        node_id: ObjId | None = None,
        record_history: bool = True,
    ) -> ObjId:
        self._check_tool("circle_cr", owner)
        self._require_point(center_id)
        self._require_point(r1_id)
        self._require_point(r2_id)
        if r1_id == r2_id:
            raise InvalidConstructionError("Точки задания радиуса должны различаться.")
        return self._register_node(
            GeoNode(
                id=node_id or self._next_id("C"),
                kind="circle_cr",
                parents=(center_id, r1_id, r2_id),
                style=VisualStyle(
                    color=color or self._default_color("circle_cr", owner),
                    visible=visible and not always_hidden,
                    always_hidden=always_hidden,
                ),
                owner=owner,
                deletable=deletable,
                label=label,
            ),
            record_history=record_history,
        )

    # --- Сложные (вспомогательные, «красные») геометрические построения ---
    def add_midpoint(
        self,
        p1_id: ObjId,
        p2_id: ObjId,
        *,
        owner: OwnerKind = "player",
        deletable: bool = True,
        visible: bool = True,
        label: str | None = None,
        node_id: ObjId | None = None,
        record_history: bool = True,
    ) -> ObjId:
        self._check_tool("midpoint", owner)
        self._require_point(p1_id)
        self._require_point(p2_id)
        if p1_id == p2_id:
            raise InvalidConstructionError("Для середины нужны две разные точки.")
        lbl = self._next_point_label() if label is None else label
        oid = node_id or (lbl if lbl and lbl not in self.nodes else self._next_id("M"))
        return self._register_node(
            GeoNode(
                id=oid,
                kind="midpoint",
                parents=(p1_id, p2_id),
                style=VisualStyle(color=COLOR_RED_TAINTED, visible=visible),
                owner=owner,
                deletable=deletable,
                label=lbl,
            ),
            record_history=record_history,
        )

    def add_perp_bisector(
        self,
        p1_id: ObjId,
        p2_id: ObjId,
        *,
        owner: OwnerKind = "player",
        deletable: bool = True,
        visible: bool = True,
        node_id: ObjId | None = None,
        record_history: bool = True,
    ) -> ObjId:
        self._check_tool("perp_bisector", owner)
        self._require_point(p1_id)
        self._require_point(p2_id)
        if p1_id == p2_id:
            raise InvalidConstructionError("Для серединного перпендикуляра нужны две разные точки.")
        return self._register_node(
            GeoNode(
                id=node_id or self._next_id("PB"),
                kind="perp_bisector",
                parents=(p1_id, p2_id),
                style=VisualStyle(color=COLOR_RED_TAINTED, visible=visible),
                owner=owner,
                deletable=deletable,
            ),
            record_history=record_history,
        )

    def add_perp_line(
        self,
        p_id: ObjId,
        line_id: ObjId,
        *,
        owner: OwnerKind = "player",
        deletable: bool = True,
        visible: bool = True,
        node_id: ObjId | None = None,
        record_history: bool = True,
    ) -> ObjId:
        self._check_tool("perp_line", owner)
        self._require_point(p_id)
        self._require_line_like(line_id)
        return self._register_node(
            GeoNode(
                id=node_id or self._next_id("PL"),
                kind="perp_line",
                parents=(p_id, line_id),
                style=VisualStyle(color=COLOR_RED_TAINTED, visible=visible),
                owner=owner,
                deletable=deletable,
            ),
            record_history=record_history,
        )

    def add_parallel_line(
        self,
        p_id: ObjId,
        line_id: ObjId,
        *,
        owner: OwnerKind = "player",
        deletable: bool = True,
        visible: bool = True,
        node_id: ObjId | None = None,
        record_history: bool = True,
    ) -> ObjId:
        self._check_tool("parallel_line", owner)
        self._require_point(p_id)
        self._require_line_like(line_id)
        return self._register_node(
            GeoNode(
                id=node_id or self._next_id("PR"),
                kind="parallel_line",
                parents=(p_id, line_id),
                style=VisualStyle(color=COLOR_RED_TAINTED, visible=visible),
                owner=owner,
                deletable=deletable,
            ),
            record_history=record_history,
        )

    def add_angle_bisector(
        self,
        p1_id: ObjId,
        vertex_id: ObjId,
        p2_id: ObjId,
        *,
        owner: OwnerKind = "player",
        deletable: bool = True,
        visible: bool = True,
        node_id: ObjId | None = None,
        record_history: bool = True,
    ) -> ObjId:
        self._check_tool("angle_bisector", owner)
        self._require_point(p1_id)
        self._require_point(vertex_id)
        self._require_point(p2_id)
        if len({p1_id, vertex_id, p2_id}) < 3:
            raise InvalidConstructionError("Для биссектрисы нужны три разные точки.")
        return self._register_node(
            GeoNode(
                id=node_id or self._next_id("AB"),
                kind="angle_bisector",
                parents=(p1_id, vertex_id, p2_id),
                style=VisualStyle(color=COLOR_RED_TAINTED, visible=visible),
                owner=owner,
                deletable=deletable,
            ),
            record_history=record_history,
        )

    def add_circumcircle(
        self,
        p1_id: ObjId,
        p2_id: ObjId,
        p3_id: ObjId,
        *,
        owner: OwnerKind = "player",
        deletable: bool = True,
        visible: bool = True,
        node_id: ObjId | None = None,
        record_history: bool = True,
    ) -> ObjId:
        self._check_tool("circumcircle", owner)
        self._require_point(p1_id)
        self._require_point(p2_id)
        self._require_point(p3_id)
        if len({p1_id, p2_id, p3_id}) < 3:
            raise InvalidConstructionError("Для описанной окружности нужны три разные точки.")
        return self._register_node(
            GeoNode(
                id=node_id or self._next_id("CC"),
                kind="circumcircle",
                parents=(p1_id, p2_id, p3_id),
                style=VisualStyle(color=COLOR_RED_TAINTED, visible=visible),
                owner=owner,
                deletable=deletable,
            ),
            record_history=record_history,
        )

    def add_incircle(
        self,
        p1_id: ObjId,
        p2_id: ObjId,
        p3_id: ObjId,
        *,
        owner: OwnerKind = "player",
        deletable: bool = True,
        visible: bool = True,
        node_id: ObjId | None = None,
        record_history: bool = True,
    ) -> ObjId:
        self._check_tool("incircle", owner)
        self._require_point(p1_id)
        self._require_point(p2_id)
        self._require_point(p3_id)
        if len({p1_id, p2_id, p3_id}) < 3:
            raise InvalidConstructionError("Для вписанной окружности нужны три разные точки.")
        return self._register_node(
            GeoNode(
                id=node_id or self._next_id("IC"),
                kind="incircle",
                parents=(p1_id, p2_id, p3_id),
                style=VisualStyle(color=COLOR_RED_TAINTED, visible=visible),
                owner=owner,
                deletable=deletable,
            ),
            record_history=record_history,
        )

    # --- Пересечения (включая «очищение» красной точки при пересечении некрасных фигур) ---
    def add_intersection(
        self,
        obj1_id: ObjId,
        obj2_id: ObjId,
        branch: int = 0,
        *,
        owner: OwnerKind = "player",
        deletable: bool = True,
        visible: bool = True,
        always_hidden: bool = False,
        color: str | None = None,
        label: str | None = None,
        node_id: ObjId | None = None,
        record_history: bool = True,
    ) -> ObjId:
        self._check_tool("intersect", owner)
        self._require_curve(obj1_id)
        self._require_curve(obj2_id)
        if obj1_id == obj2_id:
            raise InvalidConstructionError("Для пересечения нужны две разные фигуры.")
        if branch not in (0, 1):
            raise InvalidConstructionError("Неверная ветка пересечения.")
        lbl = ("" if always_hidden else self._next_point_label()) if label is None else label
        oid = node_id or (lbl if lbl and lbl not in self.nodes else self._next_id("I"))
        return self._register_node(
            GeoNode(
                id=oid,
                kind="intersect",
                parents=(obj1_id, obj2_id),
                params={"branch": branch},
                style=VisualStyle(
                    color=color or self._default_color("intersect", owner),
                    visible=visible and not always_hidden,
                    always_hidden=always_hidden,
                ),
                owner=owner,
                deletable=deletable,
                label=lbl,
            ),
            record_history=record_history,
        )

    def _rebind_point_to_clean_intersection(
        self, point_id: ObjId, obj1_id: ObjId, obj2_id: ObjId, branch: int
    ) -> None:
        """Перепривязывает красную точку к пересечению двух некрасных фигур с сохранением DAG-порядка."""
        node = self.nodes[point_id]
        deps = set(self.get_dependents(point_id))
        if obj1_id in deps or obj2_id in deps:
            return  # защита от цикла

        for old_pid in node.parents:
            if old_pid in self.children:
                self.children[old_pid].discard(point_id)

        node.kind = "intersect"
        node.parents = (obj1_id, obj2_id)
        node.params = {"branch": branch}
        node.style.color = COLOR_DEPENDENT_POINT
        self.children[obj1_id].add(point_id)
        self.children[obj2_id].add(point_id)

        # Переносим поддерево deps в конец order (после обоих родителей obj1_id и obj2_id)
        kept = [oid for oid in self.order if oid not in deps]
        moved = [oid for oid in self.order if oid in deps]
        self.order = kept + moved
        self.recompute()

    def add_intersection_near(
        self,
        obj1_id: ObjId,
        obj2_id: ObjId,
        hint_x: float,
        hint_y: float,
        *,
        owner: OwnerKind = "player",
        record_history: bool = True,
        reuse_existing: bool = False,
    ) -> ObjId:
        self._check_tool("intersect", owner)
        self._require_curve(obj1_id)
        self._require_curve(obj2_id)
        if obj1_id == obj2_id:
            raise InvalidConstructionError("Для пересечения нужны две разные фигуры.")
        v1 = self.values.get(obj1_id)
        v2 = self.values.get(obj2_id)
        if v1 is None or v2 is None:
            raise InvalidConstructionError("Одна из фигур сейчас не существует.")
        pts = intersect_pair(v1, v2)  # type: ignore[arg-type]
        hint = PointVal(hint_x, hint_y)
        candidates = [(b, pts[b], dist(pts[b], hint)) for b in (0, 1) if pts[b] is not None]
        if not candidates:
            raise InvalidConstructionError("Выбранные фигуры не пересекаются.")
        best_branch, best_pt, _ = min(candidates, key=lambda item: item[2])

        tainted = self.compute_tainted_map()
        both_clean = not tainted.get(obj1_id, False) and not tainted.get(obj2_id, False)

        for oid in self.order:
            n = self.nodes[oid]
            if n.is_point and not n.style.always_hidden and n.style.visible:
                val = self.values.get(oid)
                if isinstance(val, PointVal) and dist(val, best_pt) < 1e-4:
                    # Если точка была красной, а пересекаются две некрасные фигуры — очищаем её!
                    if tainted.get(oid, False) and both_clean:
                        if record_history:
                            self._save_history()
                        self._rebind_point_to_clean_intersection(oid, obj1_id, obj2_id, best_branch)
                        return oid
                    if reuse_existing:
                        return oid
                    if n.kind == "intersect" and set(n.parents) == {obj1_id, obj2_id}:
                        raise InvalidConstructionError(
                            f"Точка пересечения {n.label or oid} уже отмечена."
                        )

        return self.add_intersection(
            obj1_id,
            obj2_id,
            branch=best_branch,
            owner=owner,
            record_history=record_history,
        )

    def add_intersections_auto(
        self,
        obj1_id: ObjId,
        obj2_id: ObjId,
        *,
        owner: OwnerKind = "player",
        labels: list[str] | None = None,
        record_history: bool = True,
    ) -> list[ObjId]:
        self._check_tool("intersect", owner)
        self._require_curve(obj1_id)
        self._require_curve(obj2_id)
        if obj1_id == obj2_id:
            raise InvalidConstructionError("Для пересечения нужны две разные фигуры.")
        v1 = self.values.get(obj1_id)
        v2 = self.values.get(obj2_id)
        if v1 is None or v2 is None:
            raise InvalidConstructionError("Одна из фигур сейчас не существует.")
        pts = intersect_pair(v1, v2)  # type: ignore[arg-type]
        branches = [b for b in (0, 1) if pts[b] is not None]
        if not branches:
            raise InvalidConstructionError("Фигуры не пересекаются.")
        if record_history:
            self._save_history()
        created: list[ObjId] = []
        for idx, b in enumerate(branches):
            lbl = labels[idx] if labels and idx < len(labels) else None
            created.append(
                self.add_intersection(
                    obj1_id,
                    obj2_id,
                    branch=b,
                    owner=owner,
                    label=lbl,
                    record_history=False,
                )
            )
        return created

    def add_point_on_object(
        self,
        curve_id: ObjId,
        x: float | None = None,
        y: float | None = None,
        *,
        owner: OwnerKind = "player",
        deletable: bool = True,
        visible: bool = True,
        always_hidden: bool = False,
        label: str | None = None,
        node_id: ObjId | None = None,
        record_history: bool = True,
    ) -> ObjId:
        self._check_tool("point_on_object", owner)
        self._require_curve(curve_id)
        curve_val = self.values.get(curve_id)
        if curve_val is None:
            raise InvalidConstructionError("Родительская фигура вырождена.")

        if x is None or y is None:
            self._rand_counter += 1
            rng = random.Random(7919 * self._rand_counter + len(self.order) * 31)
            if isinstance(curve_val, SegmentVal):
                param = rng.uniform(0.2, 0.8)
            elif isinstance(curve_val, CircleVal):
                param = rng.uniform(0.0, TAU)
            elif isinstance(curve_val, RayVal):
                param = rng.uniform(0.8, 3.0)
            else:
                param = rng.uniform(-2.0, 2.0)
        else:
            param = project_param_on_curve(curve_val, PointVal(float(x), float(y)))  # type: ignore[arg-type]

        lbl = ("" if always_hidden else self._next_point_label()) if label is None else label
        oid = node_id or (lbl if lbl and lbl not in self.nodes else self._next_id("D"))
        return self._register_node(
            GeoNode(
                id=oid,
                kind="point_on_object",
                parents=(curve_id,),
                params={"param": float(param)},
                style=VisualStyle(
                    color=self._default_color("point_on_object", owner),
                    visible=visible and not always_hidden,
                    always_hidden=always_hidden,
                ),
                owner=owner,
                deletable=deletable,
                label=lbl,
            ),
            record_history=record_history,
        )

    def add_angle(
        self,
        p1_id: ObjId,
        vertex_id: ObjId,
        p2_id: ObjId,
        *,
        owner: OwnerKind = "player",
        deletable: bool = True,
        visible: bool = True,
        always_hidden: bool = False,
        color: str | None = None,
        label: str = "",
        node_id: ObjId | None = None,
        record_history: bool = True,
    ) -> ObjId:
        self._check_tool("angle_3p", owner)
        self._require_point(p1_id)
        self._require_point(vertex_id)
        self._require_point(p2_id)
        if len({p1_id, vertex_id, p2_id}) < 3:
            raise InvalidConstructionError("Для угла нужны три разные точки.")
        return self._register_node(
            GeoNode(
                id=node_id or self._next_id("A"),
                kind="angle_3p",
                parents=(p1_id, vertex_id, p2_id),
                style=VisualStyle(
                    color=color or self._default_color("angle_3p", owner),
                    visible=visible and not always_hidden,
                    always_hidden=always_hidden,
                ),
                owner=owner,
                deletable=deletable,
                label=label,
            ),
            record_history=record_history,
        )

    def add_polygon_edges(
        self,
        point_ids: list[ObjId],
        *,
        owner: OwnerKind = "player",
        deletable: bool = True,
        visible: bool = True,
        color: str | None = None,
        record_history: bool = True,
    ) -> list[ObjId]:
        self._check_tool("polygon", owner)
        if len(point_ids) < 3:
            raise InvalidConstructionError("Для многоугольника нужно минимум 3 точки.")
        for pid in point_ids:
            self._require_point(pid)
        if len(set(point_ids)) != len(point_ids):
            raise InvalidConstructionError("Вершины не должны повторяться.")
        if record_history:
            self._save_history()
        out: list[ObjId] = []
        n = len(point_ids)
        for i in range(n):
            out.append(
                self.add_segment(
                    point_ids[i],
                    point_ids[(i + 1) % n],
                    owner=owner,
                    deletable=deletable,
                    visible=visible,
                    color=color,
                    record_history=False,
                )
            )
        return out

    # --- Перемещение свободных точек И подвижных точек на объектах ---
    def move_point(
        self,
        point_id: ObjId,
        x: float,
        y: float,
        *,
        record_history: bool = True,
    ) -> tuple[bool, PointVal]:
        node = self._require_node(point_id)
        tx, ty = float(x), float(y)
        if not (math.isfinite(tx) and math.isfinite(ty)):
            raise InvalidConstructionError("Некорректное положение точки.")

        if node.kind == "point_on_object":
            curve_id = node.parents[0]
            curve_val = self.values.get(curve_id)
            if curve_val is None:
                raise InvalidConstructionError("Родительская фигура сейчас не существует.")
            new_param = project_param_on_curve(curve_val, PointVal(tx, ty))  # type: ignore[arg-type]
            old_param = float(node.params.get("param", 0.0))
            if abs(new_param - old_param) < 1e-9:
                pt = point_from_curve_param(curve_val, old_param)  # type: ignore[arg-type]
                return False, pt
            if record_history:
                self._save_history()
            node.params["param"] = new_param
            self.recompute()
            res = self.values.get(point_id)
            return True, res if isinstance(res, PointVal) else PointVal(tx, ty)

        if not node.is_free:
            raise InvalidConstructionError(
                f"Точка '{node.label or point_id}' однозначно задана построением и не перемещается вручную."
            )

        old_pt = PointVal(float(node.params["x"]), float(node.params["y"]))
        conflicts = self._check_free_distance(tx, ty, exclude=point_id)
        new_x, new_y = tx, ty

        if conflicts:
            _, blocker, d = min(conflicts, key=lambda item: item[2])
            if d > EPS:
                ux, uy = (tx - blocker.x) / d, (ty - blocker.y) / d
            else:
                od = dist(old_pt, blocker)
                ux, uy = (
                    ((old_pt.x - blocker.x) / od, (old_pt.y - blocker.y) / od)
                    if od > EPS
                    else (1.0, 0.0)
                )
            push_r = self.min_free_dist + 1e-4
            new_x = blocker.x + ux * push_r
            new_y = blocker.y + uy * push_r
            if self._check_free_distance(new_x, new_y, exclude=point_id):
                return False, old_pt

        if abs(new_x - old_pt.x) < 1e-12 and abs(new_y - old_pt.y) < 1e-12:
            return False, old_pt

        if record_history:
            self._save_history()
        node.params["x"] = new_x
        node.params["y"] = new_y
        self.recompute()
        return True, PointVal(new_x, new_y)

    def move_free_point(
        self, point_id: ObjId, x: float, y: float, *, record_history: bool = True
    ) -> tuple[bool, PointVal]:
        return self.move_point(point_id, x, y, record_history=record_history)

    # --- Покраска (ТОЛЬКО фигуры, НЕ точки и НЕ красные вспомогательные объекты) ---
    def set_color(
        self, obj_id: ObjId, color: str, *, owner: OwnerKind = "player"
    ) -> str:
        self._check_tool("color", owner)
        node = self._require_node(obj_id)
        if node.style.always_hidden:
            raise InvalidConstructionError("Служебный объект нельзя перекрасить.")
        if node.is_point:
            raise InvalidConstructionError("Цвет точек фиксирован и не изменяется.")
        if self.compute_tainted_map().get(obj_id, False):
            raise InvalidConstructionError("Вспомогательные (красные) построения нельзя перекрашивать.")
        resolved = PALETTE_BY_NAME.get(color.lower(), color)
        if re.fullmatch(r"[0-9a-fA-F]{6}", resolved):
            resolved = f"#{resolved}"
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", resolved):
            raise InvalidConstructionError("Некорректный цвет.")
        self._save_history()
        node.style.color = resolved
        return resolved

    # --- Каскадное удаление ---
    def get_dependents(self, obj_id: ObjId) -> list[ObjId]:
        self._require_node(obj_id)
        visited: set[ObjId] = {obj_id}
        queue: deque[ObjId] = deque([obj_id])
        while queue:
            cur = queue.popleft()
            for child in self.children.get(cur, ()):
                if child not in visited:
                    visited.add(child)
                    queue.append(child)
        return [oid for oid in self.order if oid in visited]

    def delete(
        self,
        obj_id: ObjId,
        *,
        force: bool = False,
        owner: OwnerKind = "player",
    ) -> list[ObjId]:
        self._check_tool("delete", owner)
        to_remove = self.get_dependents(obj_id)
        if not force:
            if any(not self.nodes[oid].deletable for oid in to_remove):
                raise ProtectedObjectError("Объект условия задачи нельзя удалить.")
        self._save_history()
        remove_set = set(to_remove)
        for oid in self.order:
            if oid in remove_set:
                continue
            pieces = self.nodes[oid].style.hidden_pieces
            if pieces:
                kept = [
                    pk
                    for pk in pieces
                    if not any(tok in remove_set for tok in pk.split(":")[1:])
                ]
                self.nodes[oid].style.hidden_pieces = kept

        for oid in to_remove:
            node = self.nodes.pop(oid)
            self.values.pop(oid, None)
            self.children.pop(oid, None)
            for pid in node.parents:
                if pid in self.children:
                    self.children[pid].discard(oid)
        self.order = [oid for oid in self.order if oid not in remove_set]
        return to_remove

    # --- Единое скрытие и открытие (стабильное: учитывает все не-always_hidden точки) ---
    def incident_points_on_curve(self, curve_id: ObjId) -> list[tuple[ObjId, PointVal, float]]:
        curve_val = self.values.get(curve_id)
        if not isinstance(curve_val, (LineVal, RayVal, SegmentVal, CircleVal)):
            return []

        raw: list[tuple[ObjId, PointVal, float]] = []
        for oid in self.order:
            node = self.nodes[oid]
            if not node.is_point or node.style.always_hidden:
                continue
            pval = self.values.get(oid)
            if not isinstance(pval, PointVal):
                continue
            if curve_val.distance_to(pval) <= INCIDENT_TOL:
                param = (
                    curve_val.angle_of(pval)
                    if isinstance(curve_val, CircleVal)
                    else curve_val.project_t(pval)
                )
                raw.append((oid, pval, param))

        raw.sort(key=lambda item: item[2])
        dedup: list[tuple[ObjId, PointVal, float]] = []
        for item in raw:
            if not dedup or dist(dedup[-1][1], item[1]) > 1e-4:
                dedup.append(item)
        if (
            isinstance(curve_val, CircleVal)
            and len(dedup) >= 2
            and dist(dedup[0][1], dedup[-1][1]) <= 1e-4
        ):
            dedup.pop()
        return dedup

    def hide_object_or_piece(
        self,
        obj_id: ObjId,
        piece_key: str | None = None,
        *,
        owner: OwnerKind = "player",
        record_history: bool = True,
    ) -> str:
        self._check_tool("hide", owner)
        node = self._require_node(obj_id)
        if node.style.always_hidden:
            raise InvalidConstructionError("Служебный объект уже скрыт.")
        if record_history:
            self._save_history()

        if not node.is_curve or not piece_key or piece_key == "whole":
            node.style.visible = False
            node.style.hidden_pieces.clear()
            return "whole"

        canon = _canonical_piece_key(piece_key)
        if canon not in node.style.hidden_pieces:
            node.style.hidden_pieces.append(canon)
        # Если скрыты все текущие участки кривой — переводим в visible=False целиком
        all_keys = {
            _canonical_piece_key(p["piece_key"])
            for p in _partition_curve(node, self.values.get(obj_id), self)
        }
        if all_keys and all_keys.issubset({_canonical_piece_key(k) for k in node.style.hidden_pieces}):
            node.style.visible = False
            node.style.hidden_pieces.clear()
            return "whole"
        return canon

    def show_object_or_piece(
        self,
        obj_id: ObjId,
        piece_key: str | None = None,
        *,
        owner: OwnerKind = "player",
        record_history: bool = True,
    ) -> str:
        self._check_tool("show", owner)
        node = self._require_node(obj_id)
        if node.style.always_hidden:
            raise InvalidConstructionError("Служебный объект условия нельзя открыть.")
        if record_history:
            self._save_history()

        if not node.style.visible:
            node.style.visible = True
            if piece_key and piece_key != "whole" and node.is_curve:
                all_keys = [
                    _canonical_piece_key(p["piece_key"])
                    for p in _partition_curve(node, self.values.get(obj_id), self)
                ]
                canon = _canonical_piece_key(piece_key)
                node.style.hidden_pieces = [k for k in all_keys if k != canon and k != "whole"]
                return canon
            node.style.hidden_pieces.clear()
            return "whole"

        if piece_key and piece_key != "whole":
            canon = _canonical_piece_key(piece_key)
            node.style.hidden_pieces = [
                k for k in node.style.hidden_pieces if _canonical_piece_key(k) != canon
            ]
            return canon

        node.style.hidden_pieces.clear()
        return "whole"

    # --- Пересчёт всего графа ---
    def recompute(self) -> None:
        for oid in self.order:
            self.values[oid] = self._eval_node(self.nodes[oid])

    def _eval_node(self, node: GeoNode) -> GeomValue | None:
        k = node.kind
        if k == "free_point":
            return PointVal(float(node.params["x"]), float(node.params["y"]))
        pvals = [self.values.get(pid) for pid in node.parents]
        if any(v is None for v in pvals):
            return None
        if k == "line_2p":
            return make_line(pvals[0], pvals[1])  # type: ignore[arg-type]
        if k == "segment_2p":
            return make_segment(pvals[0], pvals[1])  # type: ignore[arg-type]
        if k == "ray_2p":
            return make_ray(pvals[0], pvals[1])  # type: ignore[arg-type]
        if k == "circle_cp":
            return make_circle_cp(pvals[0], pvals[1])  # type: ignore[arg-type]
        if k == "circle_cr":
            return make_circle_cr(pvals[0], pvals[1], pvals[2])  # type: ignore[arg-type]
        if k == "midpoint":
            return make_midpoint(pvals[0], pvals[1])  # type: ignore[arg-type]
        if k == "perp_bisector":
            return make_perp_bisector(pvals[0], pvals[1])  # type: ignore[arg-type]
        if k == "perp_line":
            return make_perp_line(pvals[0], pvals[1])  # type: ignore[arg-type]
        if k == "parallel_line":
            return make_parallel_line(pvals[0], pvals[1])  # type: ignore[arg-type]
        if k == "angle_bisector":
            return make_angle_bisector(pvals[0], pvals[1], pvals[2])  # type: ignore[arg-type]
        if k == "circumcircle":
            return make_circumcircle(pvals[0], pvals[1], pvals[2])  # type: ignore[arg-type]
        if k == "incircle":
            return make_incircle(pvals[0], pvals[1], pvals[2])  # type: ignore[arg-type]
        if k == "angle_3p":
            return make_angle(pvals[0], pvals[1], pvals[2])  # type: ignore[arg-type]
        if k == "point_on_object":
            return point_from_curve_param(pvals[0], float(node.params["param"]))  # type: ignore[arg-type]
        if k == "intersect":
            p0, p1 = intersect_pair(pvals[0], pvals[1])  # type: ignore[arg-type]
            return p0 if int(node.params.get("branch", 0)) == 0 else p1
        return None

    # --- Сериализация ---
    def to_dict(self) -> dict[str, Any]:
        return {
            "min_free_dist": self.min_free_dist,
            "allowed_tools": list(self.allowed_tools),
            "viewport": dict(self.viewport),
            "id_counter": self._id_counter,
            "rand_counter": self._rand_counter,
            "nodes": [self.nodes[oid].to_dict() for oid in self.order],
            "undo_stack": copy.deepcopy(self._undo_stack),
            "redo_stack": copy.deepcopy(self._redo_stack),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GeometryScene:
        scene = cls(
            min_free_dist=float(data.get("min_free_dist", 0.35)),
            allowed_tools=data.get("allowed_tools"),
            viewport=data.get("viewport"),
        )
        scene._restore_raw(
            {
                "nodes": data.get("nodes", []),
                "id_counter": int(data.get("id_counter", len(data.get("nodes", [])))),
                "rand_counter": int(data.get("rand_counter", 0)),
            }
        )
        scene._undo_stack = copy.deepcopy(data.get("undo_stack", []))
        scene._redo_stack = copy.deepcopy(data.get("redo_stack", []))
        return scene

    def clone(self) -> GeometryScene:
        return GeometryScene.from_dict(self.to_dict())


# ==============================================================================
# 4. Разбиение кривых и декларативный дескриптор
# ==============================================================================
def _partition_curve(
    node: GeoNode,
    val: GeomValue | None,
    scene: GeometryScene,
) -> list[dict[str, Any]]:
    if not isinstance(val, (LineVal, RayVal, SegmentVal, CircleVal)):
        return []

    inc = scene.incident_points_on_curve(node.id)

    if isinstance(val, LineVal):
        if not inc:
            seg = _clip_parametric_line_to_box(val.p0, val.dx, val.dy, None, None, INFINITE_CLIP_BOX)
            return [{"kind": "line", "a": seg[0], "b": seg[1], "piece_key": "whole"}] if seg else []
        pieces: list[dict[str, Any]] = []
        p0_id, _, t0 = inc[0]
        s_neg = _clip_parametric_line_to_box(val.p0, val.dx, val.dy, None, t0, INFINITE_CLIP_BOX)
        if s_neg:
            pieces.append({"kind": "line", "a": s_neg[0], "b": s_neg[1], "piece_key": f"ray_neg:{p0_id}"})
        for i in range(len(inc) - 1):
            a_id, pa, _ = inc[i]
            b_id, pb, _ = inc[i + 1]
            pieces.append({
                "kind": "line",
                "a": pa,
                "b": pb,
                "piece_key": _canonical_piece_key(f"seg:{a_id}:{b_id}"),
            })
        pl_id, _, tl = inc[-1]
        s_pos = _clip_parametric_line_to_box(val.p0, val.dx, val.dy, tl, None, INFINITE_CLIP_BOX)
        if s_pos:
            pieces.append({"kind": "line", "a": s_pos[0], "b": s_pos[1], "piece_key": f"ray_pos:{pl_id}"})
        return pieces

    if isinstance(val, RayVal):
        if len(inc) <= 1:
            seg = _clip_parametric_line_to_box(val.origin, val.dx, val.dy, 0.0, None, INFINITE_CLIP_BOX)
            return [{"kind": "line", "a": seg[0], "b": seg[1], "piece_key": "whole"}] if seg else []
        pieces = []
        for i in range(len(inc) - 1):
            a_id, pa, _ = inc[i]
            b_id, pb, _ = inc[i + 1]
            pieces.append({
                "kind": "line",
                "a": pa,
                "b": pb,
                "piece_key": _canonical_piece_key(f"seg:{a_id}:{b_id}"),
            })
        pl_id, _, tl = inc[-1]
        s_pos = _clip_parametric_line_to_box(val.origin, val.dx, val.dy, tl, None, INFINITE_CLIP_BOX)
        if s_pos:
            pieces.append({"kind": "line", "a": s_pos[0], "b": s_pos[1], "piece_key": f"ray_pos:{pl_id}"})
        return pieces

    if isinstance(val, SegmentVal):
        if len(inc) <= 2:
            return [{"kind": "line", "a": val.a, "b": val.b, "piece_key": "whole"}]
        pieces = []
        for i in range(len(inc) - 1):
            a_id, pa, _ = inc[i]
            b_id, pb, _ = inc[i + 1]
            pieces.append({
                "kind": "line",
                "a": pa,
                "b": pb,
                "piece_key": _canonical_piece_key(f"seg:{a_id}:{b_id}"),
            })
        return pieces

    if len(inc) <= 1:
        return [{"kind": "circle", "center": val.center, "r": val.radius, "piece_key": "whole"}]
    pieces = []
    n = len(inc)
    for i in range(n):
        a_id, _, ang1 = inc[i]
        b_id, _, ang2 = inc[(i + 1) % n]
        sweep = (ang2 - ang1) % TAU
        if sweep < EPS:
            continue
        pieces.append({
            "kind": "arc",
            "center": val.center,
            "r": val.radius,
            "start_angle": ang1,
            "sweep_angle": sweep,
            "piece_key": f"arc:{a_id}:{b_id}",
        })
    return pieces


def _emit_curve_primitives(
    node: GeoNode,
    val: CurveVal,
    scene: GeometryScene,
    tainted: dict[ObjId, bool],
) -> list[dict[str, Any]]:
    if node.style.always_hidden:
        return []
    base_hidden = not node.style.visible
    hidden_set = {_canonical_piece_key(k) for k in node.style.hidden_pieces}
    pieces = _partition_curve(node, val, scene)
    eff_color = scene.effective_color(node.id, tainted)
    out: list[dict[str, Any]] = []

    for piece in pieces:
        pk = piece["piece_key"]
        is_hidden = base_hidden or (pk in hidden_set)
        stroke = "#9E9E9E" if is_hidden else eff_color
        opacity = 0.65 if is_hidden else 1.0
        sw = node.style.stroke_width

        if piece["kind"] == "line":
            a: PointVal = piece["a"]
            b: PointVal = piece["b"]
            out.append({
                "primitive": "line",
                "id": node.id,
                "piece_key": pk,
                "x1": round(a.x, 5),
                "y1": round(a.y, 5),
                "x2": round(b.x, 5),
                "y2": round(b.y, 5),
                "stroke": stroke,
                "stroke_width": sw,
                "dashed": is_hidden,
                "opacity": opacity,
                "hidden_part": is_hidden,
            })
        elif piece["kind"] == "circle":
            c: PointVal = piece["center"]
            out.append({
                "primitive": "circle",
                "id": node.id,
                "piece_key": pk,
                "cx": round(c.x, 5),
                "cy": round(c.y, 5),
                "r": round(piece["r"], 5),
                "stroke": stroke,
                "stroke_width": sw,
                "fill": "none",
                "dashed": is_hidden,
                "opacity": opacity,
                "hidden_part": is_hidden,
            })
        elif piece["kind"] == "arc":
            c = piece["center"]
            sa = piece["start_angle"]
            swp = piece["sweep_angle"]
            out.append({
                "primitive": "arc",
                "id": node.id,
                "piece_key": pk,
                "cx": round(c.x, 5),
                "cy": round(c.y, 5),
                "r": round(piece["r"], 5),
                "start_angle": round(sa, 5),
                "end_angle": round(sa + swp, 5),
                "sweep_angle": round(swp, 5),
                "stroke": stroke,
                "stroke_width": sw,
                "dashed": is_hidden,
                "opacity": opacity,
                "hidden_part": is_hidden,
            })
    return out


def get_display_descriptor(
    scene: GeometryScene,
    *,
    show_hidden: bool = False,
    viewport: dict[str, float] | None = None,
) -> dict[str, Any]:
    vp = dict(viewport or scene.viewport)
    tainted = scene.compute_tainted_map()
    primitives: list[dict[str, Any]] = []
    objects_meta: list[dict[str, Any]] = []
    dag_nodes: list[dict[str, Any]] = []

    for oid in scene.order:
        node = scene.nodes[oid]
        val = scene.values.get(oid)
        eff_col = scene.effective_color(oid, tainted)

        dag_nodes.append({
            "id": node.id,
            "kind": node.kind,
            "parents": list(node.parents),
            "params": dict(node.params),
            "color": node.style.color,
            "stroke_width": node.style.stroke_width,
            "visible": node.style.visible,
            "always_hidden": node.style.always_hidden,
            "hidden_pieces": list(node.style.hidden_pieces),
            "label": node.label,
            "owner": node.owner,
            "draggable": node.is_movable and not node.style.always_hidden,
            "deletable": node.deletable,
        })

        if node.style.always_hidden:
            continue

        is_hidden = not node.style.visible
        objects_meta.append({
            "id": node.id,
            "kind": node.kind,
            "label": node.label,
            "parents": list(node.parents),
            "owner": node.owner,
            "is_free": node.is_free,
            "is_movable": node.is_movable,
            "is_point": node.is_point,
            "is_curve": node.is_curve,
            "is_red": tainted.get(oid, False),
            "draggable": node.is_movable,
            "parent_curve": node.parents[0] if node.kind == "point_on_object" and node.parents else None,
            "deletable": node.deletable,
            "color": eff_col,
            "visible": node.style.visible,
            "valid": val is not None,
            "dependents": [
                dep for dep in scene.get_dependents(oid)
                if not scene.nodes[dep].style.always_hidden
            ],
        })

        if val is None:
            continue

        if isinstance(val, PointVal):
            primitives.append({
                "primitive": "point",
                "id": node.id,
                "piece_key": "whole",
                "x": round(val.x, 5),
                "y": round(val.y, 5),
                "r": 4.5 if node.is_movable else 3.8,
                "fill": "#9E9E9E" if is_hidden else eff_col,
                "draggable": node.is_movable,
                "parent_curve": node.parents[0] if node.kind == "point_on_object" and node.parents else None,
                "drag_action": "move_point" if node.is_movable else None,
                "opacity": 0.55 if is_hidden else 1.0,
                "hidden_part": is_hidden,
            })
            if node.label:
                primitives.append({
                    "primitive": "text",
                    "id": f"{node.id}_label",
                    "anchor_id": node.id,
                    "x": round(val.x, 5),
                    "y": round(val.y, 5),
                    "text": node.label,
                    "color": "#757575" if is_hidden else eff_col,
                    "opacity": 0.6 if is_hidden else 1.0,
                    "hidden_part": is_hidden,
                })
        elif isinstance(val, (LineVal, RayVal, SegmentVal, CircleVal)):
            primitives.extend(_emit_curve_primitives(node, val, scene, tainted))
        elif isinstance(val, AngleVal):
            primitives.append({
                "primitive": "sector",
                "id": node.id,
                "piece_key": "whole",
                "cx": round(val.vertex.x, 5),
                "cy": round(val.vertex.y, 5),
                "r": 0.55,
                "start_angle": round(val.start_rad, 5),
                "end_angle": round(val.start_rad + val.sweep_rad, 5),
                "sweep_angle": round(val.sweep_rad, 5),
                "stroke": "#9E9E9E" if is_hidden else eff_col,
                "fill": "#9E9E9E" if is_hidden else eff_col,
                "opacity": 0.14 if is_hidden else 0.22,
                "hidden_part": is_hidden,
            })

    return {
        "coordinate_system": "euclidean_plane",
        "viewport": vp,
        "show_hidden": show_hidden,
        "can_undo": bool(scene._undo_stack),
        "can_redo": bool(scene._redo_stack),
        "drag_and_drop": {
            "enabled": True,
            "action": "move_point",
            "min_free_dist": scene.min_free_dist,
        },
        "tools": list(scene.allowed_tools),
        "primitives": primitives,
        "objects": objects_meta,
        "dag": dag_nodes,
    }


# ==============================================================================
# 5. Предустановленные скрытые каркасы фигур (always_hidden=True)
# ==============================================================================
SAFE_LETTERS = "ABCDEFGHKLMNPQRSTUVXYZ"  # 22 чёткие буквы без I, J, O, W


def _sample_letters(rng: random.Random, keys: tuple[str, ...]) -> dict[str, str]:
    chosen = rng.sample(list(SAFE_LETTERS), len(keys))
    return dict(zip(keys, chosen))


def _build_ideal_square(
    scene: GeometryScene,
    a_xy: tuple[float, float],
    b_xy: tuple[float, float],
    labels: dict[str, str],
) -> None:
    edge = GEOGEBRA_COLORS["segment_2p"]
    p_a = scene.add_free_point(
        a_xy[0], a_xy[1], owner="system", deletable=False, label=labels["A"], node_id="A", record_history=False
    )
    p_b = scene.add_free_point(
        b_xy[0], b_xy[1], owner="system", deletable=False, label=labels["B"], node_id="B", record_history=False
    )
    l_ab = scene.add_line(p_a, p_b, owner="system", deletable=False, always_hidden=True, node_id="H_LAB", record_history=False)
    c_a = scene.add_circle_cp(p_a, p_b, owner="system", deletable=False, always_hidden=True, node_id="H_CA", record_history=False)
    c_b = scene.add_circle_cp(p_b, p_a, owner="system", deletable=False, always_hidden=True, node_id="H_CB", record_history=False)
    p_e = scene.add_intersection(l_ab, c_a, branch=0, owner="system", deletable=False, always_hidden=True, label="", node_id="H_E", record_history=False)
    c_eb = scene.add_circle_cp(p_e, p_b, owner="system", deletable=False, always_hidden=True, node_id="H_CEB", record_history=False)
    c_be = scene.add_circle_cp(p_b, p_e, owner="system", deletable=False, always_hidden=True, node_id="H_CBE", record_history=False)
    p_h1 = scene.add_intersection(c_eb, c_be, branch=0, owner="system", deletable=False, always_hidden=True, label="", node_id="H_H1", record_history=False)
    l_perp = scene.add_line(p_a, p_h1, owner="system", deletable=False, always_hidden=True, node_id="H_PERP", record_history=False)
    p_d = scene.add_intersection(l_perp, c_a, branch=1, owner="system", deletable=False, visible=True, label=labels["D"], node_id="D", record_history=False)
    c_d = scene.add_circle_cr(p_d, p_a, p_b, owner="system", deletable=False, always_hidden=True, node_id="H_CD", record_history=False)
    p_c = scene.add_intersection(c_b, c_d, branch=1, owner="system", deletable=False, visible=True, label=labels["C"], node_id="C", record_history=False)

    scene.add_segment(p_a, p_b, owner="system", deletable=False, color=edge, node_id="S_AB", record_history=False)
    scene.add_segment(p_b, p_c, owner="system", deletable=False, color=edge, node_id="S_BC", record_history=False)
    scene.add_segment(p_c, p_d, owner="system", deletable=False, color=edge, node_id="S_CD", record_history=False)
    scene.add_segment(p_d, p_a, owner="system", deletable=False, color=edge, node_id="S_DA", record_history=False)


def _build_ideal_rhombus(
    scene: GeometryScene,
    a_xy: tuple[float, float],
    b_xy: tuple[float, float],
    _d_angle_offset: float,
    labels: dict[str, str],
) -> None:
    """Идеальный динамический ромб ABCD (инвариантен на 360° при любом движении A и B)."""
    edge = GEOGEBRA_COLORS["segment_2p"]
    p_a = scene.add_free_point(a_xy[0], a_xy[1], owner="system", deletable=False, label=labels["A"], node_id="A", record_history=False)
    p_b = scene.add_free_point(b_xy[0], b_xy[1], owner="system", deletable=False, label=labels["B"], node_id="B", record_history=False)
    c_a = scene.add_circle_cp(p_a, p_b, owner="system", deletable=False, always_hidden=True, node_id="H_CA", record_history=False)
    c_b = scene.add_circle_cp(p_b, p_a, owner="system", deletable=False, always_hidden=True, node_id="H_CB", record_history=False)
    p_d = scene.add_intersection(c_a, c_b, branch=0, owner="system", deletable=False, visible=True, label=labels["D"], node_id="D", record_history=False)
    c_d = scene.add_circle_cp(p_d, p_b, owner="system", deletable=False, always_hidden=True, node_id="H_CD", record_history=False)
    p_c = scene.add_intersection(c_b, c_d, branch=1, owner="system", deletable=False, visible=True, label=labels["C"], node_id="C", record_history=False)

    scene.add_segment(p_a, p_b, owner="system", deletable=False, color=edge, node_id="S_AB", record_history=False)
    scene.add_segment(p_b, p_c, owner="system", deletable=False, color=edge, node_id="S_BC", record_history=False)
    scene.add_segment(p_c, p_d, owner="system", deletable=False, color=edge, node_id="S_CD", record_history=False)
    scene.add_segment(p_d, p_a, owner="system", deletable=False, color=edge, node_id="S_DA", record_history=False)


def _build_ideal_rectangle(
    scene: GeometryScene,
    a_xy: tuple[float, float],
    b_xy: tuple[float, float],
    side_ratio: float,
    labels: dict[str, str],
) -> None:
    """Динамический прямоугольник ABCD: A, B свободные, D подвижная на перпендикуляре к AB в A."""
    edge = GEOGEBRA_COLORS["segment_2p"]
    p_a = scene.add_free_point(a_xy[0], a_xy[1], owner="system", deletable=False, label=labels["A"], node_id="A", record_history=False)
    p_b = scene.add_free_point(b_xy[0], b_xy[1], owner="system", deletable=False, label=labels["B"], node_id="B", record_history=False)
    l_ab = scene.add_line(p_a, p_b, owner="system", deletable=False, always_hidden=True, node_id="H_LAB", record_history=False)
    l_pa = scene.add_perp_line(p_a, l_ab, owner="system", deletable=False, visible=False, node_id="H_PA", record_history=False)
    scene.nodes[l_pa].style.always_hidden = True
    l_pb = scene.add_perp_line(p_b, l_ab, owner="system", deletable=False, visible=False, node_id="H_PB", record_history=False)
    scene.nodes[l_pb].style.always_hidden = True

    ab_len = math.hypot(b_xy[0] - a_xy[0], b_xy[1] - a_xy[1])
    nx = -(b_xy[1] - a_xy[1]) / ab_len
    ny = (b_xy[0] - a_xy[0]) / ab_len
    dx = a_xy[0] + nx * ab_len * side_ratio
    dy = a_xy[1] + ny * ab_len * side_ratio
    p_d = scene.add_point_on_object(l_pa, dx, dy, owner="system", deletable=False, visible=True, label=labels["D"], node_id="D", record_history=False)
    l_cd = scene.add_parallel_line(p_d, l_ab, owner="system", deletable=False, visible=False, node_id="H_LCD", record_history=False)
    scene.nodes[l_cd].style.always_hidden = True
    p_c = scene.add_intersection(l_cd, l_pb, branch=0, owner="system", deletable=False, visible=True, label=labels["C"], node_id="C", record_history=False)

    scene.add_segment(p_a, p_b, owner="system", deletable=False, color=edge, node_id="S_AB", record_history=False)
    scene.add_segment(p_b, p_c, owner="system", deletable=False, color=edge, node_id="S_BC", record_history=False)
    scene.add_segment(p_c, p_d, owner="system", deletable=False, color=edge, node_id="S_CD", record_history=False)
    scene.add_segment(p_d, p_a, owner="system", deletable=False, color=edge, node_id="S_DA", record_history=False)


# ==============================================================================
# 6. Банк из 100 классических задач на построения (по 20 задач на уровни 1..5)
#    Уровень 1 ≈ прежний уровень 3; Уровень 4 ≈ прежний уровень 5;
#    Уровень 5 — сложные олимпиадные и углублённые задачи 8–9 классов.
# ==============================================================================
TASK_BANK: tuple[dict[str, Any], ...] = (
    # ========================= УРОВЕНЬ 1 (20 задач) =========================
    {
        "id": 1, "difficulty": 1, "key": "l1_circumcenter",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Центр описанной окружности △{A}{B}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте точку — центр окружности, описанной около треугольника {A}{B}{C}.",
        "ref": "cA=circle_cp A B; cB=circle_cp B A; p1,p2=intersect cA cB; b1=line p1 p2; cB2=circle_cp B C; cC=circle_cp C B; q1,q2=intersect cB2 cC; b2=line q1 q2; ans=intersect b1 b2 0",
        "expl": ["Постройте серединные перпендикуляры к сторонам {A}{B} и {B}{C}.", "Отметьте точку их пересечения — это центр описанной окружности."],
    },
    {
        "id": 2, "difficulty": 1, "key": "l1_circumcircle",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Описанная окружность △{A}{B}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте окружность, описанную около треугольника {A}{B}{C}.",
        "ref": "cA=circle_cp A B; cB=circle_cp B A; p1,p2=intersect cA cB; b1=line p1 p2; cB2=circle_cp B C; cC=circle_cp C B; q1,q2=intersect cB2 cC; b2=line q1 q2; O=intersect b1 b2 0; ans=circle_cp O A",
        "expl": ["Найдите центр описанной окружности как пересечение двух серединных перпендикуляров.", "Проведите окружность с этим центром через вершину {A}."],
    },
    {
        "id": 3, "difficulty": 1, "key": "l1_centroid",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Центроид треугольника {A}{B}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте центроид (точку пересечения медиан) треугольника {A}{B}{C}.",
        "ref": "c1=circle_cp B C; c2=circle_cp C B; i1,i2=intersect c1 c2; pb1=line i1 i2; m1=intersect pb1 S_BC 0; med1=segment A m1; c3=circle_cp A C; c4=circle_cp C A; j1,j2=intersect c3 c4; pb2=line j1 j2; m2=intersect pb2 S_CA 0; med2=segment B m2; ans=intersect med1 med2 0",
        "expl": ["Найдите середины сторон {B}{C} и {A}{C} и проведите две медианы.", "Отметьте точку их пересечения."],
    },
    {
        "id": 4, "difficulty": 1, "key": "l1_orthocenter",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Ортоцентр треугольника {A}{B}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте ортоцентр (точку пересечения прямых, содержащих высоты) треугольника {A}{B}{C}.",
        "ref": "c1=circle_cp B A; c2=circle_cp C A; p1,p2=intersect c1 c2; h1=line p1 p2; c3=circle_cp A B; c4=circle_cp C B; q1,q2=intersect c3 c4; h2=line q1 q2; ans=intersect h1 h2 0",
        "expl": ["Постройте прямые двух высот треугольника (через симметрию вершин).", "Отметьте точку их пересечения."],
    },
    {
        "id": 5, "difficulty": 1, "key": "l1_incenter",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Центр вписанной окружности △{A}{B}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте центр вписанной в треугольник {A}{B}{C} окружности.",
        "ref": "rAB=ray A B; rAC=ray A C; cA=circle_cp A B; k1=intersect rAC cA; cB1=circle_cp B k1; cK1=circle_cp k1 B; m1,m2=intersect cB1 cK1; bisA=line m1 m2; rBA=ray B A; rBC=ray B C; cB=circle_cp B A; k2=intersect rBC cB; cA2=circle_cp A k2; cK2=circle_cp k2 A; n1,n2=intersect cA2 cK2; bisB=line n1 n2; ans=intersect bisA bisB 0",
        "expl": ["Постройте биссектрисы углов {A} и {B}.", "Точка их пересечения — центр вписанной окружности."],
    },
    {
        "id": 6, "difficulty": 1, "key": "l1_square_incircle",
        "setup": "square", "letters": ("A", "B", "C", "D"),
        "title": "Вписанная окружность квадрата {A}{B}{C}{D}",
        "prompt": "Дан квадрат {A}{B}{C}{D}. Постройте окружность, вписанную в квадрат {A}{B}{C}{D}.",
        "ref": "d1=segment A C; d2=segment B D; O=intersect d1 d2 0; cA=circle_cp A B; cB=circle_cp B A; p1,p2=intersect cA cB; bis=line p1 p2; M=intersect bis S_AB 0; ans=circle_cp O M",
        "expl": ["Пересечение диагоналей даёт центр квадрата.", "Найдите середину стороны {A}{B} и проведите окружность через неё."],
    },
    {
        "id": 7, "difficulty": 1, "key": "l1_midline_triangle",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Средняя линия △{A}{B}{C} параллельно {B}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте прямую или отрезок, содержащую среднюю линию, параллельную стороне {B}{C}.",
        "ref": "c1=circle_cp A B; c2=circle_cp B A; i1,i2=intersect c1 c2; pb1=line i1 i2; m1=intersect pb1 S_AB 0; c3=circle_cp A C; c4=circle_cp C A; j1,j2=intersect c3 c4; pb2=line j1 j2; m2=intersect pb2 S_CA 0; ans=segment m1 m2",
        "expl": ["Найдите середины сторон {A}{B} и {A}{C}.", "Соедините их отрезком."],
    },
    {
        "id": 8, "difficulty": 1, "key": "l1_quarter_segment",
        "setup": "segment_ab", "letters": ("A", "B"),
        "title": "Деление отрезка {A}{B} в отношении 1:3",
        "prompt": "Дан отрезок {A}{B}. Постройте на отрезке {A}{B} точку, делящую его в отношении 1 : 3, считая от точки {A}.",
        "ref": "c1=circle_cp A B; c2=circle_cp B A; i1,i2=intersect c1 c2; pb1=line i1 i2; m=intersect pb1 S_AB 0; c3=circle_cp A m; c4=circle_cp m A; j1,j2=intersect c3 c4; pb2=line j1 j2; ans=intersect pb2 S_AB 0",
        "expl": ["Постройте середину M отрезка {A}{B}.", "Постройте середину отрезка {A}M."],
    },
    {
        "id": 9, "difficulty": 1, "key": "l1_angle_45_ray",
        "setup": "ray_ab", "letters": ("A", "B"),
        "title": "Угол 45° от луча {A}{B}",
        "prompt": "Дан луч {A}{B}. Постройте прямую или луч через {A} под углом 45° к лучу {A}{B}.",
        "ref": "l=line A B; cA=circle_cp A B; e=intersect l cA 0; cE=circle_cp e B; cB=circle_cp B e; h1,h2=intersect cE cB; lp=line h1 h2; k=intersect lp cA 0; c1=circle_cp B k; c2=circle_cp k B; m1,m2=intersect c1 c2; ans=line m1 m2",
        "expl": ["Восстановите перпендикуляр к {A}{B} в точке {A}.", "Разделите прямой угол биссектрисой."],
    },
    {
        "id": 10, "difficulty": 1, "key": "l1_circle_center_3pts",
        "setup": "circle_3pts_hidden_center", "letters": ("A", "B", "C"),
        "title": "Центр окружности по трём точкам",
        "prompt": "Дана окружность (её центр скрыт) и три точки {A}, {B}, {C} на ней. Постройте центр этой окружности.",
        "ref": "cA=circle_cp A B; cB=circle_cp B A; p1,p2=intersect cA cB; b1=line p1 p2; cB2=circle_cp B C; cC=circle_cp C B; q1,q2=intersect cB2 cC; b2=line q1 q2; ans=intersect b1 b2 0",
        "expl": ["Постройте серединные перпендикуляры к хордам {A}{B} и {B}{C}.", "Точка их пересечения — центр окружности."],
    },
    {
        "id": 11, "difficulty": 1, "key": "l1_three_quarter_segment",
        "setup": "segment_ab", "letters": ("A", "B"),
        "title": "Деление отрезка {A}{B} в отношении 3:1",
        "prompt": "Дан отрезок {A}{B}. Постройте на отрезке {A}{B} точку, делящую его в отношении 3 : 1, считая от точки {A}.",
        "ref": "c1=circle_cp A B; c2=circle_cp B A; i1,i2=intersect c1 c2; pb1=line i1 i2; m=intersect pb1 S_AB 0; c3=circle_cp B m; c4=circle_cp m B; j1,j2=intersect c3 c4; pb2=line j1 j2; ans=intersect pb2 S_AB 0",
        "expl": ["Найдите середину M отрезка {A}{B}.", "Постройте середину отрезка M{B}."],
    },
    {
        "id": 12, "difficulty": 1, "key": "l1_midline_parallel_ab",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Средняя линия △{A}{B}{C} параллельно {A}{B}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте прямую или отрезок, содержащую среднюю линию, параллельную стороне {A}{B}.",
        "ref": "c1=circle_cp B C; c2=circle_cp C B; i1,i2=intersect c1 c2; pb1=line i1 i2; m1=intersect pb1 S_BC 0; c3=circle_cp A C; c4=circle_cp C A; j1,j2=intersect c3 c4; pb2=line j1 j2; m2=intersect pb2 S_CA 0; ans=segment m1 m2",
        "expl": ["Найдите середины сторон {B}{C} и {A}{C} и соедините их."],
    },
    {
        "id": 13, "difficulty": 1, "key": "l1_median_from_b",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Медиана треугольника {A}{B}{C} из {B}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте отрезок или прямую, содержащую медиану из вершины {B} к стороне {A}{C}.",
        "ref": "c1=circle_cp A C; c2=circle_cp C A; i1,i2=intersect c1 c2; pb=line i1 i2; m=intersect pb S_CA 0; ans=segment B m",
        "expl": ["Найдите середину стороны {A}{C} и соедините её с вершиной {B}."],
    },
    {
        "id": 14, "difficulty": 1, "key": "l1_altitude_from_b",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Высота треугольника {A}{B}{C} из {B}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте прямую, содержащую высоту треугольника из вершины {B} к стороне {A}{C}.",
        "ref": "c1=circle_cp A B; c2=circle_cp C B; p1,p2=intersect c1 c2; ans=line p1 p2",
        "expl": ["Проведите окружности с центрами {A} и {C} через {B}.", "Прямая через две точки их пересечения — искомая высота."],
    },
    {
        "id": 15, "difficulty": 1, "key": "l1_bisector_angle_b",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Биссектриса угла {B} треугольника {A}{B}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте прямую — биссектрису внутреннего угла при вершине {B}.",
        "ref": "rBC=ray B C; cB=circle_cp B A; k=intersect rBC cB; c1=circle_cp A k; c2=circle_cp k A; m1,m2=intersect c1 c2; ans=line m1 m2",
        "expl": ["Отложите отрезок длины |{B}{A}| на луче {B}{C}.", "Постройте серединный перпендикуляр к отрезку между полученными точками."],
    },
    {
        "id": 16, "difficulty": 1, "key": "l1_square_circumcircle",
        "setup": "square", "letters": ("A", "B", "C", "D"),
        "title": "Описанная окружность квадрата {A}{B}{C}{D}",
        "prompt": "Дан квадрат {A}{B}{C}{D}. Постройте окружность, описанную около квадрата {A}{B}{C}{D}.",
        "ref": "d1=segment A C; d2=segment B D; O=intersect d1 d2 0; ans=circle_cp O A",
        "expl": ["Проведите диагонали квадрата и окружность из их пересечения через {A}."],
    },
    {
        "id": 17, "difficulty": 1, "key": "l1_rectangle_circumcircle",
        "setup": "rectangle", "letters": ("A", "B", "C", "D"),
        "title": "Описанная окружность прямоугольника {A}{B}{C}{D}",
        "prompt": "Дан прямоугольник {A}{B}{C}{D}. Постройте окружность, описанную около прямоугольника {A}{B}{C}{D}.",
        "ref": "d1=segment A C; d2=segment B D; O=intersect d1 d2 0; ans=circle_cp O A",
        "expl": ["Проведите диагонали прямоугольника и окружность из их пересечения через {A}."],
    },
    {
        "id": 18, "difficulty": 1, "key": "l1_angle_30_ray",
        "setup": "ray_ab", "letters": ("A", "B"),
        "title": "Угол 30° от луча {A}{B}",
        "prompt": "Дан луч {A}{B}. Постройте прямую или луч через {A} под углом 30° к лучу {A}{B}.",
        "ref": "c1=circle_cp A B; c2=circle_cp B A; p=intersect c1 c2 0; c3=circle_cp p B; q1,q2=intersect c2 c3; ans=line q1 q2",
        "expl": ["Постройте угол 60° и разделите его пополам биссектрисой."],
    },
    {
        "id": 19, "difficulty": 1, "key": "l1_parallel_through_c",
        "setup": "line_ab_pt_c", "letters": ("A", "B", "C"),
        "title": "Параллельная прямая через {C}",
        "prompt": "Даны прямая {A}{B} и точка {C} вне неё. Постройте прямую, проходящую через {C} параллельно прямой {A}{B}.",
        "ref": "c3=circle_cr C A B; c4=circle_cr B A C; p1,p2=intersect c3 c4; ans=line C p1",
        "expl": ["Достройте параллелограмм окружностями с центрами {C} (радиус |{A}{B}|) и {B} (радиус |{A}{C}|)."],
    },
    {
        "id": 20, "difficulty": 1, "key": "l1_foot_perp_on_bc",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Основание высоты из {A} на сторону {B}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте точку — основание высоты, опущенной из вершины {A} на прямую {B}{C}.",
        "ref": "c1=circle_cp B A; c2=circle_cp C A; p1,p2=intersect c1 c2; h=line p1 p2; lBC=line B C; ans=intersect h lBC 0",
        "expl": ["Постройте прямую высоты из {A} и отметьте её пересечение с прямой {B}{C}."],
    },

    # ========================= УРОВЕНЬ 2 (20 задач) =========================
    {
        "id": 21, "difficulty": 2, "key": "l2_incircle",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Вписанная окружность △{A}{B}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте окружность, вписанную в треугольник {A}{B}{C}.",
        "ref": "rAB=ray A B; rAC=ray A C; cA=circle_cp A B; k1=intersect rAC cA; cB1=circle_cp B k1; cK1=circle_cp k1 B; m1,m2=intersect cB1 cK1; bisA=line m1 m2; rBA=ray B A; rBC=ray B C; cB=circle_cp B A; k2=intersect rBC cB; cA2=circle_cp A k2; cK2=circle_cp k2 A; n1,n2=intersect cA2 cK2; bisB=line n1 n2; I=intersect bisA bisB 0; f1=circle_cp B I; f2=circle_cp C I; r1,r2=intersect f1 f2; pl=line r1 r2; T=intersect pl S_BC 0; ans=circle_cp I T",
        "expl": ["Найдите центр вписанной окружности как пересечение двух биссектрис.", "Опустите перпендикуляр на {B}{C} и проведите окружность через основание."],
    },
    {
        "id": 22, "difficulty": 2, "key": "l2_tangent_at_point",
        "setup": "circle_center_pt", "letters": ("A", "B"),
        "title": "Касательная к окружности в точке {B}",
        "prompt": "Дана окружность с центром {A} и точка {B} на ней. Постройте касательную к окружности в точке {B}.",
        "ref": "l=line A B; cB=circle_cp B A; e=intersect l cB 1; c1=circle_cp A e; c2=circle_cp e A; h1,h2=intersect c1 c2; ans=line h1 h2",
        "expl": ["Проведите прямую {A}{B} и восстановите к ней перпендикуляр в точке {B}."],
    },
    {
        "id": 23, "difficulty": 2, "key": "l2_tangent_from_outside",
        "setup": "circle_and_outside_pt", "letters": ("A", "B", "C"),
        "title": "Касательная к окружности из точки {C}",
        "prompt": "Дана окружность с центром {A} через {B} и точка {C} вне неё. Постройте прямую, касающуюся окружности и проходящую через {C}.",
        "ref": "l=line A C; c1=circle_cp A C; c2=circle_cp C A; i1,i2=intersect c1 c2; pb=line i1 i2; m=intersect pb l 0; cm=circle_cp m A; t=intersect C_MAIN cm 0; ans=line C t",
        "expl": ["Постройте окружность на диаметре {A}{C} и отметьте её пересечение с данной окружностью.", "Соедините {C} с точкой касания."],
    },
    {
        "id": 24, "difficulty": 2, "key": "l2_trisect_segment",
        "setup": "segment_ab", "letters": ("A", "B"),
        "title": "Деление отрезка {A}{B} в отношении 1:2",
        "prompt": "Дан отрезок {A}{B}. Постройте на отрезке {A}{B} точку, отстоящую от {A} на одну треть длины отрезка {A}{B}.",
        "ref": "c1=circle_cp A B; c2=circle_cp B A; P,Q=intersect c1 c2; lBQ=line B Q; cQ=circle_cp Q B; Z=intersect lBQ cQ 1; lPZ=line P Z; ans=intersect lPZ S_AB 0",
        "expl": ["Постройте пересечения P, Q окружностей радиуса |{A}{B}| из {A} и {B}.", "Отразите {B} относительно Q в точку Z; прямая PZ делит {A}{B} в отношении 1:2 от {A}."],
    },
    {
        "id": 25, "difficulty": 2, "key": "l2_copy_segment_on_ray",
        "setup": "seg_ab_ray_cd", "letters": ("A", "B", "C", "D"),
        "title": "Откладывание отрезка |{A}{B}| на луче {C}{D}",
        "prompt": "Даны отрезок {A}{B} и луч {C}{D}. Постройте на луче {C}{D} точку на расстоянии |{A}{B}| от начала луча {C}.",
        "ref": "c=circle_cr C A B; ans=intersect R_CD c 1",
        "expl": ["Проведите окружность с центром {C} и радиусом |{A}{B}| и отметьте её пересечение с лучом {C}{D}."],
    },
    {
        "id": 26, "difficulty": 2, "key": "l2_circle_tangent_line_pt",
        "setup": "line_ab_pt_c", "letters": ("A", "B", "C"),
        "title": "Окружность, касающаяся {A}{B} в {A} через {C}",
        "prompt": "Даны прямая {A}{B}, точка {A} на ней и точка {C} вне её. Постройте окружность, касающуюся прямой {A}{B} в точке {A} и проходящую через {C}.",
        "ref": "cA=circle_cp A B; e=intersect L_AB cA 0; cE=circle_cp e B; cB=circle_cp B e; h1,h2=intersect cE cB; lp=line h1 h2; c1=circle_cp A C; c2=circle_cp C A; p1,p2=intersect c1 c2; pb=line p1 p2; O=intersect lp pb 0; ans=circle_cp O A",
        "expl": ["Центр лежит на перпендикуляре к {A}{B} в точке {A} и на серединном перпендикуляре к {A}{C}."],
    },
    {
        "id": 27, "difficulty": 2, "key": "l2_square_from_diagonal",
        "setup": "segment_ab", "letters": ("A", "B"),
        "title": "Вершина квадрата с диагональю {A}{B}",
        "prompt": "Дан отрезок {A}{B}. Постройте одну из двух недостающих вершин квадрата, для которого отрезок {A}{B} является диагональю.",
        "ref": "c1=circle_cp A B; c2=circle_cp B A; i1,i2=intersect c1 c2; pb=line i1 i2; O=intersect pb S_AB 0; cO=circle_cp O A; ans=intersect pb cO 0",
        "expl": ["Пересеките серединный перпендикуляр к {A}{B} с окружностью на диаметре {A}{B}."],
    },
    {
        "id": 28, "difficulty": 2, "key": "l2_hexagon_next_vertex",
        "setup": "circle_center_pt", "letters": ("A", "B"),
        "title": "Соседняя вершина правильного шестиугольника",
        "prompt": "Дана окружность с центром {A} и вершина {B} на ней. Постройте соседнюю вершину правильного шестиугольника, вписанного в эту окружность.",
        "ref": "cB=circle_cp B A; ans=intersect C_MAIN cB 0",
        "expl": ["Сторона шестиугольника равна радиусу описанной окружности."],
    },
    {
        "id": 29, "difficulty": 2, "key": "l2_rhombus_incircle",
        "setup": "rhombus", "letters": ("A", "B", "C", "D"),
        "title": "Вписанная окружность ромба {A}{B}{C}{D}",
        "prompt": "Дан ромб {A}{B}{C}{D}. Постройте окружность, вписанную в ромб {A}{B}{C}{D}.",
        "ref": "d1=segment A C; d2=segment B D; O=intersect d1 d2 0; c1=circle_cp A O; c2=circle_cp B O; p1,p2=intersect c1 c2; pl=line p1 p2; T=intersect pl S_AB 0; ans=circle_cp O T",
        "expl": ["Найдите центр O ромба (пересечение диагоналей) и опустите перпендикуляр на сторону {A}{B}."],
    },
    {
        "id": 30, "difficulty": 2, "key": "l2_circle_center_on_line_2pts",
        "setup": "line_ab_pts_cd", "letters": ("A", "B", "C", "D"),
        "title": "Окружность с центром на {A}{B} через {C} и {D}",
        "prompt": "Даны прямая {A}{B} и две точки {C} и {D}. Постройте окружность с центром на прямой {A}{B}, проходящую через {C} и {D}.",
        "ref": "c1=circle_cp C D; c2=circle_cp D C; p1,p2=intersect c1 c2; pb=line p1 p2; O=intersect pb L_AB 0; ans=circle_cp O C",
        "expl": ["Центр — пересечение серединного перпендикуляра к {C}{D} с прямой {A}{B}."],
    },
    {
        "id": 31, "difficulty": 2, "key": "l2_reflect_pt_across_bc",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Отражение вершины {A} относительно {B}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте точку, симметричную вершине {A} относительно стороны {B}{C}.",
        "ref": "c1=circle_cp B A; c2=circle_cp C A; p1,p2=intersect c1 c2",
        "expl": ["Вторая точка пересечения окружностей с центрами {B} и {C} через {A} симметрична {A}."],
    },
    {
        "id": 32, "difficulty": 2, "key": "l2_angle_15_ray",
        "setup": "ray_ab", "letters": ("A", "B"),
        "title": "Угол 15° от луча {A}{B}",
        "prompt": "Дан луч {A}{B}. Постройте прямую или луч через {A} под углом 15° к лучу {A}{B}.",
        "ref": "c1=circle_cp A B; c2=circle_cp B A; p=intersect c1 c2 0; c3=circle_cp p B; q1,q2=intersect c2 c3; l30=line q1 q2; r=intersect l30 c1 0; c4=circle_cp B r; c5=circle_cp r B; u1,u2=intersect c4 c5; ans=line u1 u2",
        "expl": ["Постройте угол 60°, разделите его пополам (30°), затем ещё раз пополам (15°)."],
    },
    {
        "id": 33, "difficulty": 2, "key": "l2_double_segment_point",
        "setup": "segment_ab", "letters": ("A", "B"),
        "title": "Точка, делящая {A}{B} внешне 2:1",
        "prompt": "Дан отрезок {A}{B}. Постройте на продолжении отрезка за точку {B} точку на расстоянии 2·|{A}{B}| от {A}.",
        "ref": "l=line A B; c=circle_cp B A; ans=intersect l c 1",
        "expl": ["Продлите отрезок {A}{B} и отложите за {B} отрезок длины |{A}{B}|."],
    },
    {
        "id": 34, "difficulty": 2, "key": "l2_angle_120_ray",
        "setup": "ray_ab", "letters": ("A", "B"),
        "title": "Угол 120° от луча {A}{B}",
        "prompt": "Дан луч {A}{B}. Постройте прямую или луч через {A} под углом 120° (или 60°) к лучу {A}{B}.",
        "ref": "l=line A B; c1=circle_cp A B; e=intersect l c1 0; c2=circle_cp e A; p=intersect c1 c2 0; ans=ray A p",
        "expl": ["Постройте угол 60° от противоположного луча к {A}{B} — смежный угол равен 120°."],
    },
    {
        "id": 35, "difficulty": 2, "key": "l2_rhombus_diagonal_line",
        "setup": "rhombus", "letters": ("A", "B", "C", "D"),
        "title": "Ось симметрии ромба через {A} и {C}",
        "prompt": "Дан ромб {A}{B}{C}{D}. Постройте прямую — ось симметрии ромба, проходящую через {A} и {C}.",
        "ref": "ans=line A C",
        "expl": ["Диагональ {A}{C} является осью симметрии ромба."],
    },
    {
        "id": 36, "difficulty": 2, "key": "l2_ext_bisector_a",
        "setup": "angle_bac", "letters": ("A", "B", "C"),
        "title": "Внешняя биссектриса угла {B}{A}{C}",
        "prompt": "Дан угол {B}{A}{C}. Постройте прямую — биссектрису угла, смежного с углом {B}{A}{C}.",
        "ref": "cA=circle_cp A B; k1=intersect R_AC cA; cB=circle_cp B k1; cK=circle_cp k1 B; m1,m2=intersect cB cK; bis=line m1 m2; e1,e2=intersect bis cA; u1=circle_cp e1 e2; u2=circle_cp e2 e1; h1,h2=intersect u1 u2; ans=line h1 h2",
        "expl": ["Внешняя биссектриса перпендикулярна внутренней биссектрисе в вершине {A}."],
    },
    {
        "id": 37, "difficulty": 2, "key": "l2_chord_bisector",
        "setup": "circle_2pts_hidden_center", "letters": ("A", "B"),
        "title": "Диаметр окружности, перпендикулярный хорде {A}{B}",
        "prompt": "Дана окружность (центр скрыт) и две точки {A}, {B} на ней. Постройте прямую, содержащую диаметр, перпендикулярный хорде {A}{B}.",
        "ref": "c1=circle_cp A B; c2=circle_cp B A; p1,p2=intersect c1 c2; ans=line p1 p2",
        "expl": ["Серединный перпендикуляр к любой хорде проходит через центр окружности."],
    },
    {
        "id": 38, "difficulty": 2, "key": "l2_midpoint_parallel_circle",
        "setup": "segment_ab", "letters": ("A", "B"),
        "title": "Окружность через {A} и {B} минимального радиуса",
        "prompt": "Дан отрезок {A}{B}. Постройте окружность минимального радиуса, проходящую через точки {A} и {B}.",
        "ref": "c1=circle_cp A B; c2=circle_cp B A; i1,i2=intersect c1 c2; pb=line i1 i2; m=intersect pb S_AB 0; ans=circle_cp m A",
        "expl": ["Минимальная окружность через две точки имеет отрезок {A}{B} своим диаметром."],
    },
    {
        "id": 39, "difficulty": 2, "key": "l2_perp_bisector_triangle_ac",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Серединный перпендикуляр к {A}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте прямую — серединный перпендикуляр к стороне {A}{C}.",
        "ref": "c1=circle_cp A C; c2=circle_cp C A; p1,p2=intersect c1 c2; ans=line p1 p2",
        "expl": ["Соедините пересечения окружностей с центрами {A} и {C}, проходящих друг через друга."],
    },
    {
        "id": 40, "difficulty": 2, "key": "l2_two_thirds_segment",
        "setup": "segment_ab", "letters": ("A", "B"),
        "title": "Деление отрезка {A}{B} в отношении 2:1",
        "prompt": "Дан отрезок {A}{B}. Постройте на отрезке {A}{B} точку, отстоящую от {A} на две трети длины отрезка {A}{B}.",
        "ref": "c1=circle_cp A B; c2=circle_cp B A; P,Q=intersect c1 c2; lAQ=line A Q; cQ=circle_cp Q A; Z=intersect lAQ cQ 1; lPZ=line P Z; ans=intersect lPZ S_AB 0",
        "expl": ["Симметрично отразите {A} относительно Q и соедините с P — пересечение с {A}{B} даст точку на расстоянии 2/3 от {A}."],
    },

    # ========================= УРОВЕНЬ 3 (20 задач) =========================
    {
        "id": 41, "difficulty": 3, "key": "l3_circumcircle_medial_tri",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Середина отрезка между серединами {A}{B} и {A}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте середину средней линии, параллельной стороне {B}{C}.",
        "ref": "c1=circle_cp A B; c2=circle_cp B A; p1,p2=intersect c1 c2; pb1=line p1 p2; m1=intersect pb1 S_AB 0; c3=circle_cp A C; c4=circle_cp C A; q1,q2=intersect c3 c4; pb2=line q1 q2; m2=intersect pb2 S_CA 0; ml=segment m1 m2; d1=circle_cp m1 m2; d2=circle_cp m2 m1; u1,u2=intersect d1 d2; b=line u1 u2; ans=intersect b ml 0",
        "expl": ["Найдите середины сторон {A}{B} и {A}{C}, проведите среднюю линию и найдите её середину."],
    },
    {
        "id": 42, "difficulty": 3, "key": "l3_reflection_of_orthocenter",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Симметрия ортоцентра относительно {B}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте точку, симметричную ортоцентру треугольника относительно стороны {B}{C}.",
        "ref": "c1=circle_cp B A; c2=circle_cp C A; p1,p2=intersect c1 c2; h1=line p1 p2; cA=circle_cp A B; cB=circle_cp B A; u1,u2=intersect cA cB; b1=line u1 u2; cB2=circle_cp B C; cC=circle_cp C B; v1,v2=intersect cB2 cC; b2=line v1 v2; O=intersect b1 b2 0; cc=circle_cp O A; ans=intersect h1 cc 0",
        "expl": ["Точка, симметричная ортоцентру относительно стороны {B}{C}, лежит на описанной окружности △{A}{B}{C}."],
    },
    {
        "id": 43, "difficulty": 3, "key": "l3_antipode_on_circumcircle",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Диаметрально противоположная {A} точка на описанной окружности",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте точку на описанной окружности, диаметрально противоположную вершине {A}.",
        "ref": "cA=circle_cp A B; cB=circle_cp B A; p1,p2=intersect cA cB; b1=line p1 p2; cB2=circle_cp B C; cC=circle_cp C B; q1,q2=intersect cB2 cC; b2=line q1 q2; O=intersect b1 b2 0; lAO=line A O; cO=circle_cp O A; ans=intersect lAO cO 0",
        "expl": ["Найдите центр описанной окружности O и проведите диаметр {A}O до второго пересечения с окружностью."],
    },
    {
        "id": 44, "difficulty": 3, "key": "l3_tangent_length_circle",
        "setup": "circle_and_outside_pt", "letters": ("A", "B", "C"),
        "title": "Окружность касательных из {C}",
        "prompt": "Дана окружность с центром {A} (через {B}) и точка {C} вне неё. Постройте окружность с центром {C}, проходящую через обе точки касания.",
        "ref": "l=line A C; c1=circle_cp A C; c2=circle_cp C A; i1,i2=intersect c1 c2; pb=line i1 i2; m=intersect pb l 0; cm=circle_cp m A; t=intersect C_MAIN cm 0; ans=circle_cp C t",
        "expl": ["Найдите точку касания из {C} (пересечение с окружностью на диаметре {A}{C}).", "Проведите окружность с центром {C} через точку касания."],
    },
    {
        "id": 45, "difficulty": 3, "key": "l3_chord_of_contact",
        "setup": "circle_and_outside_pt", "letters": ("A", "B", "C"),
        "title": "Поляра точки {C} (хорда касания)",
        "prompt": "Дана окружность с центром {A} (через {B}) и точка {C} вне неё. Постройте прямую, соединяющую две точки касания касательных из {C}.",
        "ref": "l=line A C; c1=circle_cp A C; c2=circle_cp C A; i1,i2=intersect c1 c2; pb=line i1 i2; m=intersect pb l 0; cm=circle_cp m A; t1,t2=intersect C_MAIN cm; ans=line t1 t2",
        "expl": ["Постройте окружность на диаметре {A}{C} и соедините две точки её пересечения с данной окружностью."],
    },
    {
        "id": 46, "difficulty": 3, "key": "l3_circle_radius_half_ab",
        "setup": "segment_ab", "letters": ("A", "B"),
        "title": "Окружность с центром {A} радиуса |{A}{B}|/2",
        "prompt": "Дан отрезок {A}{B}. Постройте окружность с центром в точке {A} и радиусом, равным половине |{A}{B}|.",
        "ref": "c1=circle_cp A B; c2=circle_cp B A; i1,i2=intersect c1 c2; pb=line i1 i2; m=intersect pb S_AB 0; ans=circle_cp A m",
        "expl": ["Найдите середину M отрезка {A}{B} и проведите окружность с центром {A} через M."],
    },
    {
        "id": 47, "difficulty": 3, "key": "l3_perp_from_midpoint_bc",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Серединный перпендикуляр к {B}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте прямую — серединный перпендикуляр к стороне {B}{C}.",
        "ref": "c1=circle_cp B C; c2=circle_cp C B; p1,p2=intersect c1 c2; ans=line p1 p2",
        "expl": ["Постройте две окружности радиуса |{B}{C}| с центрами {B} и {C} и соедините их пересечения."],
    },
    {
        "id": 48, "difficulty": 3, "key": "l3_angle_75_ray",
        "setup": "ray_ab", "letters": ("A", "B"),
        "title": "Угол 75° от луча {A}{B}",
        "prompt": "Дан луч {A}{B}. Постройте прямую или луч через {A} под углом 75° к лучу {A}{B}.",
        "ref": "l=line A B; cA=circle_cp A B; e=intersect l cA 0; cE=circle_cp e B; cB=circle_cp B e; h1,h2=intersect cE cB; lp=line h1 h2; k90=intersect lp cA 0; c60=circle_cp B A; p60=intersect cA c60 0; u1=circle_cp k90 p60; u2=circle_cp p60 k90; w1,w2=intersect u1 u2; ans=line w1 w2",
        "expl": ["Постройте углы 60° и 90° от луча {A}{B}.", "Биссектриса угла между ними даст угол 75°."],
    },
    {
        "id": 49, "difficulty": 3, "key": "l3_centroid_via_one_median",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Точка на медиане из {A} в отношении 2:1",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте точку на медиане из {A}, делящую её в отношении 2 : 1 от вершины {A}.",
        "ref": "c1=circle_cp B C; c2=circle_cp C B; i1,i2=intersect c1 c2; pb1=line i1 i2; m1=intersect pb1 S_BC 0; med1=segment A m1; c3=circle_cp A C; c4=circle_cp C A; j1,j2=intersect c3 c4; pb2=line j1 j2; m2=intersect pb2 S_CA 0; med2=segment B m2; ans=intersect med1 med2 0",
        "expl": ["Эта точка совпадает с центроидом — точкой пересечения любых двух медиан треугольника."],
    },
    {
        "id": 50, "difficulty": 3, "key": "l3_circle_on_side_ab_diameter",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Окружность на диаметре {A}{B} в △{A}{B}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте окружность, для которой сторона {A}{B} является диаметром.",
        "ref": "c1=circle_cp A B; c2=circle_cp B A; i1,i2=intersect c1 c2; pb=line i1 i2; m=intersect pb S_AB 0; ans=circle_cp m A",
        "expl": ["Найдите середину стороны {A}{B} и проведите окружность через {A}."],
    },
    {
        "id": 51, "difficulty": 3, "key": "l3_circle_on_side_bc_diameter",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Окружность на диаметре {B}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте окружность, для которой сторона {B}{C} является диаметром.",
        "ref": "c1=circle_cp B C; c2=circle_cp C B; i1,i2=intersect c1 c2; pb=line i1 i2; m=intersect pb S_BC 0; ans=circle_cp m B",
        "expl": ["Найдите середину стороны {B}{C} и проведите окружность через {B}."],
    },
    {
        "id": 52, "difficulty": 3, "key": "l3_second_altitude_foot_b",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Основание высоты из {B} на {A}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте основание высоты, опущенной из вершины {B} на прямую {A}{C}.",
        "ref": "c1=circle_cp A B; c2=circle_cp C B; p1,p2=intersect c1 c2; h=line p1 p2; lAC=line A C; ans=intersect h lAC 0",
        "expl": ["Постройте прямую высоты из {B} и найдите её пересечение с прямой {A}{C}."],
    },
    {
        "id": 53, "difficulty": 3, "key": "l3_second_altitude_foot_c",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Основание высоты из {C} на {A}{B}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте основание высоты, опущенной из вершины {C} на прямую {A}{B}.",
        "ref": "c1=circle_cp A C; c2=circle_cp B C; p1,p2=intersect c1 c2; h=line p1 p2; lAB=line A B; ans=intersect h lAB 0",
        "expl": ["Постройте прямую высоты из {C} и найдите её пересечение с прямой {A}{B}."],
    },
    {
        "id": 54, "difficulty": 3, "key": "l3_rhombus_side_midpoint_circle",
        "setup": "rhombus", "letters": ("A", "B", "C", "D"),
        "title": "Окружность через середины сторон ромба {A}{B}{C}{D}",
        "prompt": "Дан ромб {A}{B}{C}{D}. Постройте окружность, проходящую через середины всех четырёх сторон ромба.",
        "ref": "d1=segment A C; d2=segment B D; O=intersect d1 d2 0; c1=circle_cp A B; c2=circle_cp B A; p1,p2=intersect c1 c2; pb=line p1 p2; M=intersect pb S_AB 0; ans=circle_cp O M",
        "expl": ["Середины сторон ромба образуют прямоугольник с центром в пересечении диагоналей."],
    },
    {
        "id": 55, "difficulty": 3, "key": "l3_square_half_circle",
        "setup": "square", "letters": ("A", "B", "C", "D"),
        "title": "Окружность с центром в центре квадрата радиуса |{A}{B}|/2",
        "prompt": "Дан квадрат {A}{B}{C}{D}. Постройте окружность с центром в центре квадрата, касающуюся его стороны {C}{D}.",
        "ref": "d1=segment A C; d2=segment B D; O=intersect d1 d2 0; c1=circle_cp C D; c2=circle_cp D C; p1,p2=intersect c1 c2; pb=line p1 p2; M=intersect pb S_CD 0; ans=circle_cp O M",
        "expl": ["Постройте центр O квадрата и середину M стороны {C}{D}, затем окружность (O, M)."],
    },
    {
        "id": 56, "difficulty": 3, "key": "l3_orthocenter_mid_to_a",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Точка Эйлера: середина отрезка {A}H",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте середину отрезка, соединяющего вершину {A} с ортоцентром H треугольника.",
        "ref": "c1=circle_cp B A; c2=circle_cp C A; p1,p2=intersect c1 c2; h1=line p1 p2; c3=circle_cp A B; c4=circle_cp C B; q1,q2=intersect c3 c4; h2=line q1 q2; H=intersect h1 h2 0; d1=circle_cp A H; d2=circle_cp H A; u1,u2=intersect d1 d2; pb=line u1 u2; lAH=line A H; ans=intersect pb lAH 0",
        "expl": ["Найдите ортоцентр H, затем постройте середину отрезка {A}H."],
    },
    {
        "id": 57, "difficulty": 3, "key": "l3_circle_center_on_ab_through_bc",
        "setup": "line_ab_pts_cd", "letters": ("A", "B", "C", "D"),
        "title": "Центр окружности на {A}{B}, равноудалённый от {C} и {D}",
        "prompt": "Даны прямая {A}{B} и точки {C}, {D}. Постройте точку на прямой {A}{B}, равноудалённую от точек {C} и {D}.",
        "ref": "c1=circle_cp C D; c2=circle_cp D C; p1,p2=intersect c1 c2; pb=line p1 p2; ans=intersect pb L_AB 0",
        "expl": ["Пересеките серединный перпендикуляр к {C}{D} с прямой {A}{B}."],
    },
    {
        "id": 58, "difficulty": 3, "key": "l3_eighth_segment",
        "setup": "segment_ab", "letters": ("A", "B"),
        "title": "Деление отрезка {A}{B} в отношении 1:7",
        "prompt": "Дан отрезок {A}{B}. Постройте на отрезке {A}{B} точку на расстоянии 1/8 длины отрезка от точки {A}.",
        "ref": "c1=circle_cp A B; c2=circle_cp B A; i1,i2=intersect c1 c2; pb1=line i1 i2; m1=intersect pb1 S_AB 0; c3=circle_cp A m1; c4=circle_cp m1 A; j1,j2=intersect c3 c4; pb2=line j1 j2; m2=intersect pb2 S_AB 0; c5=circle_cp A m2; c6=circle_cp m2 A; k1,k2=intersect c5 c6; pb3=line k1 k2; ans=intersect pb3 S_AB 0",
        "expl": ["Трижды разделите отрезок пополам от точки {A}."],
    },
    {
        "id": 59, "difficulty": 3, "key": "l3_perp_at_midpoint",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Серединный перпендикуляр к {A}{B}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте прямую — серединный перпендикуляр к стороне {A}{B}.",
        "ref": "c1=circle_cp A B; c2=circle_cp B A; p1,p2=intersect c1 c2; ans=line p1 p2",
        "expl": ["Проведите две окружности радиуса |{A}{B}| из {A} и {B} и соедините их пересечения."],
    },
    {
        "id": 60, "difficulty": 3, "key": "l3_parallel_to_bc_through_a",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Прямая через {A}, параллельная {B}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте прямую через вершину {A}, параллельную стороне {B}{C}.",
        "ref": "c1=circle_cr A B C; c2=circle_cr C B A; p1,p2=intersect c1 c2; ans=line A p1",
        "expl": ["Достройте параллелограмм на сторонах {A}{B} и {B}{C}."],
    },

    # ========================= УРОВЕНЬ 4 (20 задач) =========================
    {
        "id": 61, "difficulty": 4, "key": "l4_euler_line",
        "setup": "scalene_triangle", "letters": ("A", "B", "C"),
        "title": "Прямая Эйлера треугольника {A}{B}{C}",
        "prompt": "Дан разносторонний треугольник {A}{B}{C}. Постройте прямую Эйлера (через ортоцентр, центроид и центр описанной окружности).",
        "ref": "cA=circle_cp A B; cB=circle_cp B A; p1,p2=intersect cA cB; b1=line p1 p2; cB2=circle_cp B C; cC=circle_cp C B; q1,q2=intersect cB2 cC; b2=line q1 q2; O=intersect b1 b2 0; hA1=circle_cp B A; hA2=circle_cp C A; r1,r2=intersect hA1 hA2; h1=line r1 r2; hB1=circle_cp A B; hB2=circle_cp C B; s1,s2=intersect hB1 hB2; h2=line s1 s2; H=intersect h1 h2 0; ans=line O H",
        "expl": ["Постройте центр описанной окружности O и ортоцентр H.", "Проведите прямую через O и H."],
    },
    {
        "id": 62, "difficulty": 4, "key": "l4_nine_point_center",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Центр окружности Эйлера △{A}{B}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте центр окружности девяти точек (окружности Эйлера).",
        "ref": "c1=circle_cp A B; c2=circle_cp B A; p1,p2=intersect c1 c2; pb1=line p1 p2; m1=intersect pb1 S_AB 0; c3=circle_cp B C; c4=circle_cp C B; q1,q2=intersect c3 c4; pb2=line q1 q2; m2=intersect pb2 S_BC 0; c5=circle_cp C A; c6=circle_cp A C; r1,r2=intersect c5 c6; pb3=line r1 r2; m3=intersect pb3 S_CA 0; d1=circle_cp m1 m2; d2=circle_cp m2 m1; u1,u2=intersect d1 d2; b1=line u1 u2; d3=circle_cp m2 m3; d4=circle_cp m3 m2; v1,v2=intersect d3 d4; b2=line v1 v2; ans=intersect b1 b2 0",
        "expl": ["Найдите середины трёх сторон треугольника.", "Постройте центр описанной окружности серединного треугольника."],
    },
    {
        "id": 63, "difficulty": 4, "key": "l4_nine_point_circle",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Окружность девяти точек △{A}{B}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте окружность девяти точек (окружность Эйлера).",
        "ref": "c1=circle_cp A B; c2=circle_cp B A; p1,p2=intersect c1 c2; pb1=line p1 p2; m1=intersect pb1 S_AB 0; c3=circle_cp B C; c4=circle_cp C B; q1,q2=intersect c3 c4; pb2=line q1 q2; m2=intersect pb2 S_BC 0; c5=circle_cp C A; c6=circle_cp A C; r1,r2=intersect c5 c6; pb3=line r1 r2; m3=intersect pb3 S_CA 0; d1=circle_cp m1 m2; d2=circle_cp m2 m1; u1,u2=intersect d1 d2; b1=line u1 u2; d3=circle_cp m2 m3; d4=circle_cp m3 m2; v1,v2=intersect d3 d4; b2=line v1 v2; N=intersect b1 b2 0; ans=circle_cp N m1",
        "expl": ["Постройте описанную окружность около треугольника из середин сторон."],
    },
    {
        "id": 64, "difficulty": 4, "key": "l4_excenter_bc",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Центр вневписанной окружности к {B}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте центр вневписанной окружности, касающейся стороны {B}{C} и продолжений сторон {A}{B} и {A}{C}.",
        "ref": "rAB=ray A B; rAC=ray A C; cA=circle_cp A B; k1=intersect rAC cA; cB1=circle_cp B k1; cK1=circle_cp k1 B; m1,m2=intersect cB1 cK1; bisA=line m1 m2; rBA=ray B A; rBC=ray B C; cB=circle_cp B A; k2=intersect rBC cB; cA2=circle_cp A k2; cK2=circle_cp k2 A; n1,n2=intersect cA2 cK2; bisB=line n1 n2; cBp=circle_cp B A; e1,e2=intersect bisB cBp; cE1=circle_cp e1 e2; cE2=circle_cp e2 e1; w1,w2=intersect cE1 cE2; extB=line w1 w2; ans=intersect bisA extB 0",
        "expl": ["Пересеките внутреннюю биссектрису угла {A} с внешней биссектрисой угла {B}."],
    },
    {
        "id": 65, "difficulty": 4, "key": "l4_excircle_bc",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Вневписанная окружность к стороне {B}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте вневписанную окружность, касающуюся стороны {B}{C} и продолжений сторон {A}{B} и {A}{C}.",
        "ref": "rAB=ray A B; rAC=ray A C; cA=circle_cp A B; k1=intersect rAC cA; cB1=circle_cp B k1; cK1=circle_cp k1 B; m1,m2=intersect cB1 cK1; bisA=line m1 m2; rBA=ray B A; rBC=ray B C; cB=circle_cp B A; k2=intersect rBC cB; cA2=circle_cp A k2; cK2=circle_cp k2 A; n1,n2=intersect cA2 cK2; bisB=line n1 n2; cBp=circle_cp B A; e1,e2=intersect bisB cBp; cE1=circle_cp e1 e2; cE2=circle_cp e2 e1; w1,w2=intersect cE1 cE2; extB=line w1 w2; Ia=intersect bisA extB 0; f1=circle_cp B Ia; f2=circle_cp C Ia; p1,p2=intersect f1 f2; pl=line p1 p2; T=intersect pl S_BC 0; ans=circle_cp Ia T",
        "expl": ["Найдите центр вневписанной окружности I_a и опустите перпендикуляр на {B}{C}."],
    },
    {
        "id": 66, "difficulty": 4, "key": "l4_circle_center_2pts",
        "setup": "circle_2pts_hidden_center", "letters": ("A", "B"),
        "title": "Центр окружности по двум точкам на ней",
        "prompt": "Дана окружность (центр скрыт) и только две точки {A} и {B} на ней. Постройте центр этой окружности.",
        "ref": "cA=circle_cp A B; C1,C2=intersect C_MAIN cA; c1=circle_cp A B; c2=circle_cp B A; p1,p2=intersect c1 c2; b1=line p1 p2; c3=circle_cp A C1; c4=circle_cp C1 A; q1,q2=intersect c3 c4; b2=line q1 q2; ans=intersect b1 b2 0",
        "expl": ["Возьмите третью точку на окружности через пересечение и постройте два серединных перпендикуляра."],
    },
    {
        "id": 67, "difficulty": 4, "key": "l4_geometric_mean",
        "setup": "seg_ab_inner_c", "letters": ("A", "B", "C"),
        "title": "Среднее геометрическое |{A}{C}| и |{C}{B}|",
        "prompt": "На отрезке {A}{B} отмечена внутренняя точка {C}. Постройте точку на перпендикуляре к {A}{B} в {C}, удалённую от {C} на √(|{A}{C}|·|{C}{B}|).",
        "ref": "c1=circle_cp A B; c2=circle_cp B A; p1,p2=intersect c1 c2; pb=line p1 p2; M=intersect pb S_AB 0; cDiam=circle_cp M A; lAB=line A B; cC=circle_cp C A; e1,e2=intersect lAB cC; u1=circle_cp e1 e2; u2=circle_cp e2 e1; h1,h2=intersect u1 u2; perpC=line h1 h2; ans=intersect perpC cDiam 0",
        "expl": ["Пересеките перпендикуляр в {C} с окружностью на диаметре {A}{B}."],
    },
    {
        "id": 68, "difficulty": 4, "key": "l4_sqrt2_circle",
        "setup": "segment_ab", "letters": ("A", "B"),
        "title": "Окружность радиуса |{A}{B}|·√2",
        "prompt": "Дан отрезок {A}{B}. Постройте окружность с центром в {A} и радиусом |{A}{B}|·√2.",
        "ref": "l=line A B; cB=circle_cp B A; e1,e2=intersect l cB; u1=circle_cp e1 e2; u2=circle_cp e2 e1; h1,h2=intersect u1 u2; perpB=line h1 h2; D=intersect perpB cB 0; ans=circle_cp A D",
        "expl": ["Постройте прямоугольный равнобедренный треугольник с катетами |{A}{B}| и проведите окружность радиуса гипотенузы."],
    },
    {
        "id": 69, "difficulty": 4, "key": "l4_external_common_tangent",
        "setup": "two_equal_circles", "letters": ("A", "B", "C"),
        "title": "Общая внешняя касательная к равным окружностям",
        "prompt": "Даны две равные окружности с центрами {A} и {B} ({C} лежит на первой). Постройте общую внешнюю касательную к этим окружностям.",
        "ref": "l=line A B; cA1=circle_cp A B; e1,e2=intersect l cA1; u1=circle_cp e1 e2; u2=circle_cp e2 e1; h1,h2=intersect u1 u2; pA=line h1 h2; T1=intersect pA C_A 0; cB1=circle_cp B A; f1,f2=intersect l cB1; v1=circle_cp f1 f2; v2=circle_cp f2 f1; k1,k2=intersect v1 v2; pB=line k1 k2; T2=intersect pB C_B 0; ans=line T1 T2",
        "expl": ["Восстановите перпендикуляры к {A}{B} в центрах {A} и {B} и соедините точки пересечения по одну сторону."],
    },
    {
        "id": 70, "difficulty": 4, "key": "l4_incircle_touch_bc",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Точка касания вписанной окружности с {B}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте точку касания вписанной окружности со стороной {B}{C}.",
        "ref": "rAB=ray A B; rAC=ray A C; cA=circle_cp A B; k1=intersect rAC cA; cB1=circle_cp B k1; cK1=circle_cp k1 B; m1,m2=intersect cB1 cK1; bisA=line m1 m2; rBA=ray B A; rBC=ray B C; cB=circle_cp B A; k2=intersect rBC cB; cA2=circle_cp A k2; cK2=circle_cp k2 A; n1,n2=intersect cA2 cK2; bisB=line n1 n2; I=intersect bisA bisB 0; f1=circle_cp B I; f2=circle_cp C I; r1,r2=intersect f1 f2; pl=line r1 r2; ans=intersect pl S_BC 0",
        "expl": ["Опустите перпендикуляр из центра вписанной окружности I на сторону {B}{C}."],
    },
    {
        "id": 71, "difficulty": 4, "key": "l4_incircle_touch_ab",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Точка касания вписанной окружности с {A}{B}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте точку касания вписанной окружности со стороной {A}{B}.",
        "ref": "rAB=ray A B; rAC=ray A C; cA=circle_cp A B; k1=intersect rAC cA; cB1=circle_cp B k1; cK1=circle_cp k1 B; m1,m2=intersect cB1 cK1; bisA=line m1 m2; rBA=ray B A; rBC=ray B C; cB=circle_cp B A; k2=intersect rBC cB; cA2=circle_cp A k2; cK2=circle_cp k2 A; n1,n2=intersect cA2 cK2; bisB=line n1 n2; I=intersect bisA bisB 0; f1=circle_cp A I; f2=circle_cp B I; r1,r2=intersect f1 f2; pl=line r1 r2; ans=intersect pl S_AB 0",
        "expl": ["Опустите перпендикуляр из инцентра I на сторону {A}{B}."],
    },
    {
        "id": 72, "difficulty": 4, "key": "l4_incircle_touch_ca",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Точка касания вписанной окружности с {C}{A}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте точку касания вписанной окружности со стороной {C}{A}.",
        "ref": "rAB=ray A B; rAC=ray A C; cA=circle_cp A B; k1=intersect rAC cA; cB1=circle_cp B k1; cK1=circle_cp k1 B; m1,m2=intersect cB1 cK1; bisA=line m1 m2; rBA=ray B A; rBC=ray B C; cB=circle_cp B A; k2=intersect rBC cB; cA2=circle_cp A k2; cK2=circle_cp k2 A; n1,n2=intersect cA2 cK2; bisB=line n1 n2; I=intersect bisA bisB 0; f1=circle_cp C I; f2=circle_cp A I; r1,r2=intersect f1 f2; pl=line r1 r2; ans=intersect pl S_CA 0",
        "expl": ["Опустите перпендикуляр из инцентра I на сторону {C}{A}."],
    },
    {
        "id": 73, "difficulty": 4, "key": "l4_sqrt3_circle",
        "setup": "segment_ab", "letters": ("A", "B"),
        "title": "Окружность радиуса |{A}{B}|·√3",
        "prompt": "Дан отрезок {A}{B}. Постройте окружность с центром в {A} и радиусом |{A}{B}|·√3.",
        "ref": "c1=circle_cp A B; c2=circle_cp B A; p1,p2=intersect c1 c2; ans=circle_cp p1 p2",
        "expl": ["Расстояние между точками пересечения окружностей радиуса |{A}{B}| из {A} и {B} равно |{A}{B}|·√3."],
    },
    {
        "id": 74, "difficulty": 4, "key": "l4_sqrt5_circle",
        "setup": "segment_ab", "letters": ("A", "B"),
        "title": "Окружность радиуса |{A}{B}|·√5",
        "prompt": "Дан отрезок {A}{B}. Постройте окружность с центром в {A} и радиусом |{A}{B}|·√5.",
        "ref": "l=line A B; c1=circle_cp B A; p2=intersect l c1 1; cB=circle_cp B A; e1,e2=intersect l cB; u1=circle_cp e1 e2; u2=circle_cp e2 e1; h1,h2=intersect u1 u2; perpB=line h1 h2; c2=circle_cp p2 A; Q=intersect perpB c2 0; ans=circle_cp A Q",
        "expl": ["Используйте прямоугольный треугольник с катетами |{A}{B}| и 2·|{A}{B}|."],
    },
    {
        "id": 75, "difficulty": 4, "key": "l4_excenter_ca",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Центр вневписанной окружности к {C}{A}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте центр вневписанной окружности, касающейся стороны {C}{A}.",
        "ref": "rBA=ray B A; rBC=ray B C; cB=circle_cp B A; k2=intersect rBC cB; cA2=circle_cp A k2; cK2=circle_cp k2 A; n1,n2=intersect cA2 cK2; bisB=line n1 n2; rAB=ray A B; rAC=ray A C; cA=circle_cp A B; k1=intersect rAC cA; cB1=circle_cp B k1; cK1=circle_cp k1 B; m1,m2=intersect cB1 cK1; bisA=line m1 m2; cAp=circle_cp A B; e1,e2=intersect bisA cAp; cE1=circle_cp e1 e2; cE2=circle_cp e2 e1; w1,w2=intersect cE1 cE2; extA=line w1 w2; ans=intersect bisB extA 0",
        "expl": ["Пересеките внутреннюю биссектрису угла {B} с внешней биссектрисой угла {A}."],
    },
    {
        "id": 76, "difficulty": 4, "key": "l4_excenter_ab",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Центр вневписанной окружности к {A}{B}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте центр вневписанной окружности, касающейся стороны {A}{B}.",
        "ref": "rCA=ray C A; rCB=ray C B; cC=circle_cp C A; k3=intersect rCB cC; cA3=circle_cp A k3; cK3=circle_cp k3 A; m1,m2=intersect cA3 cK3; bisC=line m1 m2; rAB=ray A B; rAC=ray A C; cA=circle_cp A B; k1=intersect rAC cA; cB1=circle_cp B k1; cK1=circle_cp k1 B; n1,n2=intersect cB1 cK1; bisA=line n1 n2; cAp=circle_cp A B; e1,e2=intersect bisA cAp; cE1=circle_cp e1 e2; cE2=circle_cp e2 e1; w1,w2=intersect cE1 cE2; extA=line w1 w2; ans=intersect bisC extA 0",
        "expl": ["Пересеките внутреннюю биссектрису угла {C} с внешней биссектрисой угла {A}."],
    },
    {
        "id": 77, "difficulty": 4, "key": "l4_square_diagonal_circle",
        "setup": "square", "letters": ("A", "B", "C", "D"),
        "title": "Окружность с центром {A} через {C}",
        "prompt": "Дан квадрат {A}{B}{C}{D}. Постройте окружность с центром в {A} и радиусом |{A}{B}|·√2.",
        "ref": "ans=circle_cp A C",
        "expl": ["Диагональ квадрата {A}{C} равна |{A}{B}|·√2."],
    },
    {
        "id": 78, "difficulty": 4, "key": "l4_medial_circumcenter_eq_9pt",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Середина отрезка OH (центр Эйлера)",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте середину отрезка между ортоцентром H и центром описанной окружности O.",
        "ref": "cA=circle_cp A B; cB=circle_cp B A; p1,p2=intersect cA cB; b1=line p1 p2; cB2=circle_cp B C; cC=circle_cp C B; q1,q2=intersect cB2 cC; b2=line q1 q2; O=intersect b1 b2 0; hA1=circle_cp B A; hA2=circle_cp C A; r1,r2=intersect hA1 hA2; h1=line r1 r2; hB1=circle_cp A B; hB2=circle_cp C B; s1,s2=intersect hB1 hB2; h2=line s1 s2; H=intersect h1 h2 0; d1=circle_cp O H; d2=circle_cp H O; u1,u2=intersect d1 d2; pb=line u1 u2; lOH=line O H; ans=intersect pb lOH 0",
        "expl": ["Середина OH совпадает с центром окружности девяти точек."],
    },
    {
        "id": 79, "difficulty": 4, "key": "l4_equal_circles_radical_axis",
        "setup": "two_equal_circles", "letters": ("A", "B", "C"),
        "title": "Радикальная ось двух равных окружностей",
        "prompt": "Даны две равные окружности с центрами {A} и {B} ({C} на первой). Постройте их радикальную ось.",
        "ref": "c1=circle_cp A B; c2=circle_cp B A; p1,p2=intersect c1 c2; ans=line p1 p2",
        "expl": ["Радикальная ось двух равных окружностей — серединный перпендикуляр к отрезку центров {A}{B}."],
    },
    {
        "id": 80, "difficulty": 4, "key": "l4_nine_point_circle_alt",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Окружность через основания высот △{A}{B}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте окружность, проходящую через основания всех трёх высот (ортотреугольник).",
        "ref": "c1=circle_cp B A; c2=circle_cp C A; p1,p2=intersect c1 c2; h1=line p1 p2; lBC=line B C; Ha=intersect h1 lBC 0; c3=circle_cp A B; c4=circle_cp C B; q1,q2=intersect c3 c4; h2=line q1 q2; lCA=line C A; Hb=intersect h2 lCA 0; c5=circle_cp A C; c6=circle_cp B C; r1,r2=intersect c5 c6; h3=line r1 r2; lAB=line A B; Hc=intersect h3 lAB 0; d1=circle_cp Ha Hb; d2=circle_cp Hb Ha; u1,u2=intersect d1 d2; b1=line u1 u2; d3=circle_cp Hb Hc; d4=circle_cp Hc Hb; v1,v2=intersect d3 d4; b2=line v1 v2; N=intersect b1 b2 0; ans=circle_cp N Ha",
        "expl": ["Эта окружность — окружность девяти точек; найдите основания высот и постройте описанную вокруг них окружность."],
    },

    # ========================= УРОВЕНЬ 5 (20 задач — олимпиадный) =========================
    {
        "id": 81, "difficulty": 5, "key": "l5_spieker_center",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Центр Шпикера треугольника {A}{B}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте центр Шпикера (центр вписанной окружности серединного треугольника).",
        "ref": "c1=circle_cp A B; c2=circle_cp B A; p1,p2=intersect c1 c2; pb1=line p1 p2; m1=intersect pb1 S_AB 0; c3=circle_cp B C; c4=circle_cp C B; q1,q2=intersect c3 c4; pb2=line q1 q2; m2=intersect pb2 S_BC 0; c5=circle_cp C A; c6=circle_cp A C; r1,r2=intersect c5 c6; pb3=line r1 r2; m3=intersect pb3 S_CA 0; r12=ray m1 m2; r13=ray m1 m3; cm1=circle_cp m1 m2; k1=intersect r13 cm1; cb1=circle_cp m2 k1; ck1=circle_cp k1 m2; u1,u2=intersect cb1 ck1; bis1=line u1 u2; r21=ray m2 m1; r23=ray m2 m3; cm2=circle_cp m2 m1; k2=intersect r23 cm2; cb2=circle_cp m1 k2; ck2=circle_cp k2 m1; v1,v2=intersect cb2 ck2; bis2=line v1 v2; ans=intersect bis1 bis2 0",
        "expl": ["Постройте середины сторон и найдите пересечение двух биссектрис серединного треугольника."],
    },
    {
        "id": 82, "difficulty": 5, "key": "l5_spieker_circle",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Окружность Шпикера △{A}{B}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте окружность Шпикера (вписанную окружность серединного треугольника).",
        "ref": "c1=circle_cp A B; c2=circle_cp B A; p1,p2=intersect c1 c2; pb1=line p1 p2; m1=intersect pb1 S_AB 0; c3=circle_cp B C; c4=circle_cp C B; q1,q2=intersect c3 c4; pb2=line q1 q2; m2=intersect pb2 S_BC 0; c5=circle_cp C A; c6=circle_cp A C; r1,r2=intersect c5 c6; pb3=line r1 r2; m3=intersect pb3 S_CA 0; r12=ray m1 m2; r13=ray m1 m3; cm1=circle_cp m1 m2; k1=intersect r13 cm1; cb1=circle_cp m2 k1; ck1=circle_cp k1 m2; u1,u2=intersect cb1 ck1; bis1=line u1 u2; r21=ray m2 m1; r23=ray m2 m3; cm2=circle_cp m2 m1; k2=intersect r23 cm2; cb2=circle_cp m1 k2; ck2=circle_cp k2 m1; v1,v2=intersect cb2 ck2; bis2=line v1 v2; S=intersect bis1 bis2 0; f1=circle_cp m1 S; f2=circle_cp m2 S; w1,w2=intersect f1 f2; pl=line w1 w2; l12=line m1 m2; T=intersect pl l12 0; ans=circle_cp S T",
        "expl": ["Найдите центр Шпикера S и опустите перпендикуляр на сторону серединного треугольника."],
    },
    {
        "id": 83, "difficulty": 5, "key": "l5_nagel_point",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Точка Нагеля треугольника {A}{B}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте точку Нагеля (пересечение отрезков от вершин к точкам касания вневписанных окружностей).",
        "ref": "rAB=ray A B; rAC=ray A C; cA=circle_cp A B; k1=intersect rAC cA; cB1=circle_cp B k1; cK1=circle_cp k1 B; m1,m2=intersect cB1 cK1; bisA=line m1 m2; rBA=ray B A; rBC=ray B C; cB=circle_cp B A; k2=intersect rBC cB; cA2=circle_cp A k2; cK2=circle_cp k2 A; n1,n2=intersect cA2 cK2; bisB=line n1 n2; cBp=circle_cp B A; e1,e2=intersect bisB cBp; cE1=circle_cp e1 e2; cE2=circle_cp e2 e1; w1,w2=intersect cE1 cE2; extB=line w1 w2; Ia=intersect bisA extB 0; f1=circle_cp B Ia; f2=circle_cp C Ia; p1,p2=intersect f1 f2; pl1=line p1 p2; Ta=intersect pl1 S_BC 0; na1=line A Ta; cAp=circle_cp A B; g1,g2=intersect bisA cAp; cG1=circle_cp g1 g2; cG2=circle_cp g2 g1; z1,z2=intersect cG1 cG2; extA=line z1 z2; Ib=intersect bisB extA 0; f3=circle_cp A Ib; f4=circle_cp C Ib; q1,q2=intersect f3 f4; pl2=line q1 q2; Tb=intersect pl2 S_CA 0; na2=line B Tb; ans=intersect na1 na2 0",
        "expl": ["Найдите точки касания вневписанных окружностей со сторонами {B}{C} и {C}{A} и соедините их с противоположными вершинами."],
    },
    {
        "id": 84, "difficulty": 5, "key": "l5_gergonne_point",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Точка Жергонна треугольника {A}{B}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте точку Жергонна (пересечение чевиан к точкам касания вписанной окружности).",
        "ref": "rAB=ray A B; rAC=ray A C; cA=circle_cp A B; k1=intersect rAC cA; cB1=circle_cp B k1; cK1=circle_cp k1 B; m1,m2=intersect cB1 cK1; bisA=line m1 m2; rBA=ray B A; rBC=ray B C; cB=circle_cp B A; k2=intersect rBC cB; cA2=circle_cp A k2; cK2=circle_cp k2 A; n1,n2=intersect cA2 cK2; bisB=line n1 n2; I=intersect bisA bisB 0; f1=circle_cp B I; f2=circle_cp C I; p1,p2=intersect f1 f2; pl1=line p1 p2; Ta=intersect pl1 S_BC 0; f3=circle_cp A I; f4=circle_cp C I; q1,q2=intersect f3 f4; pl2=line q1 q2; Tb=intersect pl2 S_CA 0; g1=line A Ta; g2=line B Tb; ans=intersect g1 g2 0",
        "expl": ["Найдите инцентр I, опустите перпендикуляры на {B}{C} и {C}{A}, и пересеките прямые {A}T_a и {B}T_b."],
    },
    {
        "id": 85, "difficulty": 5, "key": "l5_midarc_bc",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Середина меньшей дуги {B}{C} описанной окружности",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте точку — середину дуги {B}{C} описанной окружности, не содержащей вершину {A}.",
        "ref": "cA=circle_cp A B; cB=circle_cp B A; p1,p2=intersect cA cB; b1=line p1 p2; cB2=circle_cp B C; cC=circle_cp C B; q1,q2=intersect cB2 cC; b2=line q1 q2; O=intersect b1 b2 0; cc=circle_cp O A; rAB=ray A B; rAC=ray A C; c1=circle_cp A B; k1=intersect rAC c1; c2=circle_cp B k1; c3=circle_cp k1 B; m1,m2=intersect c2 c3; bisA=line m1 m2; ans=intersect bisA cc 0",
        "expl": ["Внутренняя биссектриса угла {A} пересекает описанную окружность в середине дуги {B}{C}."],
    },
    {
        "id": 86, "difficulty": 5, "key": "l5_excircle_ca",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Вневписанная окружность к стороне {C}{A}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте вневписанную окружность, касающуюся стороны {C}{A}.",
        "ref": "rBA=ray B A; rBC=ray B C; cB=circle_cp B A; k2=intersect rBC cB; cA2=circle_cp A k2; cK2=circle_cp k2 A; n1,n2=intersect cA2 cK2; bisB=line n1 n2; rAB=ray A B; rAC=ray A C; cA=circle_cp A B; k1=intersect rAC cA; cB1=circle_cp B k1; cK1=circle_cp k1 B; m1,m2=intersect cB1 cK1; bisA=line m1 m2; cAp=circle_cp A B; e1,e2=intersect bisA cAp; cE1=circle_cp e1 e2; cE2=circle_cp e2 e1; w1,w2=intersect cE1 cE2; extA=line w1 w2; Ib=intersect bisB extA 0; f1=circle_cp C Ib; f2=circle_cp A Ib; p1,p2=intersect f1 f2; pl=line p1 p2; T=intersect pl S_CA 0; ans=circle_cp Ib T",
        "expl": ["Найдите центр вневписанной окружности I_b и опустите перпендикуляр на {C}{A}."],
    },
    {
        "id": 87, "difficulty": 5, "key": "l5_excircle_ab",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Вневписанная окружность к стороне {A}{B}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте вневписанную окружность, касающуюся стороны {A}{B}.",
        "ref": "rCA=ray C A; rCB=ray C B; cC=circle_cp C A; k3=intersect rCB cC; cA3=circle_cp A k3; cK3=circle_cp k3 A; m1,m2=intersect cA3 cK3; bisC=line m1 m2; rAB=ray A B; rAC=ray A C; cA=circle_cp A B; k1=intersect rAC cA; cB1=circle_cp B k1; cK1=circle_cp k1 B; n1,n2=intersect cB1 cK1; bisA=line n1 n2; cAp=circle_cp A B; e1,e2=intersect bisA cAp; cE1=circle_cp e1 e2; cE2=circle_cp e2 e1; w1,w2=intersect cE1 cE2; extA=line w1 w2; Ic=intersect bisC extA 0; f1=circle_cp A Ic; f2=circle_cp B Ic; p1,p2=intersect f1 f2; pl=line p1 p2; T=intersect pl S_AB 0; ans=circle_cp Ic T",
        "expl": ["Найдите центр вневписанной окружности I_c и опустите перпендикуляр на {A}{B}."],
    },
    {
        "id": 88, "difficulty": 5, "key": "l5_de_longchamps_point",
        "setup": "scalene_triangle", "letters": ("A", "B", "C"),
        "title": "Точка де Лоншама △{A}{B}{C}",
        "prompt": "Дан разносторонний треугольник {A}{B}{C}. Постройте точку де Лоншама (симметричную ортоцентру H относительно центра описанной окружности O).",
        "ref": "cA=circle_cp A B; cB=circle_cp B A; p1,p2=intersect cA cB; b1=line p1 p2; cB2=circle_cp B C; cC=circle_cp C B; q1,q2=intersect cB2 cC; b2=line q1 q2; O=intersect b1 b2 0; hA1=circle_cp B A; hA2=circle_cp C A; r1,r2=intersect hA1 hA2; h1=line r1 r2; hB1=circle_cp A B; hB2=circle_cp C B; s1,s2=intersect hB1 hB2; h2=line s1 s2; H=intersect h1 h2 0; lOH=line O H; cOH=circle_cp O H; ans=intersect lOH cOH 0",
        "expl": ["Найдите O и H, проведите прямую OH и отразите H относительно O окружностью (O, H)."],
    },
    {
        "id": 89, "difficulty": 5, "key": "l5_internal_common_tangent_eq",
        "setup": "two_equal_circles", "letters": ("A", "B", "C"),
        "title": "Общая внутренняя касательная к равным окружностям",
        "prompt": "Даны две равные окружности с центрами {A} и {B} ({C} на первой). Постройте общую внутреннюю касательную к этим двум окружностям.",
        "ref": "c1=circle_cp A B; c2=circle_cp B A; p1,p2=intersect c1 c2; pb=line p1 p2; l=line A B; M=intersect pb l 0; d1=circle_cp A M; d2=circle_cp M A; u1,u2=intersect d1 d2; pb2=line u1 u2; m2=intersect pb2 l 0; cm=circle_cp m2 A; T=intersect C_A cm 0; ans=line M T",
        "expl": ["Найдите середину M отрезка центров {A}{B} и проведите касательную из M к первой окружности."],
    },
    {
        "id": 90, "difficulty": 5, "key": "l5_orthic_circumcircle_radius_pt",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Середина отрезка между основанием высоты из {A} и {B}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте точку — середину стороны H_a H_b ортотреугольника.",
        "ref": "c1=circle_cp B A; c2=circle_cp C A; p1,p2=intersect c1 c2; h1=line p1 p2; lBC=line B C; Ha=intersect h1 lBC 0; c3=circle_cp A B; c4=circle_cp C B; q1,q2=intersect c3 c4; h2=line q1 q2; lCA=line C A; Hb=intersect h2 lCA 0; d1=circle_cp Ha Hb; d2=circle_cp Hb Ha; u1,u2=intersect d1 d2; pb=line u1 u2; lhh=line Ha Hb; ans=intersect pb lhh 0",
        "expl": ["Постройте основания высот H_a и H_b и найдите середину отрезка H_a H_b."],
    },
    {
        "id": 91, "difficulty": 5, "key": "l5_orthic_side_ab",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Прямая стороны H_a H_b ортотреугольника",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте прямую, проходящую через основания высот из вершин {A} и {B}.",
        "ref": "c1=circle_cp B A; c2=circle_cp C A; p1,p2=intersect c1 c2; h1=line p1 p2; lBC=line B C; Ha=intersect h1 lBC 0; c3=circle_cp A B; c4=circle_cp C B; q1,q2=intersect c3 c4; h2=line q1 q2; lCA=line C A; Hb=intersect h2 lCA 0; ans=line Ha Hb",
        "expl": ["Найдите основания высот H_a и H_b и проведите через них прямую."],
    },
    {
        "id": 92, "difficulty": 5, "key": "l5_polar_tangent_perp_check",
        "setup": "circle_and_outside_pt", "letters": ("A", "B", "C"),
        "title": "Основание поляры точки {C} на прямой {A}{C}",
        "prompt": "Дана окружность с центром {A} (через {B}) и точка {C} вне неё. Постройте точку пересечения хорды касания (поляры {C}) с прямой {A}{C}.",
        "ref": "l=line A C; c1=circle_cp A C; c2=circle_cp C A; i1,i2=intersect c1 c2; pb=line i1 i2; m=intersect pb l 0; cm=circle_cp m A; t1,t2=intersect C_MAIN cm; pol=line t1 t2; ans=intersect pol l 0",
        "expl": ["Постройте обе точки касания из {C}, соедините их прямой и найдите её пересечение с {A}{C}."],
    },
    {
        "id": 93, "difficulty": 5, "key": "l5_inversion_of_c",
        "setup": "circle_and_outside_pt", "letters": ("A", "B", "C"),
        "title": "Инверсия точки {C} относительно окружности",
        "prompt": "Дана окружность с центром {A} (через {B}) и точка {C} вне неё. Постройте образ точки {C} при инверсии относительно этой окружности.",
        "ref": "l=line A C; c1=circle_cp A C; c2=circle_cp C A; i1,i2=intersect c1 c2; pb=line i1 i2; m=intersect pb l 0; cm=circle_cp m A; t1,t2=intersect C_MAIN cm; pol=line t1 t2; ans=intersect pol l 0",
        "expl": ["Образ внешней точки {C} при инверсии — пересечение поляры {C} (хорды касания) с лучом {A}{C}."],
    },
    {
        "id": 94, "difficulty": 5, "key": "l5_tangent_at_a_to_circumcircle",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Касательная к описанной окружности в {A}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте касательную к описанной окружности треугольника в вершине {A}.",
        "ref": "cA=circle_cp A B; cB=circle_cp B A; p1,p2=intersect cA cB; b1=line p1 p2; cB2=circle_cp B C; cC=circle_cp C B; q1,q2=intersect cB2 cC; b2=line q1 q2; O=intersect b1 b2 0; lAO=line A O; cAp=circle_cp A O; e1,e2=intersect lAO cAp; u1=circle_cp e1 e2; u2=circle_cp e2 e1; h1,h2=intersect u1 u2; ans=line h1 h2",
        "expl": ["Найдите центр описанной окружности O и восстановите перпендикуляр к радиусу {A}O в точке {A}."],
    },
    {
        "id": 95, "difficulty": 5, "key": "l5_tangent_at_b_to_circumcircle",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Касательная к описанной окружности в {B}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте касательную к описанной окружности треугольника в вершине {B}.",
        "ref": "cA=circle_cp A B; cB=circle_cp B A; p1,p2=intersect cA cB; b1=line p1 p2; cB2=circle_cp B C; cC=circle_cp C B; q1,q2=intersect cB2 cC; b2=line q1 q2; O=intersect b1 b2 0; lBO=line B O; cBp=circle_cp B O; e1,e2=intersect lBO cBp; u1=circle_cp e1 e2; u2=circle_cp e2 e1; h1,h2=intersect u1 u2; ans=line h1 h2",
        "expl": ["Найдите центр описанной окружности O и восстановите перпендикуляр к {B}O в точке {B}."],
    },
    {
        "id": 96, "difficulty": 5, "key": "l5_tangent_at_c_to_circumcircle",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Касательная к описанной окружности в {C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте касательную к описанной окружности треугольника в вершине {C}.",
        "ref": "cA=circle_cp A B; cB=circle_cp B A; p1,p2=intersect cA cB; b1=line p1 p2; cB2=circle_cp B C; cC=circle_cp C B; q1,q2=intersect cB2 cC; b2=line q1 q2; O=intersect b1 b2 0; lCO=line C O; cCp=circle_cp C O; e1,e2=intersect lCO cCp; u1=circle_cp e1 e2; u2=circle_cp e2 e1; h1,h2=intersect u1 u2; ans=line h1 h2",
        "expl": ["Найдите центр описанной окружности O и восстановите перпендикуляр к {C}O в точке {C}."],
    },
    {
        "id": 97, "difficulty": 5, "key": "l5_symmedian_intersection_bc",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Пересечение касательных в {B} и {C} к описанной окружности",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте точку пересечения касательных к описанной окружности, проведённых в вершинах {B} и {C}.",
        "ref": "cA=circle_cp A B; cB=circle_cp B A; p1,p2=intersect cA cB; b1=line p1 p2; cB2=circle_cp B C; cC=circle_cp C B; q1,q2=intersect cB2 cC; b2=line q1 q2; O=intersect b1 b2 0; lBO=line B O; cBp=circle_cp B O; e1,e2=intersect lBO cBp; u1=circle_cp e1 e2; u2=circle_cp e2 e1; h1,h2=intersect u1 u2; tB=line h1 h2; lCO=line C O; cCp=circle_cp C O; f1,f2=intersect lCO cCp; v1=circle_cp f1 f2; v2=circle_cp f2 f1; k1,k2=intersect v1 v2; tC=line k1 k2; ans=intersect tB tC 0",
        "expl": ["Постройте касательные к описанной окружности в вершинах {B} и {C} и отметьте их пересечение."],
    },
    {
        "id": 98, "difficulty": 5, "key": "l5_circumcircle_touch_incircle_midpoint",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Середина отрезка O–I",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте середину отрезка между центром описанной окружности O и центром вписанной окружности I.",
        "ref": "cA=circle_cp A B; cB=circle_cp B A; p1,p2=intersect cA cB; b1=line p1 p2; cB2=circle_cp B C; cC=circle_cp C B; q1,q2=intersect cB2 cC; b2=line q1 q2; O=intersect b1 b2 0; rAB=ray A B; rAC=ray A C; c1=circle_cp A B; k1=intersect rAC c1; c2=circle_cp B k1; c3=circle_cp k1 B; m1,m2=intersect c2 c3; bisA=line m1 m2; rBA=ray B A; rBC=ray B C; c4=circle_cp B A; k2=intersect rBC c4; c5=circle_cp A k2; c6=circle_cp k2 A; n1,n2=intersect c5 c6; bisB=line n1 n2; I=intersect bisA bisB 0; d1=circle_cp O I; d2=circle_cp I O; u1,u2=intersect d1 d2; pb=line u1 u2; lOI=line O I; ans=intersect pb lOI 0",
        "expl": ["Постройте O и I, затем найдите середину отрезка OI."],
    },
    {
        "id": 99, "difficulty": 5, "key": "l5_reflection_of_h_across_midpoint_bc",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Симметрия ортоцентра H относительно середины {B}{C}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте точку, симметричную ортоцентру H относительно середины стороны {B}{C}.",
        "ref": "c1=circle_cp B A; c2=circle_cp C A; p1,p2=intersect c1 c2; h1=line p1 p2; c3=circle_cp A B; c4=circle_cp C B; q1,q2=intersect c3 c4; h2=line q1 q2; H=intersect h1 h2 0; c5=circle_cp B C; c6=circle_cp C B; r1,r2=intersect c5 c6; pb=line r1 r2; M=intersect pb S_BC 0; lHM=line H M; cMH=circle_cp M H; ans=intersect lHM cMH 0",
        "expl": ["Найдите ортоцентр H и середину M стороны {B}{C}, затем отразите H относительно M."],
    },
    {
        "id": 100, "difficulty": 5, "key": "l5_symmedian_through_a",
        "setup": "triangle_abc", "letters": ("A", "B", "C"),
        "title": "Симедиана треугольника {A}{B}{C} из {A}",
        "prompt": "Дан треугольник {A}{B}{C}. Постройте прямую — симедиану из вершины {A} (проходящую через {A} и точку пересечения касательных в {B} и {C}).",
        "ref": "cA=circle_cp A B; cB=circle_cp B A; p1,p2=intersect cA cB; b1=line p1 p2; cB2=circle_cp B C; cC=circle_cp C B; q1,q2=intersect cB2 cC; b2=line q1 q2; O=intersect b1 b2 0; lBO=line B O; cBp=circle_cp B O; e1,e2=intersect lBO cBp; u1=circle_cp e1 e2; u2=circle_cp e2 e1; h1,h2=intersect u1 u2; tB=line h1 h2; lCO=line C O; cCp=circle_cp C O; f1,f2=intersect lCO cCp; v1=circle_cp f1 f2; v2=circle_cp f2 f1; k1,k2=intersect v1 v2; tC=line k1 k2; K=intersect tB tC 0; ans=line A K",
        "expl": ["Постройте касательные к описанной окружности в {B} и {C} и соедините их пересечение с вершиной {A}."],
    },
)

TASKS_BY_LEVEL: dict[int, tuple[dict[str, Any], ...]] = {
    lvl: tuple(t for t in TASK_BANK if t["difficulty"] == lvl)
    for lvl in range(1, 6)
}
TASKS_BY_KEY: dict[str, dict[str, Any]] = {t["key"]: t for t in TASK_BANK}


# ==============================================================================
# 7. Семплирование случайных невырожденных конфигураций и построение сцен
# ==============================================================================
def _triangle_angles_deg(a: PointVal, b: PointVal, c: PointVal) -> tuple[float, float, float]:
    ang_a = make_angle(b, a, c)
    ang_b = make_angle(a, b, c)
    ang_c = make_angle(a, c, b)
    if ang_a is None or ang_b is None or ang_c is None:
        return 0.0, 0.0, 0.0
    return ang_a.degrees, ang_b.degrees, ang_c.degrees


def _triangle_area(a: PointVal, b: PointVal, c: PointVal) -> float:
    return 0.5 * abs((b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x))


def _sample_two_points(
    rng: random.Random, min_dist: float, max_dist: float, box: float
) -> tuple[tuple[float, float], tuple[float, float]]:
    for _ in range(120):
        ax, ay = round(rng.uniform(-box, box), 2), round(rng.uniform(-box * 0.72, box * 0.72), 2)
        bx, by = round(rng.uniform(-box, box), 2), round(rng.uniform(-box * 0.72, box * 0.72), 2)
        d = math.hypot(bx - ax, by - ay)
        if min_dist <= d <= max_dist:
            return (ax, ay), (bx, by)
    return (-1.8, -1.0), (1.8, -0.6)


def _sample_three_points(
    rng: random.Random, *, scalene: bool = False
) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float]]:
    for _ in range(200):
        pts = [
            (round(rng.uniform(-3.8, 3.8), 2), round(rng.uniform(-2.8, 2.8), 2))
            for _ in range(3)
        ]
        pa, pb, pc = (PointVal(x, y) for x, y in pts)
        d1, d2, d3 = dist(pa, pb), dist(pb, pc), dist(pc, pa)
        if min(d1, d2, d3) < 1.9:
            continue
        if _triangle_area(pa, pb, pc) < 2.0:
            continue
        angles = _triangle_angles_deg(pa, pb, pc)
        if not all(32.0 <= ang <= 118.0 for ang in angles):
            continue
        if scalene and min(abs(d1 - d2), abs(d2 - d3), abs(d3 - d1)) < 0.45:
            continue
        return pts[0], pts[1], pts[2]
    return (-2.6, -1.5), (2.4, -1.1), (-0.4, 2.3)


def _sample_circle_and_outside(
    rng: random.Random,
) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float]]:
    for _ in range(120):
        ax, ay = round(rng.uniform(-2.2, 1.0), 2), round(rng.uniform(-1.5, 1.5), 2)
        r = round(rng.uniform(1.1, 1.8), 2)
        ang_b = rng.uniform(0, TAU)
        bx, by = round(ax + r * math.cos(ang_b), 2), round(ay + r * math.sin(ang_b), 2)
        ang_c = rng.uniform(0, TAU)
        dc = round(rng.uniform(r + 1.2, r + 2.4), 2)
        cx, cy = round(ax + dc * math.cos(ang_c), 2), round(ay + dc * math.sin(ang_c), 2)
        if -4.8 <= cx <= 4.8 and -3.5 <= cy <= 3.5:
            return (ax, ay), (bx, by), (cx, cy)
    return (-1.5, 0.0), (0.0, 0.0), (2.6, 1.4)


def _sample_line_and_two_same_side(
    rng: random.Random,
) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float], tuple[float, float]]:
    for _ in range(150):
        a_xy, b_xy = _sample_two_points(rng, 2.5, 4.5, 3.0)
        pa, pb = PointVal(*a_xy), PointVal(*b_xy)
        line = make_line(pa, pb)
        if line is None:
            continue
        cx, cy = round(rng.uniform(-3.0, 3.0), 2), round(rng.uniform(-2.5, 2.5), 2)
        dx, dy = round(rng.uniform(-3.0, 3.0), 2), round(rng.uniform(-2.5, 2.5), 2)
        pc, pd = PointVal(cx, cy), PointVal(dx, dy)
        if dist(pc, pd) < 1.3 or line.distance_to(pc) < 0.7 or line.distance_to(pd) < 0.7:
            continue
        if min(dist(pa, pc), dist(pa, pd), dist(pb, pc), dist(pb, pd)) < 0.9:
            continue
        pb_cd = make_perp_bisector(pc, pd)
        if pb_cd is None:
            continue
        inter, _ = intersect_pair(pb_cd, line)
        if inter is not None and -4.5 <= inter.x <= 4.5 and -3.4 <= inter.y <= 3.4:
            return a_xy, b_xy, (cx, cy), (dx, dy)
    return (-3.0, -1.5), (3.0, -1.5), (-1.2, 1.4), (1.4, 0.7)


def _sample_two_equal_circles(
    rng: random.Random,
) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float]]:
    for _ in range(120):
        a_xy, b_xy = _sample_two_points(rng, 2.8, 4.8, 3.2)
        d = math.hypot(b_xy[0] - a_xy[0], b_xy[1] - a_xy[1])
        r = round(rng.uniform(0.75, min(1.3, d * 0.36)), 2)
        ang = rng.uniform(0, TAU)
        cx = round(a_xy[0] + r * math.cos(ang), 2)
        cy = round(a_xy[1] + r * math.sin(ang), 2)
        if math.hypot(cx - b_xy[0], cy - b_xy[1]) > 0.8:
            return a_xy, b_xy, (cx, cy)
    return (-2.2, -0.3), (2.2, 0.3), (-2.2, 0.8)


def _sample_seg_and_ray(
    rng: random.Random,
) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float], tuple[float, float]]:
    for _ in range(120):
        a_xy, b_xy = _sample_two_points(rng, 1.4, 2.8, 3.5)
        c_xy, d_xy = _sample_two_points(rng, 1.4, 2.8, 3.5)
        pts = [PointVal(*a_xy), PointVal(*b_xy), PointVal(*c_xy), PointVal(*d_xy)]
        if min(dist(pts[i], pts[j]) for i in range(4) for j in range(i + 1, 4)) >= 0.8:
            return a_xy, b_xy, c_xy, d_xy
    return (-3.2, 1.5), (-1.2, 2.0), (-2.0, -1.2), (1.5, -0.8)


def _build_scene_for_task(
    task_spec: dict[str, Any], rng: random.Random, labels: dict[str, str]
) -> GeometryScene:
    scene = GeometryScene(min_free_dist=0.35, allowed_tools=ALL_TOOLS)
    setup = task_spec["setup"]
    edge = GEOGEBRA_COLORS["segment_2p"]

    if setup == "square":
        a_xy, b_xy = _sample_two_points(rng, 1.8, 3.0, 2.0)
        _build_ideal_square(scene, a_xy, b_xy, labels)

    elif setup == "rhombus":
        a_xy, b_xy = _sample_two_points(rng, 1.9, 3.0, 2.2)
        ang_off = rng.choice([-1, 1]) * rng.uniform(math.radians(52), math.radians(122))
        _build_ideal_rhombus(scene, a_xy, b_xy, ang_off, labels)

    elif setup == "rectangle":
        a_xy, b_xy = _sample_two_points(rng, 2.0, 3.2, 2.0)
        ratio = rng.uniform(0.55, 0.85)
        _build_ideal_rectangle(scene, a_xy, b_xy, ratio, labels)

    elif setup == "segment_ab":
        a_xy, b_xy = _sample_two_points(rng, 2.0, 4.6, 3.5)
        pa = scene.add_free_point(*a_xy, owner="system", deletable=False, label=labels["A"], node_id="A", record_history=False)
        pb = scene.add_free_point(*b_xy, owner="system", deletable=False, label=labels["B"], node_id="B", record_history=False)
        scene.add_segment(pa, pb, owner="system", deletable=False, color=edge, node_id="S_AB", record_history=False)

    elif setup == "two_points":
        a_xy, b_xy = _sample_two_points(rng, 1.4, 2.5, 2.2)
        scene.add_free_point(*a_xy, owner="system", deletable=False, label=labels["A"], node_id="A", record_history=False)
        scene.add_free_point(*b_xy, owner="system", deletable=False, label=labels["B"], node_id="B", record_history=False)

    elif setup == "ray_ab":
        a_xy, b_xy = _sample_two_points(rng, 1.8, 3.5, 2.8)
        pa = scene.add_free_point(*a_xy, owner="system", deletable=False, label=labels["A"], node_id="A", record_history=False)
        pb = scene.add_free_point(*b_xy, owner="system", deletable=False, label=labels["B"], node_id="B", record_history=False)
        scene.add_ray(pa, pb, owner="system", deletable=False, color=edge, node_id="R_AB", record_history=False)

    elif setup == "line_ab":
        a_xy, b_xy = _sample_two_points(rng, 1.8, 3.6, 3.0)
        pa = scene.add_free_point(*a_xy, owner="system", deletable=False, label=labels["A"], node_id="A", record_history=False)
        pb = scene.add_free_point(*b_xy, owner="system", deletable=False, label=labels["B"], node_id="B", record_history=False)
        scene.add_line(pa, pb, owner="system", deletable=False, color=edge, node_id="L_AB", record_history=False)

    elif setup == "line_ab_pt_c":
        a_xy, b_xy, c_xy = _sample_three_points(rng)
        pa = scene.add_free_point(*a_xy, owner="system", deletable=False, label=labels["A"], node_id="A", record_history=False)
        pb = scene.add_free_point(*b_xy, owner="system", deletable=False, label=labels["B"], node_id="B", record_history=False)
        scene.add_free_point(*c_xy, owner="system", deletable=False, label=labels["C"], node_id="C", record_history=False)
        scene.add_line(pa, pb, owner="system", deletable=False, color=edge, node_id="L_AB", record_history=False)

    elif setup == "angle_bac":
        a_xy, b_xy, c_xy = _sample_three_points(rng)
        pa = scene.add_free_point(*a_xy, owner="system", deletable=False, label=labels["A"], node_id="A", record_history=False)
        pb = scene.add_free_point(*b_xy, owner="system", deletable=False, label=labels["B"], node_id="B", record_history=False)
        pc = scene.add_free_point(*c_xy, owner="system", deletable=False, label=labels["C"], node_id="C", record_history=False)
        scene.add_ray(pa, pb, owner="system", deletable=False, color=edge, node_id="R_AB", record_history=False)
        scene.add_ray(pa, pc, owner="system", deletable=False, color=edge, node_id="R_AC", record_history=False)
        scene.add_angle(pb, pa, pc, owner="system", deletable=False, node_id="ANG_BAC", record_history=False)

    elif setup in ("triangle_abc", "scalene_triangle"):
        a_xy, b_xy, c_xy = _sample_three_points(rng, scalene=(setup == "scalene_triangle"))
        pa = scene.add_free_point(*a_xy, owner="system", deletable=False, label=labels["A"], node_id="A", record_history=False)
        pb = scene.add_free_point(*b_xy, owner="system", deletable=False, label=labels["B"], node_id="B", record_history=False)
        pc = scene.add_free_point(*c_xy, owner="system", deletable=False, label=labels["C"], node_id="C", record_history=False)
        scene.add_segment(pa, pb, owner="system", deletable=False, color=edge, node_id="S_AB", record_history=False)
        scene.add_segment(pb, pc, owner="system", deletable=False, color=edge, node_id="S_BC", record_history=False)
        scene.add_segment(pc, pa, owner="system", deletable=False, color=edge, node_id="S_CA", record_history=False)

    elif setup == "two_sides_ab_ac":
        a_xy, b_xy, c_xy = _sample_three_points(rng)
        pa = scene.add_free_point(*a_xy, owner="system", deletable=False, label=labels["A"], node_id="A", record_history=False)
        pb = scene.add_free_point(*b_xy, owner="system", deletable=False, label=labels["B"], node_id="B", record_history=False)
        pc = scene.add_free_point(*c_xy, owner="system", deletable=False, label=labels["C"], node_id="C", record_history=False)
        scene.add_segment(pa, pb, owner="system", deletable=False, color=edge, node_id="S_AB", record_history=False)
        scene.add_segment(pa, pc, owner="system", deletable=False, color=edge, node_id="S_AC", record_history=False)

    elif setup == "circle_3pts_hidden_center":
        a_xy, b_xy, c_xy = _sample_three_points(rng)
        pa = scene.add_free_point(*a_xy, owner="system", deletable=False, label=labels["A"], node_id="A", record_history=False)
        pb = scene.add_free_point(*b_xy, owner="system", deletable=False, label=labels["B"], node_id="B", record_history=False)
        pc = scene.add_free_point(*c_xy, owner="system", deletable=False, label=labels["C"], node_id="C", record_history=False)
        circ = scene.add_circumcircle(pa, pb, pc, owner="system", deletable=False, visible=True, node_id="C_MAIN", record_history=False)
        scene.nodes[circ].style.color = edge

    elif setup == "circle_2pts_hidden_center":
        o_xy = (round(rng.uniform(-1.5, 1.5), 2), round(rng.uniform(-1.0, 1.0), 2))
        r = round(rng.uniform(1.5, 2.3), 2)
        ang1 = rng.uniform(0, TAU)
        ang2 = ang1 + rng.uniform(math.radians(55), math.radians(130))
        p_o = scene.add_free_point(*o_xy, owner="system", deletable=False, always_hidden=True, label="", node_id="H_O", record_history=False)
        p_a = scene.add_free_point(o_xy[0] + r * math.cos(ang1), o_xy[1] + r * math.sin(ang1), owner="system", deletable=False, label=labels["A"], node_id="A", record_history=False)
        c_main = scene.add_circle_cp(p_o, p_a, owner="system", deletable=False, color=edge, node_id="C_MAIN", record_history=False)
        scene.add_point_on_object(c_main, o_xy[0] + r * math.cos(ang2), o_xy[1] + r * math.sin(ang2), owner="system", deletable=False, label=labels["B"], node_id="B", record_history=False)

    elif setup == "circle_center_pt":
        a_xy, b_xy = _sample_two_points(rng, 1.5, 2.6, 2.2)
        pa = scene.add_free_point(*a_xy, owner="system", deletable=False, label=labels["A"], node_id="A", record_history=False)
        pb = scene.add_free_point(*b_xy, owner="system", deletable=False, label=labels["B"], node_id="B", record_history=False)
        scene.add_circle_cp(pa, pb, owner="system", deletable=False, color=edge, node_id="C_MAIN", record_history=False)

    elif setup == "circle_and_outside_pt":
        a_xy, b_xy, c_xy = _sample_circle_and_outside(rng)
        pa = scene.add_free_point(*a_xy, owner="system", deletable=False, label=labels["A"], node_id="A", record_history=False)
        pb = scene.add_free_point(*b_xy, owner="system", deletable=False, label=labels["B"], node_id="B", record_history=False)
        scene.add_free_point(*c_xy, owner="system", deletable=False, label=labels["C"], node_id="C", record_history=False)
        scene.add_circle_cp(pa, pb, owner="system", deletable=False, color=edge, node_id="C_MAIN", record_history=False)

    elif setup == "seg_ab_ray_cd":
        a_xy, b_xy, c_xy, d_xy = _sample_seg_and_ray(rng)
        pa = scene.add_free_point(*a_xy, owner="system", deletable=False, label=labels["A"], node_id="A", record_history=False)
        pb = scene.add_free_point(*b_xy, owner="system", deletable=False, label=labels["B"], node_id="B", record_history=False)
        pc = scene.add_free_point(*c_xy, owner="system", deletable=False, label=labels["C"], node_id="C", record_history=False)
        pd = scene.add_free_point(*d_xy, owner="system", deletable=False, label=labels["D"], node_id="D", record_history=False)
        scene.add_segment(pa, pb, owner="system", deletable=False, color=edge, node_id="S_AB", record_history=False)
        scene.add_ray(pc, pd, owner="system", deletable=False, color=edge, node_id="R_CD", record_history=False)

    elif setup == "line_ab_pts_cd":
        a_xy, b_xy, c_xy, d_xy = _sample_line_and_two_same_side(rng)
        pa = scene.add_free_point(*a_xy, owner="system", deletable=False, label=labels["A"], node_id="A", record_history=False)
        pb = scene.add_free_point(*b_xy, owner="system", deletable=False, label=labels["B"], node_id="B", record_history=False)
        scene.add_free_point(*c_xy, owner="system", deletable=False, label=labels["C"], node_id="C", record_history=False)
        scene.add_free_point(*d_xy, owner="system", deletable=False, label=labels["D"], node_id="D", record_history=False)
        scene.add_line(pa, pb, owner="system", deletable=False, color=edge, node_id="L_AB", record_history=False)

    elif setup == "seg_ab_inner_c":
        a_xy, b_xy = _sample_two_points(rng, 2.8, 5.2, 3.5)
        pa = scene.add_free_point(*a_xy, owner="system", deletable=False, label=labels["A"], node_id="A", record_history=False)
        pb = scene.add_free_point(*b_xy, owner="system", deletable=False, label=labels["B"], node_id="B", record_history=False)
        s_ab = scene.add_segment(pa, pb, owner="system", deletable=False, color=edge, node_id="S_AB", record_history=False)
        u = rng.uniform(0.25, 0.75)
        cx = a_xy[0] + u * (b_xy[0] - a_xy[0])
        cy = a_xy[1] + u * (b_xy[1] - a_xy[1])
        scene.add_point_on_object(s_ab, cx, cy, owner="system", deletable=False, label=labels["C"], node_id="C", record_history=False)

    elif setup == "two_equal_circles":
        a_xy, b_xy, c_xy = _sample_two_equal_circles(rng)
        pa = scene.add_free_point(*a_xy, owner="system", deletable=False, label=labels["A"], node_id="A", record_history=False)
        pb = scene.add_free_point(*b_xy, owner="system", deletable=False, label=labels["B"], node_id="B", record_history=False)
        pc = scene.add_free_point(*c_xy, owner="system", deletable=False, label=labels["C"], node_id="C", record_history=False)
        scene.add_circle_cp(pa, pc, owner="system", deletable=False, color=edge, node_id="C_A", record_history=False)
        scene.add_circle_cr(pb, pa, pc, owner="system", deletable=False, color=edge, node_id="C_B", record_history=False)

    else:
        raise ValueError(f"Unknown setup: {setup}")

    scene.clear_history()
    return scene


def _generate_perturbations_for_setup(
    setup: str, rng: random.Random, count: int = 5
) -> list[dict[str, list[float]]]:
    configs: list[dict[str, list[float]]] = []
    for _ in range(count):
        if setup in ("square", "rhombus", "rectangle", "segment_ab", "two_points", "ray_ab", "line_ab", "circle_center_pt", "seg_ab_inner_c"):
            a_xy, b_xy = _sample_two_points(rng, 1.8, 3.6, 3.0)
            configs.append({"A": [a_xy[0], a_xy[1]], "B": [b_xy[0], b_xy[1]]})
        elif setup == "circle_2pts_hidden_center":
            o_xy = (round(rng.uniform(-1.5, 1.5), 2), round(rng.uniform(-1.0, 1.0), 2))
            r = round(rng.uniform(1.4, 2.2), 2)
            ang = rng.uniform(0, TAU)
            configs.append({
                "H_O": [o_xy[0], o_xy[1]],
                "A": [round(o_xy[0] + r * math.cos(ang), 2), round(o_xy[1] + r * math.sin(ang), 2)],
            })
        elif setup in ("line_ab_pt_c", "angle_bac", "triangle_abc", "scalene_triangle", "two_sides_ab_ac", "circle_3pts_hidden_center"):
            a_xy, b_xy, c_xy = _sample_three_points(rng, scalene=(setup == "scalene_triangle"))
            configs.append({"A": [a_xy[0], a_xy[1]], "B": [b_xy[0], b_xy[1]], "C": [c_xy[0], c_xy[1]]})
        elif setup == "circle_and_outside_pt":
            a_xy, b_xy, c_xy = _sample_circle_and_outside(rng)
            configs.append({"A": [a_xy[0], a_xy[1]], "B": [b_xy[0], b_xy[1]], "C": [c_xy[0], c_xy[1]]})
        elif setup == "two_equal_circles":
            a_xy, b_xy, c_xy = _sample_two_equal_circles(rng)
            configs.append({"A": [a_xy[0], a_xy[1]], "B": [b_xy[0], b_xy[1]], "C": [c_xy[0], c_xy[1]]})
        elif setup == "seg_ab_ray_cd":
            a_xy, b_xy, c_xy, d_xy = _sample_seg_and_ray(rng)
            configs.append({"A": [a_xy[0], a_xy[1]], "B": [b_xy[0], b_xy[1]], "C": [c_xy[0], c_xy[1]], "D": [d_xy[0], d_xy[1]]})
        elif setup == "line_ab_pts_cd":
            a_xy, b_xy, c_xy, d_xy = _sample_line_and_two_same_side(rng)
            configs.append({"A": [a_xy[0], a_xy[1]], "B": [b_xy[0], b_xy[1]], "C": [c_xy[0], c_xy[1]], "D": [d_xy[0], d_xy[1]]})
    return configs


def generate_variant(
    difficulty: int,
    rng: random.Random,
    max_attempts: int = 40,
    *,
    task_key: str | None = None,
) -> dict[str, Any]:
    if type(difficulty) is not int or difficulty not in TASKS_BY_LEVEL:
        raise ValueError("Уровень сложности должен быть целым числом от 1 до 5.")

    spec = TASKS_BY_KEY[task_key] if task_key else rng.choice(TASKS_BY_LEVEL[difficulty])
    if spec["difficulty"] != difficulty and task_key is None:
        raise ValueError("Несоответствие уровня сложности.")

    for attempt in range(1, max_attempts + 1):
        labels = _sample_letters(rng, spec["letters"])
        scene = _build_scene_for_task(spec, rng, labels)
        perturbations = _generate_perturbations_for_setup(spec["setup"], rng, count=5)
        variant = {
            "difficulty": spec["difficulty"],
            "task_id": spec["id"],
            "task_type": spec["key"],
            "title": spec["title"].format(**labels),
            "prompt": spec["prompt"].format(**labels),
            "labels": labels,
            "scene": scene,
            "perturbations": perturbations,
            "reference_commands": spec["ref"],
            "explanation": [step.format(**labels) for step in spec["expl"]],
            "attempts": attempt,
        }
        ok, _reason = validate_variant(variant)
        if ok:
            return variant

    raise RuntimeError(
        f"Не удалось сгенерировать корректный вариант '{spec['key']}' за {max_attempts} попыток."
    )


def validate_variant(variant: dict[str, Any]) -> tuple[bool, str]:
    scene = variant.get("scene")
    if not isinstance(scene, GeometryScene):
        return False, "Отсутствует объект сцены."
    task_type = str(variant.get("task_type", ""))
    if task_type not in TASKS_BY_KEY:
        return False, f"Неизвестная задача: {task_type}"

    vp = scene.viewport
    for oid in scene.order:
        val = scene.values.get(oid)
        if val is None:
            return False, f"Вырожденный узел в условии: {oid}"
        if isinstance(val, PointVal) and not scene.nodes[oid].style.always_hidden:
            if not (vp["xmin"] + 0.15 <= val.x <= vp["xmax"] - 0.15 and vp["ymin"] + 0.15 <= val.y <= vp["ymax"] - 0.15):
                return False, f"Точка {oid} вышла за пределы видимой области."

    perturbations = variant.get("perturbations", [])
    if len(perturbations) < 3:
        return False, "Недостаточно контрольных сдвигов."

    test_scene = scene.clone()
    try:
        execute_construction_script(test_scene, variant["reference_commands"])
    except GeometryEngineError as exc:
        return False, f"Эталонное построение не выполнилось: {exc}"

    passed, msg, _ = _verify_scene_invariant(test_scene, task_type, perturbations)
    if not passed:
        return False, f"Эталонное решение не прошло проверку: {msg}"
    return True, "ok"


# ==============================================================================
# 8. Текстовый DSL построений
# ==============================================================================
def execute_construction_script(scene: GeometryScene, script: str) -> list[ObjId]:
    aliases: dict[str, ObjId] = {}
    created_all: list[ObjId] = []

    def _ref(token: str) -> ObjId:
        if token in aliases:
            return aliases[token]
        return scene.resolve_ref(token)

    statements = [s.strip() for s in re.split(r"[;\n]+", script.strip()) if s.strip()]
    if not statements:
        raise InvalidConstructionError("Пустая последовательность команд.")

    for stmt in statements:
        lhs_names: list[str] = []
        rhs = stmt
        if "=" in stmt:
            lhs, rhs = stmt.split("=", 1)
            lhs_names = [x.strip() for x in lhs.split(",") if x.strip()]
            rhs = rhs.strip()

        tokens = rhs.split()
        if not tokens:
            raise InvalidConstructionError(f"Пустая команда: '{stmt}'")
        cmd = tokens[0].lower()
        args = tokens[1:]
        step_created: list[ObjId] = []

        if cmd in ("free_point", "point") and len(args) in (0, 1):
            if len(args) == 1:
                px, py = _decode_b26_point(args[0])
                step_created = [scene.add_free_point(px, py)]
            else:
                step_created = [scene.add_random_free_point()]
        elif cmd in ("line", "line_2p") and len(args) == 2:
            step_created = [scene.add_line(_ref(args[0]), _ref(args[1]))]
        elif cmd in ("segment", "segment_2p") and len(args) == 2:
            step_created = [scene.add_segment(_ref(args[0]), _ref(args[1]))]
        elif cmd in ("ray", "ray_2p") and len(args) == 2:
            step_created = [scene.add_ray(_ref(args[0]), _ref(args[1]))]
        elif cmd in ("circle", "circle_cp") and len(args) == 2:
            step_created = [scene.add_circle_cp(_ref(args[0]), _ref(args[1]))]
        elif cmd == "circle_cr" and len(args) == 3:
            step_created = [scene.add_circle_cr(_ref(args[0]), _ref(args[1]), _ref(args[2]))]
        elif cmd == "intersect" and len(args) in (2, 3):
            if len(args) == 3 and args[2] in ("0", "1"):
                step_created = [scene.add_intersection(_ref(args[0]), _ref(args[1]), branch=int(args[2]))]
            else:
                step_created = scene.add_intersections_auto(_ref(args[0]), _ref(args[1]))
        elif cmd in ("point_on_object", "point_on") and len(args) in (1, 2):
            if len(args) == 2:
                px, py = _decode_b26_point(args[1])
                step_created = [scene.add_point_on_object(_ref(args[0]), px, py)]
            else:
                step_created = [scene.add_point_on_object(_ref(args[0]))]
        elif cmd in ("angle", "angle_3p") and len(args) == 3:
            step_created = [scene.add_angle(_ref(args[0]), _ref(args[1]), _ref(args[2]))]
        elif cmd == "midpoint" and len(args) == 2:
            step_created = [scene.add_midpoint(_ref(args[0]), _ref(args[1]))]
        elif cmd == "perp_bisector" and len(args) == 2:
            step_created = [scene.add_perp_bisector(_ref(args[0]), _ref(args[1]))]
        elif cmd == "perp_line" and len(args) == 2:
            step_created = [scene.add_perp_line(_ref(args[0]), _ref(args[1]))]
        elif cmd == "parallel_line" and len(args) == 2:
            step_created = [scene.add_parallel_line(_ref(args[0]), _ref(args[1]))]
        elif cmd == "angle_bisector" and len(args) == 3:
            step_created = [scene.add_angle_bisector(_ref(args[0]), _ref(args[1]), _ref(args[2]))]
        elif cmd == "circumcircle" and len(args) == 3:
            step_created = [scene.add_circumcircle(_ref(args[0]), _ref(args[1]), _ref(args[2]))]
        elif cmd == "incircle" and len(args) == 3:
            step_created = [scene.add_incircle(_ref(args[0]), _ref(args[1]), _ref(args[2]))]
        elif cmd == "polygon" and len(args) >= 3:
            step_created = scene.add_polygon_edges([_ref(a) for a in args])
        elif cmd == "color" and len(args) == 2:
            scene.set_color(_ref(args[0]), args[1])
        elif cmd == "hide" and len(args) in (1, 2):
            scene.hide_object_or_piece(_ref(args[0]), args[1] if len(args) == 2 else None)
        elif cmd == "show" and len(args) in (1, 2):
            scene.show_object_or_piece(_ref(args[0]), args[1] if len(args) == 2 else None)
        elif cmd == "delete" and len(args) == 1:
            scene.delete(_ref(args[0]))
        else:
            raise InvalidConstructionError(f"Нераспознанная команда или аргументы: '{stmt}'")

        if lhs_names:
            for idx, name in enumerate(lhs_names):
                if idx < len(step_created):
                    aliases[name] = step_created[idx]
        created_all.extend(step_created)

    return created_all


# ==============================================================================
# 9. Динамическая проверка инвариантов для всех 100 задач
# ==============================================================================
def _apply_perturbation(scene: GeometryScene, cfg: dict[str, list[float]]) -> None:
    keys = list(cfg.keys())
    for idx, k in enumerate(keys):
        node = scene.nodes[k]
        node.params["x"] = 100.0 + idx * 10.0
        node.params["y"] = 100.0
    for k, (x, y) in cfg.items():
        node = scene.nodes[k]
        node.params["x"] = float(x)
        node.params["y"] = float(y)
    scene.recompute()


def _line_val_tuple(val: GeomValue) -> tuple[PointVal, float, float] | None:
    if isinstance(val, LineVal):
        return val.p0, val.dx, val.dy
    if isinstance(val, RayVal):
        return val.origin, val.dx, val.dy
    if isinstance(val, SegmentVal):
        dx, dy = val.direction
        return val.a, dx, dy
    return None


def _line_passes_through(lt: tuple[PointVal, float, float], p: PointVal, tol: float = 1e-4) -> bool:
    p0, dx, dy = lt
    return abs((p.x - p0.x) * (-dy) + (p.y - p0.y) * dx) < tol


def _lines_same(lt: tuple[PointVal, float, float], target: LineVal, tol: float = 1e-4) -> bool:
    p0, dx, dy = lt
    cross = abs(dx * target.dy - dy * target.dx)
    return cross < tol and target.distance_to(p0) < tol


def _angle_between_dirs_deg(dx1: float, dy1: float, dx2: float, dy2: float) -> float:
    dot = min(1.0, max(-1.0, abs(dx1 * dx2 + dy1 * dy2)))
    return math.degrees(math.acos(dot))


def _orthocenter_of(a: PointVal, b: PointVal, c: PointVal) -> PointVal | None:
    lbc = make_line(b, c)
    lca = make_line(c, a)
    if lbc is None or lca is None:
        return None
    pt, _ = intersect_pair(make_perp_line(a, lbc), make_perp_line(b, lca))
    return pt


def _foot_of(p: PointVal, u: PointVal, v: PointVal) -> PointVal | None:
    luv = make_line(u, v)
    if luv is None:
        return None
    return luv.point_at(luv.project_t(p))


def _excircle_of(a: PointVal, b: PointVal, c: PointVal, opposite: str = "A") -> CircleVal | None:
    side_a = dist(b, c)
    side_b = dist(c, a)
    side_c = dist(a, b)
    area2 = abs((b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x))
    if opposite == "A":
        denom = side_b + side_c - side_a
        if denom < EPS: return None
        ix = (-side_a * a.x + side_b * b.x + side_c * c.x) / denom
        iy = (-side_a * a.y + side_b * b.y + side_c * c.y) / denom
    elif opposite == "B":
        denom = side_a + side_c - side_b
        if denom < EPS: return None
        ix = (side_a * a.x - side_b * b.x + side_c * c.x) / denom
        iy = (side_a * a.y - side_b * b.y + side_c * c.y) / denom
    else:
        denom = side_a + side_b - side_c
        if denom < EPS: return None
        ix = (side_a * a.x + side_b * b.x - side_c * c.x) / denom
        iy = (side_a * a.y + side_b * b.y - side_c * c.y) / denom
    return CircleVal(PointVal(ix, iy), area2 / denom)


def _inversion_of_pt(o: PointVal, r: float, p: PointVal) -> PointVal | None:
    d = dist(o, p)
    if d < EPS:
        return None
    scale = (r * r) / (d * d)
    return PointVal(o.x + scale * (p.x - o.x), o.y + scale * (p.y - o.y))


def _tangent_to_circumcircle(a: PointVal, b: PointVal, c: PointVal, at_pt: PointVal) -> LineVal | None:
    cc = make_circumcircle(a, b, c)
    if cc is None:
        return None
    rad = make_line(cc.center, at_pt)
    return make_perp_line(at_pt, rad) if rad is not None else None


def _check_candidate_on_config(clone: GeometryScene, task_type: str, cand_id: ObjId) -> bool:
    val = clone.values.get(cand_id)
    if val is None:
        return False
    tol = 1e-4

    pa = clone.values.get("A")
    pb = clone.values.get("B")
    pc = clone.values.get("C")
    pd = clone.values.get("D")

    # ---- УРОВЕНЬ 1 ----
    if task_type in ("l1_circumcenter", "l1_circle_center_3pts"):
        cc = make_circumcircle(pa, pb, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return isinstance(val, PointVal) and cc is not None and dist(val, cc.center) < tol
    if task_type == "l1_circumcircle":
        cc = make_circumcircle(pa, pb, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return isinstance(val, CircleVal) and cc is not None and dist(val.center, cc.center) < tol and abs(val.radius - cc.radius) < tol
    if task_type == "l1_centroid":
        if not (isinstance(val, PointVal) and all(isinstance(p, PointVal) for p in (pa, pb, pc))): return False
        return dist(val, PointVal((pa.x + pb.x + pc.x) / 3.0, (pa.y + pb.y + pc.y) / 3.0)) < tol
    if task_type == "l1_orthocenter":
        h = _orthocenter_of(pa, pb, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return isinstance(val, PointVal) and h is not None and dist(val, h) < tol
    if task_type == "l1_incenter":
        ic = make_incircle(pa, pb, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return isinstance(val, PointVal) and ic is not None and dist(val, ic.center) < tol
    if task_type == "l1_square_incircle":
        return isinstance(val, CircleVal) and isinstance(pa, PointVal) and isinstance(pb, PointVal) and isinstance(pc, PointVal) and dist(val.center, make_midpoint(pa, pc)) < tol and abs(val.radius - 0.5 * dist(pa, pb)) < tol
    if task_type == "l1_midline_triangle":
        lt = _line_val_tuple(val)
        tgt = make_line(make_midpoint(pa, pb), make_midpoint(pa, pc)) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return lt is not None and tgt is not None and _lines_same(lt, tgt, tol)
    if task_type == "l1_quarter_segment":
        return isinstance(val, PointVal) and isinstance(pa, PointVal) and isinstance(pb, PointVal) and dist(val, PointVal(pa.x + 0.25 * (pb.x - pa.x), pa.y + 0.25 * (pb.y - pa.y))) < tol
    if task_type == "l1_three_quarter_segment":
        return isinstance(val, PointVal) and isinstance(pa, PointVal) and isinstance(pb, PointVal) and dist(val, PointVal(pa.x + 0.75 * (pb.x - pa.x), pa.y + 0.75 * (pb.y - pa.y))) < tol
    if task_type == "l1_angle_45_ray":
        lt = _line_val_tuple(val)
        lab = make_line(pa, pb) if isinstance(pa, PointVal) and isinstance(pb, PointVal) else None
        return lt is not None and lab is not None and _line_passes_through(lt, pa, tol) and abs(_angle_between_dirs_deg(lt[1], lt[2], lab.dx, lab.dy) - 45.0) < 0.05
    if task_type == "l1_angle_30_ray":
        lt = _line_val_tuple(val)
        lab = make_line(pa, pb) if isinstance(pa, PointVal) and isinstance(pb, PointVal) else None
        return lt is not None and lab is not None and _line_passes_through(lt, pa, tol) and abs(_angle_between_dirs_deg(lt[1], lt[2], lab.dx, lab.dy) - 30.0) < 0.05
    if task_type == "l1_midline_parallel_ab":
        lt = _line_val_tuple(val)
        tgt = make_line(make_midpoint(pb, pc), make_midpoint(pa, pc)) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return lt is not None and tgt is not None and _lines_same(lt, tgt, tol)
    if task_type == "l1_median_from_b":
        lt = _line_val_tuple(val)
        tgt = make_line(pb, make_midpoint(pa, pc)) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return lt is not None and tgt is not None and _lines_same(lt, tgt, tol)
    if task_type == "l1_altitude_from_b":
        lt = _line_val_tuple(val)
        lac = make_line(pa, pc) if isinstance(pa, PointVal) and isinstance(pc, PointVal) else None
        return lt is not None and lac is not None and isinstance(pb, PointVal) and _lines_same(lt, make_perp_line(pb, lac), tol)
    if task_type == "l1_bisector_angle_b":
        lt = _line_val_tuple(val)
        tgt = make_angle_bisector(pa, pb, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return lt is not None and tgt is not None and _lines_same(lt, tgt, tol)
    if task_type in ("l1_square_circumcircle", "l1_rectangle_circumcircle"):
        return isinstance(val, CircleVal) and isinstance(pa, PointVal) and isinstance(pc, PointVal) and dist(val.center, make_midpoint(pa, pc)) < tol and abs(val.radius - 0.5 * dist(pa, pc)) < tol
    if task_type == "l1_parallel_through_c":
        lt = _line_val_tuple(val)
        lab = make_line(pa, pb) if isinstance(pa, PointVal) and isinstance(pb, PointVal) else None
        return lt is not None and lab is not None and isinstance(pc, PointVal) and _lines_same(lt, make_parallel_line(pc, lab), tol)
    if task_type == "l1_foot_perp_on_bc":
        f = _foot_of(pa, pb, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return isinstance(val, PointVal) and f is not None and dist(val, f) < tol

    # ---- УРОВЕНЬ 2 ----
    if task_type == "l2_incircle":
        ic = make_incircle(pa, pb, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return isinstance(val, CircleVal) and ic is not None and dist(val.center, ic.center) < tol and abs(val.radius - ic.radius) < tol
    if task_type == "l2_tangent_at_point":
        lt = _line_val_tuple(val)
        lab = make_line(pa, pb) if isinstance(pa, PointVal) and isinstance(pb, PointVal) else None
        return lt is not None and lab is not None and _lines_same(lt, make_perp_line(pb, lab), tol)
    if task_type == "l2_tangent_from_outside":
        lt = _line_val_tuple(val)
        if lt is None or not all(isinstance(p, PointVal) for p in (pa, pb, pc)): return False
        r = dist(pa, pb)
        da = abs((pa.x - lt[0].x) * (-lt[2]) + (pa.y - lt[0].y) * lt[1])
        return _line_passes_through(lt, pc, tol) and abs(da - r) < tol
    if task_type == "l2_trisect_segment":
        return isinstance(val, PointVal) and isinstance(pa, PointVal) and isinstance(pb, PointVal) and dist(val, PointVal(pa.x + (pb.x - pa.x) / 3.0, pa.y + (pb.y - pa.y) / 3.0)) < tol
    if task_type == "l2_two_thirds_segment":
        return isinstance(val, PointVal) and isinstance(pa, PointVal) and isinstance(pb, PointVal) and dist(val, PointVal(pa.x + 2.0 * (pb.x - pa.x) / 3.0, pa.y + 2.0 * (pb.y - pa.y) / 3.0)) < tol
    if task_type == "l2_copy_segment_on_ray":
        rcd = make_ray(pc, pd) if isinstance(pc, PointVal) and isinstance(pd, PointVal) else None
        return isinstance(val, PointVal) and rcd is not None and isinstance(pa, PointVal) and isinstance(pb, PointVal) and dist(val, rcd.point_at(dist(pa, pb))) < tol
    if task_type == "l2_circle_tangent_line_pt":
        lab = make_line(pa, pb) if isinstance(pa, PointVal) and isinstance(pb, PointVal) else None
        pbc = make_perp_bisector(pa, pc) if isinstance(pa, PointVal) and isinstance(pc, PointVal) else None
        if not (isinstance(val, CircleVal) and lab is not None and pbc is not None): return False
        ctr, _ = intersect_pair(make_perp_line(pa, lab), pbc)
        return ctr is not None and dist(val.center, ctr) < tol and abs(val.radius - dist(ctr, pa)) < tol
    if task_type == "l2_square_from_diagonal":
        if not (isinstance(val, PointVal) and isinstance(pa, PointVal) and isinstance(pb, PointVal)): return False
        mid = make_midpoint(pa, pb)
        hx, hy = 0.5 * (pb.x - pa.x), 0.5 * (pb.y - pa.y)
        return dist(val, PointVal(mid.x - hy, mid.y + hx)) < tol or dist(val, PointVal(mid.x + hy, mid.y - hx)) < tol
    if task_type == "l2_hexagon_next_vertex":
        if not (isinstance(val, PointVal) and isinstance(pa, PointVal) and isinstance(pb, PointVal)): return False
        r = dist(pa, pb)
        return abs(dist(val, pa) - r) < tol and abs(dist(val, pb) - r) < tol
    if task_type == "l2_rhombus_incircle":
        lab = make_line(pa, pb) if isinstance(pa, PointVal) and isinstance(pb, PointVal) else None
        if not (isinstance(val, CircleVal) and lab is not None and isinstance(pc, PointVal)): return False
        ctr = make_midpoint(pa, pc)
        return dist(val.center, ctr) < tol and abs(val.radius - lab.distance_to(ctr)) < tol
    if task_type == "l2_circle_center_on_line_2pts":
        lab = make_line(pa, pb) if isinstance(pa, PointVal) and isinstance(pb, PointVal) else None
        pb_cd = make_perp_bisector(pc, pd) if isinstance(pc, PointVal) and isinstance(pd, PointVal) else None
        if not (isinstance(val, CircleVal) and lab is not None and pb_cd is not None): return False
        ctr, _ = intersect_pair(lab, pb_cd)
        return ctr is not None and dist(val.center, ctr) < tol and abs(val.radius - dist(ctr, pc)) < tol
    if task_type == "l2_reflect_pt_across_bc":
        f = _foot_of(pa, pb, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return isinstance(val, PointVal) and f is not None and dist(val, PointVal(2 * f.x - pa.x, 2 * f.y - pa.y)) < tol
    if task_type == "l2_angle_15_ray":
        lt = _line_val_tuple(val)
        lab = make_line(pa, pb) if isinstance(pa, PointVal) and isinstance(pb, PointVal) else None
        return lt is not None and lab is not None and _line_passes_through(lt, pa, tol) and abs(_angle_between_dirs_deg(lt[1], lt[2], lab.dx, lab.dy) - 15.0) < 0.05
    if task_type == "l2_double_segment_point":
        return isinstance(val, PointVal) and isinstance(pa, PointVal) and isinstance(pb, PointVal) and dist(val, PointVal(2 * pb.x - pa.x, 2 * pb.y - pa.y)) < tol
    if task_type == "l2_angle_120_ray":
        lt = _line_val_tuple(val)
        lab = make_line(pa, pb) if isinstance(pa, PointVal) and isinstance(pb, PointVal) else None
        return lt is not None and lab is not None and _line_passes_through(lt, pa, tol) and abs(_angle_between_dirs_deg(lt[1], lt[2], lab.dx, lab.dy) - 60.0) < 0.05
    if task_type == "l2_rhombus_diagonal_line":
        lt = _line_val_tuple(val)
        tgt = make_line(pa, pc) if isinstance(pa, PointVal) and isinstance(pc, PointVal) else None
        return lt is not None and tgt is not None and _lines_same(lt, tgt, tol)
    if task_type == "l2_ext_bisector_a":
        lt = _line_val_tuple(val)
        bis = make_angle_bisector(pb, pa, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return lt is not None and bis is not None and _lines_same(lt, make_perp_line(pa, bis), tol)
    if task_type == "l2_chord_bisector":
        lt = _line_val_tuple(val)
        tgt = make_perp_bisector(pa, pb) if isinstance(pa, PointVal) and isinstance(pb, PointVal) else None
        return lt is not None and tgt is not None and _lines_same(lt, tgt, tol)
    if task_type == "l2_midpoint_parallel_circle":
        return isinstance(val, CircleVal) and isinstance(pa, PointVal) and isinstance(pb, PointVal) and dist(val.center, make_midpoint(pa, pb)) < tol and abs(val.radius - 0.5 * dist(pa, pb)) < tol
    if task_type == "l2_perp_bisector_triangle_ac":
        lt = _line_val_tuple(val)
        tgt = make_perp_bisector(pa, pc) if isinstance(pa, PointVal) and isinstance(pc, PointVal) else None
        return lt is not None and tgt is not None and _lines_same(lt, tgt, tol)

    # ---- УРОВЕНЬ 3 ----
    if task_type == "l3_circumcircle_medial_tri":
        if not (isinstance(val, PointVal) and all(isinstance(p, PointVal) for p in (pa, pb, pc))): return False
        return dist(val, make_midpoint(make_midpoint(pa, pb), make_midpoint(pa, pc))) < tol
    if task_type == "l3_reflection_of_orthocenter":
        h = _orthocenter_of(pa, pb, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        f = _foot_of(h, pb, pc) if h is not None else None
        return isinstance(val, PointVal) and f is not None and dist(val, PointVal(2 * f.x - h.x, 2 * f.y - h.y)) < tol
    if task_type == "l3_antipode_on_circumcircle":
        cc = make_circumcircle(pa, pb, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return isinstance(val, PointVal) and cc is not None and dist(val, PointVal(2 * cc.center.x - pa.x, 2 * cc.center.y - pa.y)) < tol
    if task_type == "l3_tangent_length_circle":
        if not (isinstance(val, CircleVal) and all(isinstance(p, PointVal) for p in (pa, pb, pc))): return False
        r = dist(pa, pb); ac = dist(pa, pc)
        return ac > r and dist(val.center, pc) < tol and abs(val.radius - math.sqrt(ac * ac - r * r)) < tol
    if task_type == "l3_chord_of_contact":
        lt = _line_val_tuple(val)
        if lt is None or not all(isinstance(p, PointVal) for p in (pa, pb, pc)): return False
        inv = _inversion_of_pt(pa, dist(pa, pb), pc)
        lac = make_line(pa, pc)
        return inv is not None and lac is not None and _lines_same(lt, make_perp_line(inv, lac), tol)
    if task_type == "l3_circle_radius_half_ab":
        return isinstance(val, CircleVal) and isinstance(pa, PointVal) and isinstance(pb, PointVal) and dist(val.center, pa) < tol and abs(val.radius - 0.5 * dist(pa, pb)) < tol
    if task_type == "l3_perp_from_midpoint_bc":
        lt = _line_val_tuple(val)
        tgt = make_perp_bisector(pb, pc) if isinstance(pb, PointVal) and isinstance(pc, PointVal) else None
        return lt is not None and tgt is not None and _lines_same(lt, tgt, tol)
    if task_type == "l3_angle_75_ray":
        lt = _line_val_tuple(val)
        lab = make_line(pa, pb) if isinstance(pa, PointVal) and isinstance(pb, PointVal) else None
        return lt is not None and lab is not None and _line_passes_through(lt, pa, tol) and abs(_angle_between_dirs_deg(lt[1], lt[2], lab.dx, lab.dy) - 75.0) < 0.05
    if task_type == "l3_centroid_via_one_median":
        return isinstance(val, PointVal) and all(isinstance(p, PointVal) for p in (pa, pb, pc)) and dist(val, PointVal((pa.x + pb.x + pc.x) / 3.0, (pa.y + pb.y + pc.y) / 3.0)) < tol
    if task_type == "l3_circle_on_side_ab_diameter":
        return isinstance(val, CircleVal) and isinstance(pa, PointVal) and isinstance(pb, PointVal) and dist(val.center, make_midpoint(pa, pb)) < tol and abs(val.radius - 0.5 * dist(pa, pb)) < tol
    if task_type == "l3_circle_on_side_bc_diameter":
        return isinstance(val, CircleVal) and isinstance(pb, PointVal) and isinstance(pc, PointVal) and dist(val.center, make_midpoint(pb, pc)) < tol and abs(val.radius - 0.5 * dist(pb, pc)) < tol
    if task_type == "l3_second_altitude_foot_b":
        f = _foot_of(pb, pa, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return isinstance(val, PointVal) and f is not None and dist(val, f) < tol
    if task_type == "l3_second_altitude_foot_c":
        f = _foot_of(pc, pa, pb) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return isinstance(val, PointVal) and f is not None and dist(val, f) < tol
    if task_type == "l3_rhombus_side_midpoint_circle":
        if not (isinstance(val, CircleVal) and all(isinstance(p, PointVal) for p in (pa, pb, pc))): return False
        ctr = make_midpoint(pa, pc)
        return dist(val.center, ctr) < tol and abs(val.radius - dist(ctr, make_midpoint(pa, pb))) < tol
    if task_type == "l3_square_half_circle":
        return isinstance(val, CircleVal) and all(isinstance(p, PointVal) for p in (pa, pb, pc)) and dist(val.center, make_midpoint(pa, pc)) < tol and abs(val.radius - 0.5 * dist(pa, pb)) < tol
    if task_type == "l3_orthocenter_mid_to_a":
        h = _orthocenter_of(pa, pb, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return isinstance(val, PointVal) and h is not None and dist(val, make_midpoint(pa, h)) < tol
    if task_type == "l3_circle_center_on_ab_through_bc":
        lab = make_line(pa, pb) if isinstance(pa, PointVal) and isinstance(pb, PointVal) else None
        pb_cd = make_perp_bisector(pc, pd) if isinstance(pc, PointVal) and isinstance(pd, PointVal) else None
        if not (isinstance(val, PointVal) and lab is not None and pb_cd is not None): return False
        ctr, _ = intersect_pair(lab, pb_cd)
        return ctr is not None and dist(val, ctr) < tol
    if task_type == "l3_eighth_segment":
        return isinstance(val, PointVal) and isinstance(pa, PointVal) and isinstance(pb, PointVal) and dist(val, PointVal(pa.x + 0.125 * (pb.x - pa.x), pa.y + 0.125 * (pb.y - pa.y))) < tol
    if task_type == "l3_perp_at_midpoint":
        lt = _line_val_tuple(val)
        tgt = make_perp_bisector(pa, pb) if isinstance(pa, PointVal) and isinstance(pb, PointVal) else None
        return lt is not None and tgt is not None and _lines_same(lt, tgt, tol)
    if task_type == "l3_parallel_to_bc_through_a":
        lt = _line_val_tuple(val)
        lbc = make_line(pb, pc) if isinstance(pb, PointVal) and isinstance(pc, PointVal) else None
        return lt is not None and lbc is not None and isinstance(pa, PointVal) and _lines_same(lt, make_parallel_line(pa, lbc), tol)

    # ---- УРОВЕНЬ 4 ----
    if task_type == "l4_euler_line":
        lt = _line_val_tuple(val)
        cc = make_circumcircle(pa, pb, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        h = _orthocenter_of(pa, pb, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        tgt = make_line(cc.center, h) if (cc is not None and h is not None) else None
        return lt is not None and tgt is not None and _lines_same(lt, tgt, tol)
    if task_type == "l4_nine_point_center":
        cc = make_circumcircle(make_midpoint(pa, pb), make_midpoint(pb, pc), make_midpoint(pc, pa)) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return isinstance(val, PointVal) and cc is not None and dist(val, cc.center) < tol
    if task_type == "l4_nine_point_circle":
        cc = make_circumcircle(make_midpoint(pa, pb), make_midpoint(pb, pc), make_midpoint(pc, pa)) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return isinstance(val, CircleVal) and cc is not None and dist(val.center, cc.center) < tol and abs(val.radius - cc.radius) < tol
    if task_type == "l4_excenter_bc":
        ec = _excircle_of(pa, pb, pc, "A") if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return isinstance(val, PointVal) and ec is not None and dist(val, ec.center) < tol
    if task_type == "l4_excircle_bc":
        ec = _excircle_of(pa, pb, pc, "A") if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return isinstance(val, CircleVal) and ec is not None and dist(val.center, ec.center) < tol and abs(val.radius - ec.radius) < tol
    if task_type == "l4_circle_center_2pts":
        ho = clone.values.get("H_O")
        return isinstance(val, PointVal) and isinstance(ho, PointVal) and dist(val, ho) < tol
    if task_type == "l4_geometric_mean":
        lab = make_line(pa, pb) if isinstance(pa, PointVal) and isinstance(pb, PointVal) else None
        if not (isinstance(val, PointVal) and lab is not None and isinstance(pc, PointVal)): return False
        g = math.sqrt(dist(pa, pc) * dist(pc, pb))
        return dist(val, PointVal(pc.x - lab.dy * g, pc.y + lab.dx * g)) < tol or dist(val, PointVal(pc.x + lab.dy * g, pc.y - lab.dx * g)) < tol
    if task_type == "l4_sqrt2_circle":
        return isinstance(val, CircleVal) and isinstance(pa, PointVal) and isinstance(pb, PointVal) and dist(val.center, pa) < tol and abs(val.radius - dist(pa, pb) * math.sqrt(2.0)) < tol
    if task_type == "l4_external_common_tangent":
        lt = _line_val_tuple(val)
        lab = make_line(pa, pb) if isinstance(pa, PointVal) and isinstance(pb, PointVal) else None
        if lt is None or lab is None or not isinstance(pc, PointVal): return False
        r = dist(pa, pc)
        return abs(lt[1] * lab.dy - lt[2] * lab.dx) < tol and abs(abs((pa.x - lt[0].x) * (-lt[2]) + (pa.y - lt[0].y) * lt[1]) - r) < tol and abs(abs((pb.x - lt[0].x) * (-lt[2]) + (pb.y - lt[0].y) * lt[1]) - r) < tol
    if task_type == "l4_incircle_touch_bc":
        ic = make_incircle(pa, pb, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        t = _foot_of(ic.center, pb, pc) if ic is not None else None
        return isinstance(val, PointVal) and t is not None and dist(val, t) < tol
    if task_type == "l4_incircle_touch_ab":
        ic = make_incircle(pa, pb, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        t = _foot_of(ic.center, pa, pb) if ic is not None else None
        return isinstance(val, PointVal) and t is not None and dist(val, t) < tol
    if task_type == "l4_incircle_touch_ca":
        ic = make_incircle(pa, pb, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        t = _foot_of(ic.center, pc, pa) if ic is not None else None
        return isinstance(val, PointVal) and t is not None and dist(val, t) < tol
    if task_type == "l4_sqrt3_circle":
        return isinstance(val, CircleVal) and isinstance(pa, PointVal) and isinstance(pb, PointVal) and abs(val.radius - dist(pa, pb) * math.sqrt(3.0)) < tol
    if task_type == "l4_sqrt5_circle":
        return isinstance(val, CircleVal) and isinstance(pa, PointVal) and isinstance(pb, PointVal) and dist(val.center, pa) < tol and abs(val.radius - dist(pa, pb) * math.sqrt(5.0)) < tol
    if task_type == "l4_excenter_ca":
        ec = _excircle_of(pa, pb, pc, "B") if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return isinstance(val, PointVal) and ec is not None and dist(val, ec.center) < tol
    if task_type == "l4_excenter_ab":
        ec = _excircle_of(pa, pb, pc, "C") if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return isinstance(val, PointVal) and ec is not None and dist(val, ec.center) < tol
    if task_type == "l4_square_diagonal_circle":
        return isinstance(val, CircleVal) and isinstance(pa, PointVal) and isinstance(pb, PointVal) and dist(val.center, pa) < tol and abs(val.radius - dist(pa, pb) * math.sqrt(2.0)) < tol
    if task_type == "l4_medial_circumcenter_eq_9pt":
        cc = make_circumcircle(pa, pb, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        h = _orthocenter_of(pa, pb, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return isinstance(val, PointVal) and cc is not None and h is not None and dist(val, make_midpoint(cc.center, h)) < tol
    if task_type == "l4_equal_circles_radical_axis":
        lt = _line_val_tuple(val)
        tgt = make_perp_bisector(pa, pb) if isinstance(pa, PointVal) and isinstance(pb, PointVal) else None
        return lt is not None and tgt is not None and _lines_same(lt, tgt, tol)
    if task_type == "l4_nine_point_circle_alt":
        cc = make_circumcircle(make_midpoint(pa, pb), make_midpoint(pb, pc), make_midpoint(pc, pa)) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return isinstance(val, CircleVal) and cc is not None and dist(val.center, cc.center) < tol and abs(val.radius - cc.radius) < tol

    # ---- УРОВЕНЬ 5 ----
    if task_type == "l5_spieker_center":
        ic = make_incircle(make_midpoint(pa, pb), make_midpoint(pb, pc), make_midpoint(pc, pa)) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return isinstance(val, PointVal) and ic is not None and dist(val, ic.center) < tol
    if task_type == "l5_spieker_circle":
        ic = make_incircle(make_midpoint(pa, pb), make_midpoint(pb, pc), make_midpoint(pc, pa)) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return isinstance(val, CircleVal) and ic is not None and dist(val.center, ic.center) < tol and abs(val.radius - ic.radius) < tol
    if task_type == "l5_nagel_point":
        if not (isinstance(val, PointVal) and all(isinstance(p, PointVal) for p in (pa, pb, pc))): return False
        ea = _excircle_of(pa, pb, pc, "A"); eb = _excircle_of(pa, pb, pc, "B")
        if ea is None or eb is None: return False
        ta = _foot_of(ea.center, pb, pc); tb = _foot_of(eb.center, pc, pa)
        l1 = make_line(pa, ta) if ta else None; l2 = make_line(pb, tb) if tb else None
        pt, _ = intersect_pair(l1, l2) if (l1 and l2) else (None, None)
        return pt is not None and dist(val, pt) < tol
    if task_type == "l5_gergonne_point":
        if not (isinstance(val, PointVal) and all(isinstance(p, PointVal) for p in (pa, pb, pc))): return False
        ic = make_incircle(pa, pb, pc)
        if ic is None: return False
        ta = _foot_of(ic.center, pb, pc); tb = _foot_of(ic.center, pc, pa)
        l1 = make_line(pa, ta) if ta else None; l2 = make_line(pb, tb) if tb else None
        pt, _ = intersect_pair(l1, l2) if (l1 and l2) else (None, None)
        return pt is not None and dist(val, pt) < tol
    if task_type == "l5_midarc_bc":
        if not (isinstance(val, PointVal) and all(isinstance(p, PointVal) for p in (pa, pb, pc))): return False
        cc = make_circumcircle(pa, pb, pc); bis = make_angle_bisector(pb, pa, pc)
        if cc is None or bis is None: return False
        p0, p1 = intersect_pair(bis, cc)
        t = p0 if (p0 is not None and dist(p0, pa) > 0.2) else p1
        return t is not None and dist(val, t) < tol
    if task_type == "l5_excircle_ca":
        ec = _excircle_of(pa, pb, pc, "B") if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return isinstance(val, CircleVal) and ec is not None and dist(val.center, ec.center) < tol and abs(val.radius - ec.radius) < tol
    if task_type == "l5_excircle_ab":
        ec = _excircle_of(pa, pb, pc, "C") if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return isinstance(val, CircleVal) and ec is not None and dist(val.center, ec.center) < tol and abs(val.radius - ec.radius) < tol
    if task_type == "l5_de_longchamps_point":
        cc = make_circumcircle(pa, pb, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        h = _orthocenter_of(pa, pb, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return isinstance(val, PointVal) and cc is not None and h is not None and dist(val, PointVal(2 * cc.center.x - h.x, 2 * cc.center.y - h.y)) < tol
    if task_type == "l5_internal_common_tangent_eq":
        lt = _line_val_tuple(val)
        if lt is None or not all(isinstance(p, PointVal) for p in (pa, pb, pc)): return False
        m = make_midpoint(pa, pb); r = dist(pa, pc)
        da = abs((pa.x - lt[0].x) * (-lt[2]) + (pa.y - lt[0].y) * lt[1])
        return _line_passes_through(lt, m, tol) and abs(da - r) < tol
    if task_type == "l5_orthic_circumcircle_radius_pt":
        if not (isinstance(val, PointVal) and all(isinstance(p, PointVal) for p in (pa, pb, pc))): return False
        ha = _foot_of(pa, pb, pc); hb = _foot_of(pb, pc, pa)
        return ha is not None and hb is not None and dist(val, make_midpoint(ha, hb)) < tol
    if task_type == "l5_orthic_side_ab":
        lt = _line_val_tuple(val)
        ha = _foot_of(pa, pb, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        hb = _foot_of(pb, pc, pa) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        tgt = make_line(ha, hb) if (ha and hb) else None
        return lt is not None and tgt is not None and _lines_same(lt, tgt, tol)
    if task_type in ("l5_polar_tangent_perp_check", "l5_inversion_of_c"):
        inv = _inversion_of_pt(pa, dist(pa, pb), pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return isinstance(val, PointVal) and inv is not None and dist(val, inv) < tol
    if task_type == "l5_tangent_at_a_to_circumcircle":
        lt = _line_val_tuple(val); tgt = _tangent_to_circumcircle(pa, pb, pc, pa) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return lt is not None and tgt is not None and _lines_same(lt, tgt, tol)
    if task_type == "l5_tangent_at_b_to_circumcircle":
        lt = _line_val_tuple(val); tgt = _tangent_to_circumcircle(pa, pb, pc, pb) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return lt is not None and tgt is not None and _lines_same(lt, tgt, tol)
    if task_type == "l5_tangent_at_c_to_circumcircle":
        lt = _line_val_tuple(val); tgt = _tangent_to_circumcircle(pa, pb, pc, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return lt is not None and tgt is not None and _lines_same(lt, tgt, tol)
    if task_type == "l5_symmedian_intersection_bc":
        if not (isinstance(val, PointVal) and all(isinstance(p, PointVal) for p in (pa, pb, pc))): return False
        tb = _tangent_to_circumcircle(pa, pb, pc, pb); tc = _tangent_to_circumcircle(pa, pb, pc, pc)
        pt, _ = intersect_pair(tb, tc) if (tb and tc) else (None, None)
        return pt is not None and dist(val, pt) < tol
    if task_type == "l5_circumcircle_touch_incircle_midpoint":
        cc = make_circumcircle(pa, pb, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        ic = make_incircle(pa, pb, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        return isinstance(val, PointVal) and cc is not None and ic is not None and dist(val, make_midpoint(cc.center, ic.center)) < tol
    if task_type == "l5_reflection_of_h_across_midpoint_bc":
        h = _orthocenter_of(pa, pb, pc) if all(isinstance(p, PointVal) for p in (pa, pb, pc)) else None
        m = make_midpoint(pb, pc) if isinstance(pb, PointVal) and isinstance(pc, PointVal) else None
        return isinstance(val, PointVal) and h is not None and m is not None and dist(val, PointVal(2 * m.x - h.x, 2 * m.y - h.y)) < tol
    if task_type == "l5_symmedian_through_a":
        lt = _line_val_tuple(val)
        if lt is None or not all(isinstance(p, PointVal) for p in (pa, pb, pc)): return False
        tb = _tangent_to_circumcircle(pa, pb, pc, pb); tc = _tangent_to_circumcircle(pa, pb, pc, pc)
        k, _ = intersect_pair(tb, tc) if (tb and tc) else (None, None)
        tgt = make_line(pa, k) if k else None
        return tgt is not None and _lines_same(lt, tgt, tol)

    return False


def _perturbed_clone(scene: GeometryScene, cfg: dict[str, list[float]]) -> GeometryScene:
    cl = scene.clone()
    _apply_perturbation(cl, cfg)
    return cl


def _verify_scene_invariant(
    scene: GeometryScene,
    task_type: str,
    perturbations: list[dict[str, list[float]]],
    *,
    target_id: ObjId | None = None,
) -> tuple[bool, str, ObjId | None]:
    tainted = scene.compute_tainted_map()

    if target_id is not None:
        if target_id not in scene.nodes:
            return False, f"Указанный объект '{target_id}' не найден на сцене.", None
        if tainted.get(target_id, False):
            return (
                False,
                "Построения, использующие вспомогательные (красные) инструменты, не засчитываются в качестве решения.",
                None,
            )
        candidates = [target_id]
    else:
        candidates = [
            oid
            for oid in reversed(scene.order)
            if scene.nodes[oid].owner == "player"
            and not scene.nodes[oid].is_movable
            and not scene.nodes[oid].style.always_hidden
        ]

    if not candidates:
        return False, "На сцене нет зависимых построений участника.", None

    found_tainted_solution = False
    for cand_id in candidates:
        node = scene.nodes[cand_id]
        if node.is_movable:
            continue
        if all(
            _check_candidate_on_config(
                _perturbed_clone(scene, cfg), task_type, cand_id
            )
            for cfg in perturbations
        ):
            if tainted.get(cand_id, False):
                found_tainted_solution = True
                continue
            lbl = node.label or cand_id
            return True, f"Верно! Построение '{lbl}' прошло все {len(perturbations)} динамических проверок.", cand_id

    if found_tainted_solution:
        return (
            False,
            "Геометрически фигура верна, но она построена с помощью вспомогательных (красных) инструментов и не засчитывается.",
            None,
        )
    return False, "Построение не удовлетворяет условию задачи или нарушается при перетаскивании исходных точек.", None


# ==============================================================================
# 10. Контракт SiriusGate Toolkit (TaskFamily)
# ==============================================================================
def public_state(variant: dict[str, Any], *, show_hidden: bool = False) -> State:
    scene: GeometryScene = variant["scene"]
    hint = "Выполните построение на полотне базовыми инструментами слева и нажмите «Проверить построение»."
    return {
        "kind": FAMILY_KEY,
        "family": FAMILY_KEY,
        "plugin_meta": PLUGIN_META,
        "difficulty": variant["difficulty"],
        "task_id": variant["task_id"],
        "task_type": variant["task_type"],
        "title": variant["title"],
        "prompt": variant["prompt"],
        "problem": variant["prompt"],
        "show_hidden": show_hidden,
        "view": get_display_descriptor(scene, show_hidden=show_hidden),
        "response_hint": hint,
        "response_example": "/answer check",
    }


def generate_states(seed: int, difficulty: int, _context: State) -> tuple[State, State]:
    rng = random.Random(seed)
    variant = generate_variant(difficulty, rng)
    public = public_state(variant, show_hidden=False)
    scene_dict = variant["scene"].to_dict()
    private: State = {
        "generator_version": TASK_VERSION,
        "difficulty": difficulty,
        "task_id": variant["task_id"],
        "task_type": variant["task_type"],
        "title": variant["title"],
        "labels": variant["labels"],
        "scene": scene_dict,
        "initial_scene": copy.deepcopy(scene_dict),
        "show_hidden": False,
        "perturbations": variant["perturbations"],
        "reference_commands": variant["reference_commands"],
        "explanation": variant["explanation"],
    }
    return public, private


def ai_context(public: State) -> State:
    objects_no_coords = [
        {
            "id": o["id"],
            "label": o["label"],
            "kind": o["kind"],
            "parents": o["parents"],
            "movable": o["is_movable"],
        }
        for o in public["view"]["objects"]
        if o.get("visible", True)
    ]
    return {
        "family": public["family"],
        "difficulty": public["difficulty"],
        "title": public["title"],
        "prompt": public["prompt"],
        "visible_objects": objects_no_coords,
        "ai_policy": (
            "Запрещено начинать ответ с полного готового решения или сразу сообщать ответ. "
            "Не используй координаты — рассуждай исключительно чисто геометрически "
            "(циркуль, линейка, равенство отрезков, симметрия, пересечения)."
        ),
    }


def _eval_result(
    private: State, *, parsed: bool, correct: bool, message: str
) -> State:
    return {
        "family": FAMILY_KEY,
        "generator_version": private["generator_version"],
        "difficulty": private["difficulty"],
        "parsed": parsed,
        "correct": correct,
        "message": message,
        "continuous_score": 1.0 if correct else 0.0,
        "evidence": 1 if correct else -1,
    }


def evaluate(answer: str, private: State) -> State:
    raw_text = re.sub(r"^/?answer\s*", "", answer.strip(), flags=re.IGNORECASE).strip()
    scene = GeometryScene.from_dict(private["scene"])
    task_type = str(private["task_type"])
    perturbations = private["perturbations"]

    if not raw_text:
        return _eval_result(
            private,
            parsed=False,
            correct=False,
            message="Нажмите «Проверить построение» после завершения конструкции.",
        )

    if raw_text.lower() in ("check", "done"):
        passed, msg, _ = _verify_scene_invariant(scene, task_type, perturbations)
        return _eval_result(private, parsed=True, correct=passed, message=msg)

    if ";" not in raw_text and " " not in raw_text and "=" not in raw_text:
        try:
            oid = scene.resolve_ref(raw_text)
        except InvalidConstructionError:
            return _eval_result(
                private,
                parsed=False,
                correct=False,
                message=f"Объект '{raw_text}' не найден на сцене.",
            )
        passed, msg, _ = _verify_scene_invariant(scene, task_type, perturbations, target_id=oid)
        return _eval_result(private, parsed=True, correct=passed, message=msg)

    try:
        execute_construction_script(scene, raw_text)
    except GeometryEngineError as exc:
        return _eval_result(
            private, parsed=False, correct=False, message=f"Ошибка построения: {exc}"
        )
    except ValueError as exc:
        return _eval_result(
            private, parsed=False, correct=False, message=f"Некорректные параметры: {exc}"
        )

    passed, msg, _ = _verify_scene_invariant(scene, task_type, perturbations)
    return _eval_result(private, parsed=True, correct=passed, message=msg)


def reference_answer(private: State) -> tuple[str, list[str]]:
    return f"/answer {private['reference_commands']}", list(private.get("explanation", []))


def debug_details(private: State) -> list[str]:
    scene_raw = private.get("scene") or {}
    nodes = scene_raw.get("nodes") or []
    return [
        f"Задача #{private.get('task_id')}: {private.get('task_type')} (уровень {private.get('difficulty')})",
        f"Узлов в графе: {len(nodes)}, контрольных сдвигов: {len(private.get('perturbations') or [])}",
        f"Эталон: /answer {private.get('reference_commands')}",
    ]


FAMILY = TaskFamily(
    key=FAMILY_KEY,
    version=TASK_VERSION,
    readable_versions=(TASK_VERSION,),
    generate=generate_states,
    evaluate=evaluate,
    actions={},
    tracks_first_action=True,
    reference_answer=reference_answer,
    debug_details=debug_details,
    ai_context=ai_context,
    card=FamilyCard(
        title=PLUGIN_NAME,
        description=PLUGIN_DESCRIPTION,
        skin="graph",
    ),
)
