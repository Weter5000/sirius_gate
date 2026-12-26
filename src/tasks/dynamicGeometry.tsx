import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
  type WheelEvent as ReactWheelEvent,
} from "react";
import { invalidResponse } from "../api/errors";
import {
  isRecord,
  readNumber,
  readString,
  type UnknownRecord,
} from "../api/parsing";
import type { PublicStateBase, TaskKind } from "./kind";
import "./dynamicGeometry.css";

// ============================================================================
// Типы декларативного состояния от бэкенда
// ============================================================================
export type GeoViewport = {
  xmin: number;
  xmax: number;
  ymin: number;
  ymax: number;
};

export type GeoPointPrimitive = {
  primitive: "point";
  id: string;
  pieceKey: string;
  x: number;
  y: number;
  r: number;
  fill: string;
  draggable: boolean;
  parentCurve: string | null;
  opacity: number;
  hiddenPart: boolean;
  isRed: boolean;
};

export type GeoLinePrimitive = {
  primitive: "line";
  id: string;
  pieceKey: string;
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  stroke: string;
  strokeWidth: number;
  dashed: boolean;
  opacity: number;
  hiddenPart: boolean;
  isRed: boolean;
};

export type GeoCirclePrimitive = {
  primitive: "circle";
  id: string;
  pieceKey: string;
  cx: number;
  cy: number;
  r: number;
  stroke: string;
  strokeWidth: number;
  fill: string;
  dashed: boolean;
  opacity: number;
  hiddenPart: boolean;
  isRed: boolean;
};

export type GeoArcPrimitive = {
  primitive: "arc";
  id: string;
  pieceKey: string;
  cx: number;
  cy: number;
  r: number;
  startAngle: number;
  endAngle: number;
  sweepAngle: number;
  stroke: string;
  strokeWidth: number;
  dashed: boolean;
  opacity: number;
  hiddenPart: boolean;
  isRed: boolean;
};

export type GeoSectorPrimitive = {
  primitive: "sector";
  id: string;
  pieceKey: string;
  cx: number;
  cy: number;
  r: number;
  startAngle: number;
  endAngle: number;
  sweepAngle: number;
  stroke: string;
  fill: string;
  opacity: number;
  hiddenPart: boolean;
  isRed: boolean;
};

export type GeoTextPrimitive = {
  primitive: "text";
  id: string;
  anchorId: string | null;
  x: number;
  y: number;
  text: string;
  color: string;
  opacity: number;
  hiddenPart: boolean;
};

export type GeoPrimitive =
  | GeoPointPrimitive
  | GeoLinePrimitive
  | GeoCirclePrimitive
  | GeoArcPrimitive
  | GeoSectorPrimitive
  | GeoTextPrimitive;

export type DagNodeRecipe = {
  id: string;
  kind: string;
  parents: string[];
  params: Record<string, number>;
  color: string;
  strokeWidth: number;
  visible: boolean;
  alwaysHidden: boolean;
  hiddenPieces: string[];
  label: string;
  owner: "system" | "player";
  draggable: boolean;
  deletable: boolean;
};

export type DynamicGeometryView = {
  viewport: GeoViewport;
  showHidden: boolean;
  minFreeDist: number;
  tools: string[];
  dag: DagNodeRecipe[];
};

export type DynamicGeometryPublicState = {
  kind: "dynamic_geometry";
  family: "dynamic_geometry";
  difficulty: number;
  title: string;
  prompt: string;
  showHidden: boolean;
  view: DynamicGeometryView;
  responseHint: string;
};

type ToolId =
  | "move"
  | "free_point"
  | "point_on_object"
  | "intersect"
  | "line_2p"
  | "segment_2p"
  | "ray_2p"
  | "circle_cp"
  | "circle_cr"
  | "angle_3p"
  | "polygon"
  | "midpoint"
  | "perp_bisector"
  | "perp_line"
  | "parallel_line"
  | "angle_bisector"
  | "circumcircle"
  | "incircle"
  | "color"
  | "hide"
  | "show"
  | "delete";

type HitTarget = {
  id: string;
  pieceKey: string;
  hiddenPart: boolean;
  isPoint: boolean;
};

type IntersectionCandidate = {
  id1: string;
  id2: string;
  branch: 0 | 1;
  wx: number;
  wy: number;
  distPx: number;
};

// ============================================================================
// Строгая палитра цветов GeoGebra
// ============================================================================
const COLOR_SYSTEM_INDEPENDENT_POINT = "#29B6F6"; // голубой — независимые точки условия
const COLOR_PLAYER_INDEPENDENT_POINT = "#1565C0"; // синий — независимые точки игрока
const COLOR_DEPENDENT_POINT = "#000000";          // чёрный — все зависимые точки (пересечения)
const COLOR_RED_TAINTED = "#D32F2F";              // красный — вспомогательные построения и их потомки
const COLOR_DARK_RED_MOVABLE = "#8B0000";         // тёмно-красный — подвижная точка на красном объекте
const DEFAULT_CURVE_COLOR = "#212121";
const DEFAULT_ANGLE_COLOR = "#2E7D32";
const LABEL_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ";

const HELPER_MACRO_KINDS: ReadonlySet<string> = new Set([
  "midpoint",
  "perp_bisector",
  "perp_line",
  "parallel_line",
  "angle_bisector",
  "circumcircle",
  "incircle",
]);

const LINE_LIKE_KINDS: ReadonlySet<string> = new Set([
  "line_2p",
  "segment_2p",
  "ray_2p",
  "perp_bisector",
  "perp_line",
  "parallel_line",
  "angle_bisector",
]);

const POINT_KINDS: ReadonlySet<string> = new Set([
  "free_point",
  "intersect",
  "point_on_object",
  "midpoint",
]);

const MOVABLE_POINT_KINDS: ReadonlySet<string> = new Set([
  "free_point",
  "point_on_object",
]);

// Палитра для покраски фигур (без красного, чтобы не путать со вспомогательными)
const PAINT_PALETTE: { name: string; hex: string; title: string }[] = [
  { name: "black", hex: "#212121", title: "Чёрный" },
  { name: "blue", hex: "#1565C0", title: "Синий" },
  { name: "green", hex: "#2E7D32", title: "Зелёный" },
  { name: "orange", hex: "#EF6C00", title: "Оранжевый" },
  { name: "purple", hex: "#6A1B9A", title: "Фиолетовый" },
  { name: "teal", hex: "#00838F", title: "Бирюзовый" },
];

const POINT_PICKING_TOOLS: ReadonlySet<ToolId> = new Set([
  "line_2p",
  "segment_2p",
  "ray_2p",
  "circle_cp",
  "circle_cr",
  "angle_3p",
  "polygon",
  "midpoint",
  "perp_bisector",
  "angle_bisector",
  "circumcircle",
  "incircle",
]);

const POINT_AND_LINE_TOOLS: ReadonlySet<ToolId> = new Set([
  "perp_line",
  "parallel_line",
]);

// ============================================================================
// Кодирование без цифр (только для финальной отправки ответа)
// ============================================================================
const B26_RANGE = 20.0;
const B26_MAX = 26 * 26 * 26 - 1;

function encodeB26Scalar(value: number): string {
  const ratio = Math.min(1, Math.max(0, (value + B26_RANGE) / (2 * B26_RANGE)));
  let n = Math.round(ratio * B26_MAX);
  let out = "";
  for (let i = 0; i < 3; i++) {
    out = String.fromCharCode(97 + (n % 26)) + out;
    n = Math.floor(n / 26);
  }
  return out;
}

function encodeB26Point(x: number, y: number): string {
  return encodeB26Scalar(x) + encodeB26Scalar(y);
}

// ============================================================================
// Локальный 2D DAG-солвер (60 FPS, 0 команд в чат при построениях)
// ============================================================================
const EPS = 1e-9;
const INC_TOL = 1e-4;
const TAU = 2 * Math.PI;
const INF_BOX = { xmin: -80, xmax: 80, ymin: -80, ymax: 80 };

type PtV = { t: "pt"; x: number; y: number };
type LineV = { t: "line"; p0x: number; p0y: number; dx: number; dy: number };
type RayV = { t: "ray"; ox: number; oy: number; dx: number; dy: number };
type SegV = { t: "seg"; ax: number; ay: number; bx: number; by: number; len: number; dx: number; dy: number };
type CirV = { t: "cir"; cx: number; cy: number; r: number };
type AngV = { t: "ang"; vx: number; vy: number; start: number; sweep: number };
type LiveVal = PtV | LineV | RayV | SegV | CirV | AngV;

function normAng(a: number): number {
  const r = a % TAU;
  return r >= 0 ? r : r + TAU;
}

function canonicalPieceKey(pk: string): string {
  const parts = pk.split(":");
  if (parts.length === 3 && parts[0] === "seg") {
    const [a, b] = parts[1] <= parts[2] ? [parts[1], parts[2]] : [parts[2], parts[1]];
    return `seg:${a}:${b}`;
  }
  return pk;
}

function cloneDag(dag: DagNodeRecipe[]): DagNodeRecipe[] {
  return dag.map((n) => ({
    ...n,
    parents: [...n.parents],
    params: { ...n.params },
    hiddenPieces: [...n.hiddenPieces],
  }));
}

function computeTaintedMap(dag: DagNodeRecipe[]): Map<string, boolean> {
  const tainted = new Map<string, boolean>();
  for (const n of dag) {
    if (n.owner === "system") {
      tainted.set(n.id, false);
    } else if (HELPER_MACRO_KINDS.has(n.kind)) {
      tainted.set(n.id, true);
    } else {
      tainted.set(n.id, n.parents.some((pid) => tainted.get(pid) === true));
    }
  }
  return tainted;
}

function effectiveColor(node: DagNodeRecipe, isRed: boolean): string {
  if (isRed) {
    return node.kind === "point_on_object" ? COLOR_DARK_RED_MOVABLE : COLOR_RED_TAINTED;
  }
  if (POINT_KINDS.has(node.kind)) {
    if (MOVABLE_POINT_KINDS.has(node.kind)) {
      return node.owner === "system"
        ? COLOR_SYSTEM_INDEPENDENT_POINT
        : COLOR_PLAYER_INDEPENDENT_POINT;
    }
    return COLOR_DEPENDENT_POINT;
  }
  return node.color;
}

function getDependentsSet(dag: DagNodeRecipe[], rootId: string): Set<string> {
  const childrenMap = new Map<string, string[]>();
  for (const n of dag) {
    for (const pid of n.parents) {
      const list = childrenMap.get(pid);
      if (list) list.push(n.id);
      else childrenMap.set(pid, [n.id]);
    }
  }
  const visited = new Set<string>([rootId]);
  const queue = [rootId];
  while (queue.length > 0) {
    const cur = queue.shift()!;
    for (const ch of childrenMap.get(cur) ?? []) {
      if (!visited.has(ch)) {
        visited.add(ch);
        queue.push(ch);
      }
    }
  }
  return visited;
}

function nextPointLabel(dag: DagNodeRecipe[]): string {
  const used = new Set(
    dag.filter((n) => n.label && !n.alwaysHidden).map((n) => n.label),
  );
  let idx = 0;
  while (true) {
    const letter = LABEL_ALPHABET[idx % LABEL_ALPHABET.length];
    const suffix = Math.floor(idx / LABEL_ALPHABET.length);
    const cand = suffix === 0 ? letter : `${letter}${suffix}`;
    if (!used.has(cand)) return cand;
    idx++;
  }
}

function nextNodeId(dag: DagNodeRecipe[], prefix: string): string {
  const used = new Set(dag.map((n) => n.id));
  let k = 1;
  while (used.has(`${prefix}_${k}`)) k++;
  return `${prefix}_${k}`;
}

function clipParametricLine(
  p0x: number,
  p0y: number,
  dx: number,
  dy: number,
  tMin: number | null,
  tMax: number | null,
): [number, number, number, number] | null {
  let lo = tMin === null ? -1e9 : tMin;
  let hi = tMax === null ? 1e9 : tMax;
  const checks: [number, number][] = [
    [-dx, p0x - INF_BOX.xmin],
    [dx, INF_BOX.xmax - p0x],
    [-dy, p0y - INF_BOX.ymin],
    [dy, INF_BOX.ymax - p0y],
  ];
  for (const [p, q] of checks) {
    if (Math.abs(p) < EPS) {
      if (q < -EPS) return null;
    } else {
      const r = q / p;
      if (p < 0) {
        if (r > hi) return null;
        if (r > lo) lo = r;
      } else {
        if (r < lo) return null;
        if (r < hi) hi = r;
      }
    }
  }
  if (hi - lo < EPS) return null;
  return [p0x + lo * dx, p0y + lo * dy, p0x + hi * dx, p0y + hi * dy];
}

function lineLikeInfo(v: LineV | RayV | SegV) {
  if (v.t === "line") return { p0x: v.p0x, p0y: v.p0y, dx: v.dx, dy: v.dy, minT: null as number | null, maxT: null as number | null };
  if (v.t === "ray") return { p0x: v.ox, p0y: v.oy, dx: v.dx, dy: v.dy, minT: 0 as number | null, maxT: null as number | null };
  return { p0x: v.ax, p0y: v.ay, dx: v.dx, dy: v.dy, minT: 0 as number | null, maxT: v.len as number | null };
}

function inTRange(t: number, minT: number | null, maxT: number | null): boolean {
  if (minT !== null && t < minT - EPS) return false;
  if (maxT !== null && t > maxT + EPS) return false;
  return true;
}

function evalIntersectLive(v1: LiveVal, v2: LiveVal): [PtV | null, PtV | null] {
  const isL1 = v1.t === "line" || v1.t === "ray" || v1.t === "seg";
  const isL2 = v2.t === "line" || v2.t === "ray" || v2.t === "seg";

  if (isL1 && isL2) {
    const a = lineLikeInfo(v1 as LineV | RayV | SegV);
    const b = lineLikeInfo(v2 as LineV | RayV | SegV);
    const det = a.dx * b.dy - a.dy * b.dx;
    if (Math.abs(det) < EPS) return [null, null];
    const rx = b.p0x - a.p0x;
    const ry = b.p0y - a.p0y;
    const t1 = (rx * b.dy - ry * b.dx) / det;
    const t2 = (rx * a.dy - ry * a.dx) / det;
    if (!inTRange(t1, a.minT, a.maxT) || !inTRange(t2, b.minT, b.maxT)) return [null, null];
    return [{ t: "pt", x: a.p0x + t1 * a.dx, y: a.p0y + t1 * a.dy }, null];
  }

  if ((isL1 && v2.t === "cir") || (v1.t === "cir" && isL2)) {
    const l = lineLikeInfo((isL1 ? v1 : v2) as LineV | RayV | SegV);
    const c = (isL1 ? v2 : v1) as CirV;
    const tc = (c.cx - l.p0x) * l.dx + (c.cy - l.p0y) * l.dy;
    const hx = l.p0x + tc * l.dx;
    const hy = l.p0y + tc * l.dy;
    const hSq = (c.cx - hx) ** 2 + (c.cy - hy) ** 2;
    const rSq = c.r * c.r;
    if (hSq > rSq + EPS) return [null, null];
    const delta = Math.sqrt(Math.max(0, rSq - hSq));
    if (delta < EPS) {
      return [inTRange(tc, l.minT, l.maxT) ? { t: "pt", x: hx, y: hy } : null, null];
    }
    const t0 = tc - delta;
    const t1 = tc + delta;
    return [
      inTRange(t0, l.minT, l.maxT) ? { t: "pt", x: l.p0x + t0 * l.dx, y: l.p0y + t0 * l.dy } : null,
      inTRange(t1, l.minT, l.maxT) ? { t: "pt", x: l.p0x + t1 * l.dx, y: l.p0y + t1 * l.dy } : null,
    ];
  }

  if (v1.t === "cir" && v2.t === "cir") {
    const dx = v2.cx - v1.cx;
    const dy = v2.cy - v1.cy;
    const d = Math.hypot(dx, dy);
    if (d < EPS || d > v1.r + v2.r + EPS || d < Math.abs(v1.r - v2.r) - EPS) return [null, null];
    const a = (v1.r * v1.r - v2.r * v2.r + d * d) / (2 * d);
    const hSq = v1.r * v1.r - a * a;
    if (hSq < -EPS) return [null, null];
    const h = Math.sqrt(Math.max(0, hSq));
    const ex = dx / d;
    const ey = dy / d;
    const nx = -ey;
    const ny = ex;
    const mx = v1.cx + a * ex;
    const my = v1.cy + a * ey;
    if (h < EPS) return [{ t: "pt", x: mx, y: my }, null];
    return [
      { t: "pt", x: mx + h * nx, y: my + h * ny },
      { t: "pt", x: mx - h * nx, y: my - h * ny },
    ];
  }

  return [null, null];
}

function projectParamLive(curve: LineV | RayV | SegV | CirV, x: number, y: number): number {
  if (curve.t === "line") return (x - curve.p0x) * curve.dx + (y - curve.p0y) * curve.dy;
  if (curve.t === "ray") return Math.max(0, (x - curve.ox) * curve.dx + (y - curve.oy) * curve.dy);
  if (curve.t === "seg") {
    if (curve.len < EPS) return 0.5;
    return Math.min(1, Math.max(0, ((x - curve.ax) * curve.dx + (y - curve.ay) * curve.dy) / curve.len));
  }
  return normAng(Math.atan2(y - curve.cy, x - curve.cx));
}

function pointFromParamLive(curve: LineV | RayV | SegV | CirV, param: number): PtV {
  if (curve.t === "line") return { t: "pt", x: curve.p0x + param * curve.dx, y: curve.p0y + param * curve.dy };
  if (curve.t === "ray") {
    const t = Math.max(0, param);
    return { t: "pt", x: curve.ox + t * curve.dx, y: curve.oy + t * curve.dy };
  }
  if (curve.t === "seg") {
    const u = Math.min(1, Math.max(0, param));
    return { t: "pt", x: curve.ax + u * (curve.bx - curve.ax), y: curve.ay + u * (curve.by - curve.ay) };
  }
  return { t: "pt", x: curve.cx + curve.r * Math.cos(param), y: curve.cy + curve.r * Math.sin(param) };
}

function distToCurveLive(curve: LineV | RayV | SegV | CirV, px: number, py: number): number {
  if (curve.t === "line") return Math.abs((px - curve.p0x) * -curve.dy + (py - curve.p0y) * curve.dx);
  if (curve.t === "ray") {
    const t = Math.max(0, (px - curve.ox) * curve.dx + (py - curve.oy) * curve.dy);
    return Math.hypot(px - (curve.ox + t * curve.dx), py - (curve.oy + t * curve.dy));
  }
  if (curve.t === "seg") {
    const t = Math.min(curve.len, Math.max(0, (px - curve.ax) * curve.dx + (py - curve.ay) * curve.dy));
    return Math.hypot(px - (curve.ax + t * curve.dx), py - (curve.ay + t * curve.dy));
  }
  return Math.abs(Math.hypot(px - curve.cx, py - curve.cy) - curve.r);
}

function evalDagValues(dag: DagNodeRecipe[]): Map<string, LiveVal | null> {
  const vals = new Map<string, LiveVal | null>();
  for (const node of dag) {
    if (node.kind === "free_point") {
      vals.set(node.id, { t: "pt", x: node.params.x ?? 0, y: node.params.y ?? 0 });
      continue;
    }
    const pvals = node.parents.map((pid) => vals.get(pid) ?? null);
    if (pvals.some((v) => v === null)) {
      vals.set(node.id, null);
      continue;
    }

    if (node.kind === "point_on_object") {
      const curve = pvals[0] as LineV | RayV | SegV | CirV;
      vals.set(node.id, pointFromParamLive(curve, node.params.param ?? 0));
    } else if (node.kind === "line_2p") {
      const a = pvals[0] as PtV;
      const b = pvals[1] as PtV;
      const d = Math.hypot(b.x - a.x, b.y - a.y);
      vals.set(node.id, d < EPS ? null : { t: "line", p0x: a.x, p0y: a.y, dx: (b.x - a.x) / d, dy: (b.y - a.y) / d });
    } else if (node.kind === "ray_2p") {
      const a = pvals[0] as PtV;
      const b = pvals[1] as PtV;
      const d = Math.hypot(b.x - a.x, b.y - a.y);
      vals.set(node.id, d < EPS ? null : { t: "ray", ox: a.x, oy: a.y, dx: (b.x - a.x) / d, dy: (b.y - a.y) / d });
    } else if (node.kind === "segment_2p") {
      const a = pvals[0] as PtV;
      const b = pvals[1] as PtV;
      const d = Math.hypot(b.x - a.x, b.y - a.y);
      vals.set(
        node.id,
        d < EPS ? null : { t: "seg", ax: a.x, ay: a.y, bx: b.x, by: b.y, len: d, dx: (b.x - a.x) / d, dy: (b.y - a.y) / d },
      );
    } else if (node.kind === "circle_cp") {
      const c = pvals[0] as PtV;
      const p = pvals[1] as PtV;
      const r = Math.hypot(p.x - c.x, p.y - c.y);
      vals.set(node.id, r < EPS ? null : { t: "cir", cx: c.x, cy: c.y, r });
    } else if (node.kind === "circle_cr") {
      const c = pvals[0] as PtV;
      const r1 = pvals[1] as PtV;
      const r2 = pvals[2] as PtV;
      const r = Math.hypot(r2.x - r1.x, r2.y - r1.y);
      vals.set(node.id, r < EPS ? null : { t: "cir", cx: c.x, cy: c.y, r });
    } else if (node.kind === "midpoint") {
      const a = pvals[0] as PtV;
      const b = pvals[1] as PtV;
      vals.set(node.id, { t: "pt", x: 0.5 * (a.x + b.x), y: 0.5 * (a.y + b.y) });
    } else if (node.kind === "perp_bisector") {
      const a = pvals[0] as PtV;
      const b = pvals[1] as PtV;
      const d = Math.hypot(b.x - a.x, b.y - a.y);
      vals.set(
        node.id,
        d < EPS
          ? null
          : {
              t: "line",
              p0x: 0.5 * (a.x + b.x),
              p0y: 0.5 * (a.y + b.y),
              dx: -(b.y - a.y) / d,
              dy: (b.x - a.x) / d,
            },
      );
    } else if (node.kind === "perp_line") {
      const p = pvals[0] as PtV;
      const l = lineLikeInfo(pvals[1] as LineV | RayV | SegV);
      vals.set(node.id, { t: "line", p0x: p.x, p0y: p.y, dx: -l.dy, dy: l.dx });
    } else if (node.kind === "parallel_line") {
      const p = pvals[0] as PtV;
      const l = lineLikeInfo(pvals[1] as LineV | RayV | SegV);
      vals.set(node.id, { t: "line", p0x: p.x, p0y: p.y, dx: l.dx, dy: l.dy });
    } else if (node.kind === "angle_bisector") {
      const p1 = pvals[0] as PtV;
      const v = pvals[1] as PtV;
      const p2 = pvals[2] as PtV;
      const d1 = Math.hypot(p1.x - v.x, p1.y - v.y);
      const d2 = Math.hypot(p2.x - v.x, p2.y - v.y);
      if (d1 < EPS || d2 < EPS) {
        vals.set(node.id, null);
      } else {
        const u1x = (p1.x - v.x) / d1;
        const u1y = (p1.y - v.y) / d1;
        const u2x = (p2.x - v.x) / d2;
        const u2y = (p2.y - v.y) / d2;
        const bx = u1x + u2x;
        const by = u1y + u2y;
        const bl = Math.hypot(bx, by);
        vals.set(
          node.id,
          bl < EPS
            ? { t: "line", p0x: v.x, p0y: v.y, dx: -u1y, dy: u1x }
            : { t: "line", p0x: v.x, p0y: v.y, dx: bx / bl, dy: by / bl },
        );
      }
    } else if (node.kind === "circumcircle") {
      const p1 = pvals[0] as PtV;
      const p2 = pvals[1] as PtV;
      const p3 = pvals[2] as PtV;
      const d = 2 * (p1.x * (p2.y - p3.y) + p2.x * (p3.y - p1.y) + p3.x * (p1.y - p2.y));
      if (Math.abs(d) < EPS) {
        vals.set(node.id, null);
      } else {
        const s1 = p1.x * p1.x + p1.y * p1.y;
        const s2 = p2.x * p2.x + p2.y * p2.y;
        const s3 = p3.x * p3.x + p3.y * p3.y;
        const ux = (s1 * (p2.y - p3.y) + s2 * (p3.y - p1.y) + s3 * (p1.y - p2.y)) / d;
        const uy = (s1 * (p3.x - p2.x) + s2 * (p1.x - p3.x) + s3 * (p2.x - p1.x)) / d;
        const r = Math.hypot(ux - p1.x, uy - p1.y);
        vals.set(node.id, r < EPS ? null : { t: "cir", cx: ux, cy: uy, r });
      }
    } else if (node.kind === "incircle") {
      const p1 = pvals[0] as PtV;
      const p2 = pvals[1] as PtV;
      const p3 = pvals[2] as PtV;
      const a = Math.hypot(p2.x - p3.x, p2.y - p3.y);
      const b = Math.hypot(p3.x - p1.x, p3.y - p1.y);
      const c = Math.hypot(p1.x - p2.x, p1.y - p2.y);
      const perim = a + b + c;
      const area2 = Math.abs((p2.x - p1.x) * (p3.y - p1.y) - (p2.y - p1.y) * (p3.x - p1.x));
      if (perim < EPS || area2 < EPS) {
        vals.set(node.id, null);
      } else {
        const ix = (a * p1.x + b * p2.x + c * p3.x) / perim;
        const iy = (a * p1.y + b * p2.y + c * p3.y) / perim;
        vals.set(node.id, { t: "cir", cx: ix, cy: iy, r: area2 / perim });
      }
    } else if (node.kind === "intersect") {
      const [p0, p1] = evalIntersectLive(pvals[0]!, pvals[1]!);
      vals.set(node.id, (node.params.branch ?? 0) === 0 ? p0 : p1);
    } else if (node.kind === "angle_3p") {
      const p1 = pvals[0] as PtV;
      const v = pvals[1] as PtV;
      const p2 = pvals[2] as PtV;
      if (Math.hypot(p1.x - v.x, p1.y - v.y) < EPS || Math.hypot(p2.x - v.x, p2.y - v.y) < EPS) {
        vals.set(node.id, null);
      } else {
        const a1 = normAng(Math.atan2(p1.y - v.y, p1.x - v.x));
        const a2 = normAng(Math.atan2(p2.y - v.y, p2.x - v.x));
        const diff = (a2 - a1 + TAU) % TAU;
        const start = diff <= Math.PI ? a1 : a2;
        const sweep = diff <= Math.PI ? diff : TAU - diff;
        vals.set(node.id, { t: "ang", vx: v.x, vy: v.y, start, sweep });
      }
    } else {
      vals.set(node.id, null);
    }
  }
  return vals;
}

function buildPrimitivesFromDag(
  dag: DagNodeRecipe[],
  vals: Map<string, LiveVal | null>,
  tainted: Map<string, boolean>,
): GeoPrimitive[] {
  // ВАЖНО (фикс бага скрытия): для разбиения кривых учитываем ВСЕ не-alwaysHidden точки
  // (даже скрытые), чтобы скрытие точки не разрушало скрытые участки кривой!
  const splitPoints: { id: string; x: number; y: number }[] = [];
  for (const node of dag) {
    if (node.alwaysHidden) continue;
    const v = vals.get(node.id);
    if (v && v.t === "pt") splitPoints.push({ id: node.id, x: v.x, y: v.y });
  }

  const out: GeoPrimitive[] = [];
  for (const node of dag) {
    if (node.alwaysHidden) continue;
    const v = vals.get(node.id);
    if (!v) continue;
    const baseHidden = !node.visible;
    const isRed = tainted.get(node.id) === true;
    const effColor = effectiveColor(node, isRed);

    if (v.t === "pt") {
      out.push({
        primitive: "point",
        id: node.id,
        pieceKey: "whole",
        x: v.x,
        y: v.y,
        r: node.draggable ? 4.5 : 3.8,
        fill: baseHidden ? "#9E9E9E" : effColor,
        draggable: node.draggable,
        parentCurve: node.kind === "point_on_object" && node.parents.length > 0 ? node.parents[0] : null,
        opacity: baseHidden ? 0.55 : 1,
        hiddenPart: baseHidden,
        isRed,
      });
      if (node.label) {
        out.push({
          primitive: "text",
          id: `${node.id}_label`,
          anchorId: node.id,
          x: v.x,
          y: v.y,
          text: node.label,
          color: baseHidden ? "#757575" : effColor,
          opacity: baseHidden ? 0.6 : 1,
          hiddenPart: baseHidden,
        });
      }
      continue;
    }

    if (v.t === "ang") {
      out.push({
        primitive: "sector",
        id: node.id,
        pieceKey: "whole",
        cx: v.vx,
        cy: v.vy,
        r: 0.55,
        startAngle: v.start,
        endAngle: v.start + v.sweep,
        sweepAngle: v.sweep,
        stroke: baseHidden ? "#9E9E9E" : effColor,
        fill: baseHidden ? "#9E9E9E" : effColor,
        opacity: baseHidden ? 0.14 : 0.22,
        hiddenPart: baseHidden,
        isRed,
      });
      continue;
    }

    const hiddenSet = new Set(node.hiddenPieces.map(canonicalPieceKey));
    const incRaw: { id: string; x: number; y: number; param: number }[] = [];
    for (const pt of splitPoints) {
      if (distToCurveLive(v, pt.x, pt.y) <= INC_TOL) {
        const param =
          v.t === "cir"
            ? normAng(Math.atan2(pt.y - v.cy, pt.x - v.cx))
            : v.t === "line"
              ? (pt.x - v.p0x) * v.dx + (pt.y - v.p0y) * v.dy
              : v.t === "ray"
                ? (pt.x - v.ox) * v.dx + (pt.y - v.oy) * v.dy
                : (pt.x - v.ax) * v.dx + (pt.y - v.ay) * v.dy;
        incRaw.push({ ...pt, param });
      }
    }
    incRaw.sort((a, b) => a.param - b.param);
    const inc: typeof incRaw = [];
    for (const item of incRaw) {
      if (inc.length === 0 || Math.hypot(inc[inc.length - 1].x - item.x, inc[inc.length - 1].y - item.y) > 1e-4) {
        inc.push(item);
      }
    }
    if (v.t === "cir" && inc.length >= 2 && Math.hypot(inc[0].x - inc[inc.length - 1].x, inc[0].y - inc[inc.length - 1].y) <= 1e-4) {
      inc.pop();
    }

    const pushLine = (x1: number, y1: number, x2: number, y2: number, pk: string) => {
      const isH = baseHidden || hiddenSet.has(canonicalPieceKey(pk));
      out.push({
        primitive: "line",
        id: node.id,
        pieceKey: pk,
        x1,
        y1,
        x2,
        y2,
        stroke: isH ? "#9E9E9E" : effColor,
        strokeWidth: node.strokeWidth,
        dashed: isH,
        opacity: isH ? 0.65 : 1,
        hiddenPart: isH,
        isRed,
      });
    };

    if (v.t === "line") {
      if (inc.length === 0) {
        const s = clipParametricLine(v.p0x, v.p0y, v.dx, v.dy, null, null);
        if (s) pushLine(s[0], s[1], s[2], s[3], "whole");
      } else {
        const sNeg = clipParametricLine(v.p0x, v.p0y, v.dx, v.dy, null, inc[0].param);
        if (sNeg) pushLine(sNeg[0], sNeg[1], sNeg[2], sNeg[3], `ray_neg:${inc[0].id}`);
        for (let i = 0; i < inc.length - 1; i++) {
          pushLine(inc[i].x, inc[i].y, inc[i + 1].x, inc[i + 1].y, canonicalPieceKey(`seg:${inc[i].id}:${inc[i + 1].id}`));
        }
        const last = inc[inc.length - 1];
        const sPos = clipParametricLine(v.p0x, v.p0y, v.dx, v.dy, last.param, null);
        if (sPos) pushLine(sPos[0], sPos[1], sPos[2], sPos[3], `ray_pos:${last.id}`);
      }
    } else if (v.t === "ray") {
      if (inc.length <= 1) {
        const s = clipParametricLine(v.ox, v.oy, v.dx, v.dy, 0, null);
        if (s) pushLine(s[0], s[1], s[2], s[3], "whole");
      } else {
        for (let i = 0; i < inc.length - 1; i++) {
          pushLine(inc[i].x, inc[i].y, inc[i + 1].x, inc[i + 1].y, canonicalPieceKey(`seg:${inc[i].id}:${inc[i + 1].id}`));
        }
        const last = inc[inc.length - 1];
        const sPos = clipParametricLine(v.ox, v.oy, v.dx, v.dy, last.param, null);
        if (sPos) pushLine(sPos[0], sPos[1], sPos[2], sPos[3], `ray_pos:${last.id}`);
      }
    } else if (v.t === "seg") {
      if (inc.length <= 2) {
        pushLine(v.ax, v.ay, v.bx, v.by, "whole");
      } else {
        for (let i = 0; i < inc.length - 1; i++) {
          pushLine(inc[i].x, inc[i].y, inc[i + 1].x, inc[i + 1].y, canonicalPieceKey(`seg:${inc[i].id}:${inc[i + 1].id}`));
        }
      }
    } else if (v.t === "cir") {
      if (inc.length <= 1) {
        const isH = baseHidden || hiddenSet.has("whole");
        out.push({
          primitive: "circle",
          id: node.id,
          pieceKey: "whole",
          cx: v.cx,
          cy: v.cy,
          r: v.r,
          stroke: isH ? "#9E9E9E" : effColor,
          strokeWidth: node.strokeWidth,
          fill: "none",
          dashed: isH,
          opacity: isH ? 0.65 : 1,
          hiddenPart: isH,
          isRed,
        });
      } else {
        for (let i = 0; i < inc.length; i++) {
          const a = inc[i];
          const b = inc[(i + 1) % inc.length];
          const sweep = (b.param - a.param + TAU) % TAU;
          if (sweep < EPS) continue;
          const pk = `arc:${a.id}:${b.id}`;
          const isH = baseHidden || hiddenSet.has(pk);
          out.push({
            primitive: "arc",
            id: node.id,
            pieceKey: pk,
            cx: v.cx,
            cy: v.cy,
            r: v.r,
            startAngle: a.param,
            endAngle: a.param + sweep,
            sweepAngle: sweep,
            stroke: isH ? "#9E9E9E" : effColor,
            strokeWidth: node.strokeWidth,
            dashed: isH,
            opacity: isH ? 0.65 : 1,
            hiddenPart: isH,
            isRed,
          });
        }
      }
    }
  }
  return out;
}

/**
 * При добавлении новой точки P на кривые, если P попала внутрь уже скрытого участка,
 * автоматически переносит скрытие на оба новых подучастка (чтобы скрытые участки не спавнились заново).
 */
function propagateHiddenSplit(
  oldDag: DagNodeRecipe[],
  newDag: DagNodeRecipe[],
): DagNodeRecipe[] {
  const oldVals = evalDagValues(oldDag);
  const newVals = evalDagValues(newDag);
  const oldTainted = computeTaintedMap(oldDag);
  const newTainted = computeTaintedMap(newDag);
  const oldPrims = buildPrimitivesFromDag(oldDag, oldVals, oldTainted);
  const newPrims = buildPrimitivesFromDag(newDag, newVals, newTainted);

  // Для каждой кривой с hiddenPieces проверяем, какие новые участки геометрически лежат внутри старых скрытых
  const result = cloneDag(newDag);
  for (const node of result) {
    if (!node.visible || node.hiddenPieces.length === 0) continue;
    const oldHidden = oldPrims.filter((p) => p.id === node.id && p.hiddenPart);
    if (oldHidden.length === 0) continue;
    const curPieces = newPrims.filter((p) => p.id === node.id && p.pieceKey !== "whole");
    const updatedHidden = new Set(node.hiddenPieces.map(canonicalPieceKey));
    for (const piece of curPieces) {
      const pk = canonicalPieceKey(piece.pieceKey);
      if (updatedHidden.has(pk)) continue;
      // Средняя точка нового участка
      let mx = 0;
      let my = 0;
      if (piece.primitive === "line") {
        mx = 0.5 * (piece.x1 + piece.x2);
        my = 0.5 * (piece.y1 + piece.y2);
      } else if (piece.primitive === "arc") {
        const midAng = piece.startAngle + 0.5 * piece.sweepAngle;
        mx = piece.cx + piece.r * Math.cos(midAng);
        my = piece.cy + piece.r * Math.sin(midAng);
      } else {
        continue;
      }
      // Проверяем, попадала ли эта средняя точка внутрь какого-либо старого скрытого участка
      const wasHidden = oldHidden.some((hp) => {
        if (hp.primitive === "line") {
          return distToSegment(mx, my, hp.x1, hp.y1, hp.x2, hp.y2) < 1e-3;
        }
        if (hp.primitive === "arc") {
          return (
            Math.abs(Math.hypot(mx - hp.cx, my - hp.cy) - hp.r) < 1e-3 &&
            angleInArc(mx, my, hp.cx, hp.cy, hp.startAngle, hp.sweepAngle)
          );
        }
        return false;
      });
      if (wasHidden) updatedHidden.add(pk);
    }
    node.hiddenPieces = Array.from(updatedHidden);
  }
  return result;
}

/** Компилирует локальный DAG игрока в одну безкоординатную команду /answer ... */
function compilePlayerDagToAnswer(
  dag: DagNodeRecipe[],
  vals: Map<string, LiveVal | null>,
): string {
  const stmts: string[] = [];
  for (const n of dag) {
    if (n.owner !== "player") continue;
    if (n.kind === "free_point") {
      stmts.push(`${n.id}=point ${encodeB26Point(n.params.x ?? 0, n.params.y ?? 0)}`);
    } else if (n.kind === "point_on_object") {
      const v = vals.get(n.id);
      if (v && v.t === "pt") {
        stmts.push(`${n.id}=point_on ${n.parents[0]} ${encodeB26Point(v.x, v.y)}`);
      } else {
        stmts.push(`${n.id}=point_on ${n.parents[0]}`);
      }
    } else if (n.kind === "intersect") {
      stmts.push(`${n.id}=intersect ${n.parents[0]} ${n.parents[1]} ${n.params.branch ?? 0}`);
    } else if (n.kind === "line_2p") {
      stmts.push(`${n.id}=line ${n.parents[0]} ${n.parents[1]}`);
    } else if (n.kind === "segment_2p") {
      stmts.push(`${n.id}=segment ${n.parents[0]} ${n.parents[1]}`);
    } else if (n.kind === "ray_2p") {
      stmts.push(`${n.id}=ray ${n.parents[0]} ${n.parents[1]}`);
    } else if (n.kind === "circle_cp") {
      stmts.push(`${n.id}=circle_cp ${n.parents[0]} ${n.parents[1]}`);
    } else if (n.kind === "circle_cr") {
      stmts.push(`${n.id}=circle_cr ${n.parents[0]} ${n.parents[1]} ${n.parents[2]}`);
    } else if (n.kind === "angle_3p") {
      stmts.push(`${n.id}=angle ${n.parents[0]} ${n.parents[1]} ${n.parents[2]}`);
    } else if (n.kind === "midpoint") {
      stmts.push(`${n.id}=midpoint ${n.parents[0]} ${n.parents[1]}`);
    } else if (n.kind === "perp_bisector") {
      stmts.push(`${n.id}=perp_bisector ${n.parents[0]} ${n.parents[1]}`);
    } else if (n.kind === "perp_line") {
      stmts.push(`${n.id}=perp_line ${n.parents[0]} ${n.parents[1]}`);
    } else if (n.kind === "parallel_line") {
      stmts.push(`${n.id}=parallel_line ${n.parents[0]} ${n.parents[1]}`);
    } else if (n.kind === "angle_bisector") {
      stmts.push(`${n.id}=angle_bisector ${n.parents[0]} ${n.parents[1]} ${n.parents[2]}`);
    } else if (n.kind === "circumcircle") {
      stmts.push(`${n.id}=circumcircle ${n.parents[0]} ${n.parents[1]} ${n.parents[2]}`);
    } else if (n.kind === "incircle") {
      stmts.push(`${n.id}=incircle ${n.parents[0]} ${n.parents[1]} ${n.parents[2]}`);
    }
  }
  return stmts.length > 0 ? `/answer ${stmts.join("; ")}` : "/answer check";
}

// ============================================================================
// Парсинг состояния от сервера
// ============================================================================
function parseStringArray(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === "string")
    : [];
}

function parseDagNode(item: unknown): DagNodeRecipe | null {
  if (!isRecord(item)) return null;
  const id = readString(item, "id");
  const kind = readString(item, "kind");
  if (!id || !kind) return null;
  const paramsRaw = isRecord(item.params) ? item.params : {};
  const params: Record<string, number> = {};
  for (const [k, v] of Object.entries(paramsRaw)) {
    if (typeof v === "number" && Number.isFinite(v)) params[k] = v;
  }
  const ownerRaw = readString(item, "owner");
  return {
    id,
    kind,
    parents: parseStringArray(item.parents),
    params,
    color: readString(item, "color") ?? DEFAULT_CURVE_COLOR,
    strokeWidth: readNumber(item, "stroke_width", "strokeWidth") ?? 1.9,
    visible: item.visible !== false,
    alwaysHidden: item.always_hidden === true || item.alwaysHidden === true,
    hiddenPieces: parseStringArray(item.hidden_pieces ?? item.hiddenPieces),
    label: readString(item, "label") ?? "",
    owner: ownerRaw === "system" ? "system" : "player",
    draggable: item.draggable === true,
    deletable: item.deletable !== false,
  };
}

function parseDynamicGeometryState(
  state: UnknownRecord,
  base: PublicStateBase,
): DynamicGeometryPublicState {
  const viewRaw = state.view;
  if (!isRecord(viewRaw)) {
    throw invalidResponse("Сервер вернул некорректное описание холста.", state);
  }
  const vpRaw = viewRaw.viewport;
  const viewport: GeoViewport = isRecord(vpRaw)
    ? {
        xmin: readNumber(vpRaw, "xmin") ?? -6,
        xmax: readNumber(vpRaw, "xmax") ?? 6,
        ymin: readNumber(vpRaw, "ymin") ?? -4.5,
        ymax: readNumber(vpRaw, "ymax") ?? 4.5,
      }
    : { xmin: -6, xmax: 6, ymin: -4.5, ymax: 4.5 };

  const dndRaw = viewRaw.drag_and_drop ?? viewRaw.dragAndDrop;
  const minFreeDist = isRecord(dndRaw)
    ? (readNumber(dndRaw, "min_free_dist", "minFreeDist") ?? 0.35)
    : 0.35;

  const dag = Array.isArray(viewRaw.dag)
    ? viewRaw.dag.flatMap((item) => {
        const parsed = parseDagNode(item);
        return parsed ? [parsed] : [];
      })
    : [];

  return {
    kind: "dynamic_geometry",
    family: "dynamic_geometry",
    difficulty: readNumber(state, "difficulty") ?? 1,
    title: readString(state, "title") ?? "Интерактивная геометрия",
    ...base,
    showHidden: state.show_hidden === true || state.showHidden === true,
    view: {
      viewport,
      showHidden: viewRaw.show_hidden === true || viewRaw.showHidden === true,
      minFreeDist,
      tools: parseStringArray(viewRaw.tools),
      dag,
    },
  };
}

// ============================================================================
// Хит-тестинг
// ============================================================================
function distToSegment(
  px: number,
  py: number,
  ax: number,
  ay: number,
  bx: number,
  by: number,
): number {
  const vx = bx - ax;
  const vy = by - ay;
  const lenSq = vx * vx + vy * vy;
  if (lenSq < 1e-8) return Math.hypot(px - ax, py - ay);
  const t = Math.max(0, Math.min(1, ((px - ax) * vx + (py - ay) * vy) / lenSq));
  return Math.hypot(px - (ax + t * vx), py - (ay + t * vy));
}

function angleInArc(
  px: number,
  py: number,
  cx: number,
  cy: number,
  startAngle: number,
  sweepAngle: number,
): boolean {
  let ang = Math.atan2(py - cy, px - cx);
  if (ang < 0) ang += Math.PI * 2;
  let rel = (ang - startAngle) % (Math.PI * 2);
  if (rel < 0) rel += Math.PI * 2;
  return rel <= sweepAngle + 0.05;
}

// ============================================================================
// Векторные SVG-иконки инструментов в стиле GeoGebra Classic
// ============================================================================
function ToolIcon({ tool, activeColorHex }: { tool: ToolId; activeColorHex?: string }): ReactNode {
  const blue = "#1565C0";
  const dark = "#212121";
  const gray = "#616161";
  const green = "#2E7D32";
  const red = "#D32F2F";

  switch (tool) {
    case "move":
      return (
        <svg viewBox="0 0 24 24" width="22" height="22">
          <path d="M5 3 L5 19 L9.5 14.8 L12.8 21 L15.2 19.7 L12 13.7 L18 13.7 Z" fill="#ffffff" stroke={dark} strokeWidth="1.5" strokeLinejoin="round" />
        </svg>
      );
    case "free_point":
      return (
        <svg viewBox="0 0 24 24" width="22" height="22">
          <circle cx="12" cy="12" r="4" fill={blue} stroke="#000" strokeWidth="1" />
        </svg>
      );
    case "point_on_object":
      return (
        <svg viewBox="0 0 24 24" width="22" height="22">
          <line x1="3" y1="19" x2="21" y2="5" stroke={dark} strokeWidth="1.7" />
          <circle cx="12" cy="12" r="3.8" fill={blue} stroke="#000" strokeWidth="1" />
        </svg>
      );
    case "intersect":
      return (
        <svg viewBox="0 0 24 24" width="22" height="22">
          <line x1="4" y1="19" x2="20" y2="5" stroke={dark} strokeWidth="1.6" />
          <line x1="4" y1="7" x2="20" y2="17" stroke={dark} strokeWidth="1.6" />
          <circle cx="12" cy="12" r="3.4" fill="#000" stroke="#000" strokeWidth="1" />
        </svg>
      );
    case "line_2p":
      return (
        <svg viewBox="0 0 24 24" width="22" height="22">
          <line x1="2" y1="20" x2="22" y2="4" stroke={dark} strokeWidth="1.7" />
          <circle cx="7.5" cy="15.6" r="3" fill={blue} stroke="#000" strokeWidth="0.9" />
          <circle cx="16.5" cy="8.4" r="3" fill={blue} stroke="#000" strokeWidth="0.9" />
        </svg>
      );
    case "segment_2p":
      return (
        <svg viewBox="0 0 24 24" width="22" height="22">
          <line x1="6" y1="18" x2="18" y2="6" stroke={dark} strokeWidth="1.8" />
          <circle cx="6" cy="18" r="3.2" fill={blue} stroke="#000" strokeWidth="0.9" />
          <circle cx="18" cy="6" r="3.2" fill={blue} stroke="#000" strokeWidth="0.9" />
        </svg>
      );
    case "ray_2p":
      return (
        <svg viewBox="0 0 24 24" width="22" height="22">
          <line x1="5" y1="19" x2="22" y2="3" stroke={dark} strokeWidth="1.7" />
          <circle cx="5" cy="19" r="3.1" fill={blue} stroke="#000" strokeWidth="0.9" />
          <circle cx="13.5" cy="11" r="3.1" fill={blue} stroke="#000" strokeWidth="0.9" />
        </svg>
      );
    case "circle_cp":
      return (
        <svg viewBox="0 0 24 24" width="22" height="22">
          <circle cx="12" cy="12" r="8" fill="none" stroke={dark} strokeWidth="1.6" />
          <circle cx="12" cy="12" r="2.8" fill={blue} stroke="#000" strokeWidth="0.9" />
          <circle cx="19.5" cy="14.8" r="2.8" fill={blue} stroke="#000" strokeWidth="0.9" />
        </svg>
      );
    case "circle_cr":
      return (
        <svg viewBox="0 0 24 24" width="22" height="22">
          <circle cx="12" cy="12" r="8" fill="none" stroke={dark} strokeWidth="1.6" />
          <line x1="12" y1="12" x2="20" y2="12" stroke={gray} strokeWidth="1.2" strokeDasharray="2 2" />
          <circle cx="12" cy="12" r="2.7" fill={blue} stroke="#000" strokeWidth="0.9" />
          <circle cx="6" cy="4.5" r="2.2" fill={blue} stroke="#000" strokeWidth="0.8" />
          <circle cx="14" cy="4.5" r="2.2" fill={blue} stroke="#000" strokeWidth="0.8" />
        </svg>
      );
    case "angle_3p":
      return (
        <svg viewBox="0 0 24 24" width="22" height="22">
          <path d="M5 18 L14 18 A9 9 0 0 0 11.4 11.6 Z" fill="rgba(46,125,50,0.25)" stroke={green} strokeWidth="1.3" />
          <line x1="5" y1="18" x2="20" y2="18" stroke={dark} strokeWidth="1.5" />
          <line x1="5" y1="18" x2="16" y2="6" stroke={dark} strokeWidth="1.5" />
          <circle cx="5" cy="18" r="2.6" fill={blue} stroke="#000" strokeWidth="0.8" />
        </svg>
      );
    case "polygon":
      return (
        <svg viewBox="0 0 24 24" width="22" height="22">
          <polygon points="5,18 19,17 13,5" fill="rgba(21,101,192,0.08)" stroke={dark} strokeWidth="1.6" />
          <circle cx="5" cy="18" r="2.6" fill={blue} stroke="#000" strokeWidth="0.8" />
          <circle cx="19" cy="17" r="2.6" fill={blue} stroke="#000" strokeWidth="0.8" />
          <circle cx="13" cy="5" r="2.6" fill={blue} stroke="#000" strokeWidth="0.8" />
        </svg>
      );
    // Красные вспомогательные инструменты
    case "midpoint":
      return (
        <svg viewBox="0 0 24 24" width="22" height="22">
          <line x1="5" y1="18" x2="19" y2="6" stroke={dark} strokeWidth="1.4" />
          <circle cx="5" cy="18" r="2.4" fill={blue} stroke="#000" strokeWidth="0.8" />
          <circle cx="19" cy="6" r="2.4" fill={blue} stroke="#000" strokeWidth="0.8" />
          <circle cx="12" cy="12" r="3.4" fill={red} stroke="#000" strokeWidth="0.9" />
        </svg>
      );
    case "perp_bisector":
      return (
        <svg viewBox="0 0 24 24" width="22" height="22">
          <line x1="5" y1="16" x2="19" y2="16" stroke={dark} strokeWidth="1.4" />
          <line x1="12" y1="3" x2="12" y2="21" stroke={red} strokeWidth="1.7" />
          <circle cx="5" cy="16" r="2.4" fill={blue} stroke="#000" strokeWidth="0.8" />
          <circle cx="19" cy="16" r="2.4" fill={blue} stroke="#000" strokeWidth="0.8" />
        </svg>
      );
    case "perp_line":
      return (
        <svg viewBox="0 0 24 24" width="22" height="22">
          <line x1="3" y1="17" x2="21" y2="17" stroke={dark} strokeWidth="1.5" />
          <line x1="11" y1="3" x2="11" y2="21" stroke={red} strokeWidth="1.7" />
          <polyline points="11,13 15,13 15,17" fill="none" stroke={red} strokeWidth="1.1" />
          <circle cx="11" cy="7" r="2.6" fill={blue} stroke="#000" strokeWidth="0.8" />
        </svg>
      );
    case "parallel_line":
      return (
        <svg viewBox="0 0 24 24" width="22" height="22">
          <line x1="3" y1="18" x2="21" y2="10" stroke={dark} strokeWidth="1.5" />
          <line x1="3" y1="12" x2="21" y2="4" stroke={red} strokeWidth="1.7" />
          <circle cx="12" cy="8" r="2.6" fill={blue} stroke="#000" strokeWidth="0.8" />
        </svg>
      );
    case "angle_bisector":
      return (
        <svg viewBox="0 0 24 24" width="22" height="22">
          <line x1="4" y1="19" x2="20" y2="19" stroke={dark} strokeWidth="1.4" />
          <line x1="4" y1="19" x2="14" y2="4" stroke={dark} strokeWidth="1.4" />
          <line x1="4" y1="19" x2="20" y2="9" stroke={red} strokeWidth="1.7" />
          <circle cx="4" cy="19" r="2.5" fill={blue} stroke="#000" strokeWidth="0.8" />
        </svg>
      );
    case "circumcircle":
      return (
        <svg viewBox="0 0 24 24" width="22" height="22">
          <circle cx="12" cy="12" r="8" fill="none" stroke={red} strokeWidth="1.7" />
          <circle cx="12" cy="4" r="2.3" fill={blue} stroke="#000" strokeWidth="0.8" />
          <circle cx="5" cy="16" r="2.3" fill={blue} stroke="#000" strokeWidth="0.8" />
          <circle cx="19" cy="16" r="2.3" fill={blue} stroke="#000" strokeWidth="0.8" />
        </svg>
      );
    case "incircle":
      return (
        <svg viewBox="0 0 24 24" width="22" height="22">
          <polygon points="12,4 4,19 20,19" fill="none" stroke={dark} strokeWidth="1.3" />
          <circle cx="12" cy="14.6" r="4.3" fill="none" stroke={red} strokeWidth="1.7" />
        </svg>
      );
    case "color":
      return (
        <svg viewBox="0 0 24 24" width="22" height="22">
          <circle cx="12" cy="12" r="7.5" fill={activeColorHex ?? blue} stroke="#000" strokeWidth="1.2" />
        </svg>
      );
    case "hide":
      return (
        <svg viewBox="0 0 24 24" width="22" height="22">
          <line x1="3" y1="18" x2="9" y2="12" stroke={dark} strokeWidth="1.7" />
          <line x1="9" y1="12" x2="15" y2="6" stroke="#9e9e9e" strokeWidth="1.7" strokeDasharray="3 2" />
          <line x1="15" y1="6" x2="21" y2="3" stroke={dark} strokeWidth="1.7" />
          <circle cx="9" cy="12" r="2.6" fill={blue} stroke="#000" strokeWidth="0.8" />
          <circle cx="15" cy="6" r="2.6" fill={blue} stroke="#000" strokeWidth="0.8" />
        </svg>
      );
    case "show":
      return (
        <svg viewBox="0 0 24 24" width="22" height="22">
          <path d="M2.5 12 C5.5 7 18.5 7 21.5 12 C18.5 17 5.5 17 2.5 12 Z" fill="none" stroke={green} strokeWidth="1.6" />
          <circle cx="12" cy="12" r="3" fill={green} />
        </svg>
      );
    case "delete":
      return (
        <svg viewBox="0 0 24 24" width="22" height="22">
          <path d="M5 7 L19 7 M9 7 L9 5 L15 5 L15 7 M7 7 L8 19 L16 19 L17 7" fill="none" stroke={red} strokeWidth="1.6" strokeLinejoin="round" />
        </svg>
      );
  }
}

// ============================================================================
// Главный компонент: 100% локальные геометрические действия без спама в чат
// ============================================================================
function DynamicGeometryScene({
  state,
  canAct,
  onCommand,
}: {
  state: DynamicGeometryPublicState;
  canAct: boolean;
  onCommand: (command: string) => void;
}) {
  const svgRef = useRef<SVGSVGElement | null>(null);
  const [svgSize, setSvgSize] = useState<{ w: number; h: number }>({ w: 720, h: 620 });

  const [dag, setDag] = useState<DagNodeRecipe[]>(() => cloneDag(state.view.dag));
  const [undoStack, setUndoStack] = useState<DagNodeRecipe[][]>([]);
  const [redoStack, setRedoStack] = useState<DagNodeRecipe[][]>([]);

  const [tool, setTool] = useState<ToolId>("move");
  const [paintColor, setPaintColor] = useState<string>("blue");
  const [showHidden, setShowHidden] = useState<boolean>(state.showHidden);
  const [showGrid, setShowGrid] = useState<boolean>(true);
  const [isFullscreen, setIsFullscreen] = useState<boolean>(false);
  const [pendingIds, setPendingIds] = useState<string[]>([]);
  const [hoveredTarget, setHoveredTarget] = useState<HitTarget | null>(null);
  const [hoveredInter, setHoveredInter] = useState<IntersectionCandidate | null>(null);

  const initVp = state.view.viewport;
  const [cam, setCam] = useState<{ x: number; y: number; scale: number }>({
    x: (initVp.xmin + initVp.xmax) / 2,
    y: (initVp.ymin + initVp.ymax) / 2,
    scale: 56,
  });

  const [dragState, setDragState] = useState<{
    pointId: string;
    snapshotBefore: DagNodeRecipe[];
    moved: boolean;
  } | null>(null);

  const [panState, setPanState] = useState<{
    startSx: number;
    startSy: number;
    camX: number;
    camY: number;
  } | null>(null);

  const serverDagSignature = useMemo(() => JSON.stringify(state.view.dag), [state.view.dag]);
  useEffect(() => {
    setDag(cloneDag(state.view.dag));
    setUndoStack([]);
    setRedoStack([]);
    setPendingIds([]);
    setShowHidden(state.showHidden);
    setCam({
      x: (state.view.viewport.xmin + state.view.viewport.xmax) / 2,
      y: (state.view.viewport.ymin + state.view.viewport.ymax) / 2,
      scale: 56,
    });
  }, [serverDagSignature]);

  useEffect(() => {
    const el = svgRef.current;
    if (!el) return;
    const sync = () => {
      const r = el.getBoundingClientRect();
      if (r.width > 10 && r.height > 10) {
        setSvgSize((prev) =>
          Math.abs(prev.w - r.width) > 0.5 || Math.abs(prev.h - r.height) > 0.5
            ? { w: r.width, h: r.height }
            : prev,
        );
      }
    };
    sync();
    if (typeof ResizeObserver !== "undefined") {
      const ro = new ResizeObserver(sync);
      ro.observe(el);
      return () => ro.disconnect();
    }
    window.addEventListener("resize", sync);
    return () => window.removeEventListener("resize", sync);
  }, []);

  useEffect(() => {
    if (!showHidden && tool === "show") setTool("move");
  }, [showHidden, tool]);

  useEffect(() => {
    if (!isFullscreen) return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prevOverflow;
    };
  }, [isFullscreen]);

  const shortcutsRef = useRef({ handleUndo, handleRedo, isFullscreen, hasPending: false });
  shortcutsRef.current = {
    handleUndo,
    handleRedo,
    isFullscreen,
    hasPending: pendingIds.length > 0,
  };

  useEffect(() => {
    const onKeyDown = (ev: KeyboardEvent) => {
      const target = ev.target as HTMLElement | null;
      const isInput =
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.isContentEditable);
      if (isInput) return;

      const key = ev.key.toLowerCase();
      if ((ev.ctrlKey || ev.metaKey) && !ev.altKey) {
        if (key === "z" && !ev.shiftKey) {
          ev.preventDefault();
          shortcutsRef.current.handleUndo();
          return;
        }
        if (key === "y" || (key === "z" && ev.shiftKey)) {
          ev.preventDefault();
          shortcutsRef.current.handleRedo();
          return;
        }
      }
      if (ev.key === "Escape") {
        if (shortcutsRef.current.hasPending) {
          setPendingIds([]);
        } else if (shortcutsRef.current.isFullscreen) {
          setIsFullscreen(false);
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const dagVals = useMemo(() => evalDagValues(dag), [dag]);
  const taintedMap = useMemo(() => computeTaintedMap(dag), [dag]);
  const allPrimitives = useMemo(
    () => buildPrimitivesFromDag(dag, dagVals, taintedMap),
    [dag, dagVals, taintedMap],
  );
  const displayedPrimitives = useMemo(
    () => (showHidden ? allPrimitives : allPrimitives.filter((p) => !p.hiddenPart)),
    [allPrimitives, showHidden],
  );

  const nodeById = useMemo(() => new Map(dag.map((n) => [n.id, n])), [dag]);
  const pointPrimitives = useMemo(
    () => displayedPrimitives.filter((p): p is GeoPointPrimitive => p.primitive === "point"),
    [displayedPrimitives],
  );
  const curvePrimitives = useMemo(
    () =>
      displayedPrimitives.filter(
        (p): p is GeoLinePrimitive | GeoCirclePrimitive | GeoArcPrimitive =>
          p.primitive === "line" || p.primitive === "circle" || p.primitive === "arc",
      ),
    [displayedPrimitives],
  );

  function commitDag(nextDag: DagNodeRecipe[], preserveHiddenSplits = false) {
    const finalDag = preserveHiddenSplits ? propagateHiddenSplit(dag, nextDag) : nextDag;
    setUndoStack((prev) => [...prev.slice(-49), cloneDag(dag)]);
    setRedoStack([]);
    setDag(finalDag);
  }

  function handleUndo() {
    if (undoStack.length === 0) return;
    const prev = undoStack[undoStack.length - 1];
    setUndoStack((s) => s.slice(0, -1));
    setRedoStack((s) => [...s, cloneDag(dag)]);
    setDag(prev);
    setPendingIds([]);
  }

  function handleRedo() {
    if (redoStack.length === 0) return;
    const next = redoStack[redoStack.length - 1];
    setRedoStack((s) => s.slice(0, -1));
    setUndoStack((s) => [...s, cloneDag(dag)]);
    setDag(next);
    setPendingIds([]);
  }

  function handleReset() {
    commitDag(cloneDag(state.view.dag));
    setPendingIds([]);
    setShowHidden(false);
  }

  function worldToScreen(wx: number, wy: number) {
    return {
      x: svgSize.w / 2 + (wx - cam.x) * cam.scale,
      y: svgSize.h / 2 - (wy - cam.y) * cam.scale,
    };
  }

  function screenToWorld(sx: number, sy: number) {
    return {
      x: cam.x + (sx - svgSize.w / 2) / cam.scale,
      y: cam.y - (sy - svgSize.h / 2) / cam.scale,
    };
  }

  function eventToScreen(e: ReactPointerEvent<SVGSVGElement> | ReactWheelEvent<SVGSVGElement>) {
    const r = svgRef.current?.getBoundingClientRect();
    return {
      sx: e.clientX - (r ? r.left : 0),
      sy: e.clientY - (r ? r.top : 0),
    };
  }

  function hitTestPoint(
    sx: number,
    sy: number,
    { maxPx = 12, onlyHidden = false, onlyVisible = false } = {},
  ): GeoPointPrimitive | null {
    let best: GeoPointPrimitive | null = null;
    let bestD = maxPx;
    for (const pt of pointPrimitives) {
      if (onlyHidden && !pt.hiddenPart) continue;
      if (onlyVisible && pt.hiddenPart) continue;
      const sp = worldToScreen(pt.x, pt.y);
      const d = Math.hypot(sp.x - sx, sp.y - sy);
      if (d < bestD) {
        bestD = d;
        best = pt;
      }
    }
    return best;
  }

  function hitTestCurvePiece(
    sx: number,
    sy: number,
    { maxPx = 10, onlyHidden = false, onlyVisible = false, onlyLineLike = false } = {},
  ): HitTarget | null {
    const wpt = screenToWorld(sx, sy);
    let best: HitTarget | null = null;
    let bestD = maxPx;
    for (const prim of curvePrimitives) {
      if (onlyHidden && !prim.hiddenPart) continue;
      if (onlyVisible && prim.hiddenPart) continue;
      if (onlyLineLike) {
        const nd = nodeById.get(prim.id);
        if (!nd || !LINE_LIKE_KINDS.has(nd.kind)) continue;
      }
      let dPx = Infinity;
      if (prim.primitive === "line") {
        const a = worldToScreen(prim.x1, prim.y1);
        const b = worldToScreen(prim.x2, prim.y2);
        dPx = distToSegment(sx, sy, a.x, a.y, b.x, b.y);
      } else if (prim.primitive === "circle") {
        const c = worldToScreen(prim.cx, prim.cy);
        dPx = Math.abs(Math.hypot(sx - c.x, sy - c.y) - prim.r * cam.scale);
      } else if (prim.primitive === "arc") {
        const c = worldToScreen(prim.cx, prim.cy);
        const radial = Math.abs(Math.hypot(sx - c.x, sy - c.y) - prim.r * cam.scale);
        if (radial < bestD && angleInArc(wpt.x, wpt.y, prim.cx, prim.cy, prim.startAngle, prim.sweepAngle)) {
          dPx = radial;
        }
      }
      if (dPx < bestD) {
        bestD = dPx;
        best = { id: prim.id, pieceKey: prim.pieceKey, hiddenPart: prim.hiddenPart, isPoint: false };
      }
    }
    return best;
  }

  function hitTestSector(sx: number, sy: number, { onlyHidden = false, onlyVisible = false } = {}): HitTarget | null {
    const wpt = screenToWorld(sx, sy);
    for (const prim of displayedPrimitives) {
      if (prim.primitive !== "sector") continue;
      if (onlyHidden && !prim.hiddenPart) continue;
      if (onlyVisible && prim.hiddenPart) continue;
      const sv = worldToScreen(prim.cx, prim.cy);
      const rPx = Math.max(22, prim.r * cam.scale);
      const d = Math.hypot(sx - sv.x, sy - sv.y);
      if (d <= rPx + 4 && angleInArc(wpt.x, wpt.y, prim.cx, prim.cy, prim.startAngle, prim.sweepAngle)) {
        return { id: prim.id, pieceKey: "whole", hiddenPart: prim.hiddenPart, isPoint: false };
      }
    }
    return null;
  }

  function hitTestAny(
    sx: number,
    sy: number,
    opts: { onlyHidden?: boolean; onlyVisible?: boolean; excludePoints?: boolean } = {},
  ): HitTarget | null {
    if (!opts.excludePoints) {
      const pt = hitTestPoint(sx, sy, { maxPx: 12, ...opts });
      if (pt) return { id: pt.id, pieceKey: "whole", hiddenPart: pt.hiddenPart, isPoint: true };
    }
    const curve = hitTestCurvePiece(sx, sy, { maxPx: 10, ...opts });
    if (curve) return curve;
    return hitTestSector(sx, sy, opts);
  }

  /**
   * Находит ближайшую точку пересечения двух кривых (отдаёт приоритет паре некрасных кривых,
   * чтобы можно было «очищать» красные точки пересечением двух некрасных фигур).
   */
  function findClosestIntersection(sx: number, sy: number, maxPx = 16): IntersectionCandidate | null {
    const activeCurveIds = Array.from(new Set(curvePrimitives.map((c) => c.id)));
    let bestClean: IntersectionCandidate | null = null;
    let bestAny: IntersectionCandidate | null = null;

    for (let i = 0; i < activeCurveIds.length; i++) {
      const id1 = activeCurveIds[i];
      const v1 = dagVals.get(id1);
      if (!v1) continue;
      for (let j = i + 1; j < activeCurveIds.length; j++) {
        const id2 = activeCurveIds[j];
        const v2 = dagVals.get(id2);
        if (!v2) continue;
        const pair = evalIntersectLive(v1, v2);
        const bothClean = !taintedMap.get(id1) && !taintedMap.get(id2);
        for (const branch of [0, 1] as const) {
          const pt = pair[branch];
          if (!pt) continue;
          const sp = worldToScreen(pt.x, pt.y);
          const dPx = Math.hypot(sp.x - sx, sp.y - sy);
          if (dPx < maxPx) {
            const cand: IntersectionCandidate = { id1, id2, branch, wx: pt.x, wy: pt.y, distPx: dPx };
            if (bothClean && (!bestClean || dPx < bestClean.distPx)) bestClean = cand;
            if (!bestAny || dPx < bestAny.distPx) bestAny = cand;
          }
        }
      }
    }
    return bestClean ?? bestAny;
  }

  function checkFreePointConflict(x: number, y: number, excludeId?: string): boolean {
    const minD = state.view.minFreeDist;
    for (const n of dag) {
      if (n.kind !== "free_point" || n.alwaysHidden || n.id === excludeId) continue;
      const d = Math.hypot(x - (n.params.x ?? 0), y - (n.params.y ?? 0));
      if (d < minD - 1e-9) return true;
    }
    return false;
  }

  function clampFreePointPosition(pointId: string, wx: number, wy: number): { x: number; y: number } | null {
    const minD = state.view.minFreeDist;
    let nx = wx;
    let ny = wy;
    let blocker: { x: number; y: number; d: number } | null = null;
    for (const n of dag) {
      if (n.kind !== "free_point" || n.alwaysHidden || n.id === pointId) continue;
      const ox = n.params.x ?? 0;
      const oy = n.params.y ?? 0;
      const d = Math.hypot(nx - ox, ny - oy);
      if (d < minD && (!blocker || d < blocker.d)) {
        blocker = { x: ox, y: oy, d };
      }
    }
    if (blocker) {
      const ux = blocker.d > EPS ? (nx - blocker.x) / blocker.d : 1;
      const uy = blocker.d > EPS ? (ny - blocker.y) / blocker.d : 0;
      nx = blocker.x + ux * (minD + 1e-3);
      ny = blocker.y + uy * (minD + 1e-3);
      if (checkFreePointConflict(nx, ny, pointId)) return null;
    }
    return { x: nx, y: ny };
  }

  /**
   * «Очищает» существующую красную точку, перепривязывая её к пересечению двух некрасных кривых.
   * Поддерево точки переносится в конец DAG (после id1 и id2), гарантируя ацикличность.
   */
  function purifyRedPoint(
    baseDag: DagNodeRecipe[],
    redPointId: string,
    id1: string,
    id2: string,
    branch: 0 | 1,
  ): DagNodeRecipe[] {
    const deps = getDependentsSet(baseDag, redPointId);
    if (deps.has(id1) || deps.has(id2)) return baseDag;
    const cloned = cloneDag(baseDag);
    for (const n of cloned) {
      if (n.id === redPointId) {
        n.kind = "intersect";
        n.parents = [id1, id2];
        n.params = { branch };
        n.color = COLOR_DEPENDENT_POINT;
        n.draggable = false;
      }
    }
    const kept = cloned.filter((n) => !deps.has(n.id));
    const moved = cloned.filter((n) => deps.has(n.id));
    return [...kept, ...moved];
  }

  /**
   * Выбирает точку в радиусе 12px ИЛИ авто-создаёт пересечение в радиусе 15px.
   * Если в точке клика стоит красная точка, но там пересекаются две некрасные фигуры — очищает её!
   */
  function pickOrAutoCreateIntersection(
    sx: number,
    sy: number,
    baseDag: DagNodeRecipe[],
  ): { pointId: string; nextDag: DagNodeRecipe[]; mutated: boolean } | null {
    const existing = hitTestPoint(sx, sy, { maxPx: 12 });
    if (existing) {
      if (existing.isRed) {
        const inter = findClosestIntersection(sx, sy, 12);
        if (inter && !taintedMap.get(inter.id1) && !taintedMap.get(inter.id2)) {
          const purified = purifyRedPoint(baseDag, existing.id, inter.id1, inter.id2, inter.branch);
          return { pointId: existing.id, nextDag: purified, mutated: true };
        }
      }
      return { pointId: existing.id, nextDag: baseDag, mutated: false };
    }

    const inter = findClosestIntersection(sx, sy, 15);
    if (!inter) return null;

    const lbl = nextPointLabel(baseDag);
    const usedIds = new Set(baseDag.map((n) => n.id));
    const oid = !usedIds.has(lbl) ? lbl : nextNodeId(baseDag, "I");
    const newNode: DagNodeRecipe = {
      id: oid,
      kind: "intersect",
      parents: [inter.id1, inter.id2],
      params: { branch: inter.branch },
      color: COLOR_DEPENDENT_POINT,
      strokeWidth: 1.9,
      visible: true,
      alwaysHidden: false,
      hiddenPieces: [],
      label: lbl,
      owner: "player",
      draggable: false,
      deletable: true,
    };
    return {
      pointId: oid,
      nextDag: [...cloneDag(baseDag), newNode],
      mutated: true,
    };
  }

  function selectTool(next: ToolId) {
    setTool(next);
    setPendingIds([]);
    setHoveredInter(null);
  }

  function handlePointerDown(e: ReactPointerEvent<SVGSVGElement>) {
    if (e.button !== 0) return;
    const { sx, sy } = eventToScreen(e);
    const wpt = screenToWorld(sx, sy);

    if (tool === "move") {
      const hitPt = hitTestPoint(sx, sy, { maxPx: 13 });
      if (hitPt) {
        if (hitPt.draggable && canAct) {
          setDragState({
            pointId: hitPt.id,
            snapshotBefore: cloneDag(dag),
            moved: false,
          });
          e.currentTarget.setPointerCapture(e.pointerId);
        }
        return;
      }
      setPanState({ startSx: sx, startSy: sy, camX: cam.x, camY: cam.y });
      e.currentTarget.setPointerCapture(e.pointerId);
      return;
    }

    if (!canAct) return;

    if (tool === "free_point") {
      if (checkFreePointConflict(wpt.x, wpt.y)) return;
      const lbl = nextPointLabel(dag);
      const usedIds = new Set(dag.map((n) => n.id));
      const oid = !usedIds.has(lbl) ? lbl : nextNodeId(dag, "P");
      commitDag(
        [
          ...cloneDag(dag),
          {
            id: oid,
            kind: "free_point",
            parents: [],
            params: { x: wpt.x, y: wpt.y },
            color: COLOR_PLAYER_INDEPENDENT_POINT,
            strokeWidth: 1.9,
            visible: true,
            alwaysHidden: false,
            hiddenPieces: [],
            label: lbl,
            owner: "player",
            draggable: true,
            deletable: true,
          },
        ],
        true,
      );
      return;
    }

    if (tool === "point_on_object") {
      const hit = hitTestCurvePiece(sx, sy, { maxPx: 12 });
      if (!hit) return;
      const cval = dagVals.get(hit.id);
      if (!cval || cval.t === "pt" || cval.t === "ang") return;
      const param = projectParamLive(cval, wpt.x, wpt.y);
      const lbl = nextPointLabel(dag);
      const usedIds = new Set(dag.map((n) => n.id));
      const oid = !usedIds.has(lbl) ? lbl : nextNodeId(dag, "D");
      commitDag(
        [
          ...cloneDag(dag),
          {
            id: oid,
            kind: "point_on_object",
            parents: [hit.id],
            params: { param },
            color: COLOR_PLAYER_INDEPENDENT_POINT,
            strokeWidth: 1.9,
            visible: true,
            alwaysHidden: false,
            hiddenPieces: [],
            label: lbl,
            owner: "player",
            draggable: true,
            deletable: true,
          },
        ],
        true,
      );
      return;
    }

    if (tool === "intersect") {
      const inter = findClosestIntersection(sx, sy, 20);
      if (!inter) return;
      const sp = worldToScreen(inter.wx, inter.wy);
      const existing = hitTestPoint(sp.x, sp.y, { maxPx: 8 });
      if (existing) {
        // Если в этом месте уже стоит красная точка, а пересекаются две некрасные фигуры -> очищаем её!
        if (existing.isRed && !taintedMap.get(inter.id1) && !taintedMap.get(inter.id2)) {
          commitDag(purifyRedPoint(dag, existing.id, inter.id1, inter.id2, inter.branch));
        }
        return;
      }
      const lbl = nextPointLabel(dag);
      const usedIds = new Set(dag.map((n) => n.id));
      const oid = !usedIds.has(lbl) ? lbl : nextNodeId(dag, "I");
      commitDag(
        [
          ...cloneDag(dag),
          {
            id: oid,
            kind: "intersect",
            parents: [inter.id1, inter.id2],
            params: { branch: inter.branch },
            color: COLOR_DEPENDENT_POINT,
            strokeWidth: 1.9,
            visible: true,
            alwaysHidden: false,
            hiddenPieces: [],
            label: lbl,
            owner: "player",
            draggable: false,
            deletable: true,
          },
        ],
        true,
      );
      return;
    }

    // Инструменты на 2 точки (базовые + сложные)
    if (
      tool === "line_2p" ||
      tool === "segment_2p" ||
      tool === "ray_2p" ||
      tool === "circle_cp" ||
      tool === "midpoint" ||
      tool === "perp_bisector"
    ) {
      const picked = pickOrAutoCreateIntersection(sx, sy, dag);
      if (!picked) return;
      if (pendingIds.length === 0) {
        if (picked.mutated) commitDag(picked.nextDag, true);
        setPendingIds([picked.pointId]);
      } else {
        const firstId = pendingIds[0];
        setPendingIds([]);
        if (firstId === picked.pointId) return;

        if (tool === "midpoint") {
          const lbl = nextPointLabel(picked.nextDag);
          const usedIds = new Set(picked.nextDag.map((n) => n.id));
          const oid = !usedIds.has(lbl) ? lbl : nextNodeId(picked.nextDag, "M");
          commitDag(
            [
              ...cloneDag(picked.nextDag),
              {
                id: oid,
                kind: "midpoint",
                parents: [firstId, picked.pointId],
                params: {},
                color: COLOR_RED_TAINTED,
                strokeWidth: 1.9,
                visible: true,
                alwaysHidden: false,
                hiddenPieces: [],
                label: lbl,
                owner: "player",
                draggable: false,
                deletable: true,
              },
            ],
            true,
          );
          return;
        }

        const prefixMap: Record<string, string> = {
          line_2p: "L",
          segment_2p: "S",
          ray_2p: "R",
          circle_cp: "C",
          perp_bisector: "PB",
        };
        const oid = nextNodeId(picked.nextDag, prefixMap[tool]);
        commitDag(
          [
            ...cloneDag(picked.nextDag),
            {
              id: oid,
              kind: tool,
              parents: [firstId, picked.pointId],
              params: {},
              color: tool === "perp_bisector" ? COLOR_RED_TAINTED : DEFAULT_CURVE_COLOR,
              strokeWidth: tool === "segment_2p" ? 2.0 : 1.9,
              visible: true,
              alwaysHidden: false,
              hiddenPieces: [],
              label: "",
              owner: "player",
              draggable: false,
              deletable: true,
            },
          ],
          picked.mutated,
        );
      }
      return;
    }

    // Перпендикуляр и параллельная прямая (точка + прямая/луч/отрезок в ЛЮБОМ порядке)
    if (tool === "perp_line" || tool === "parallel_line") {
      if (pendingIds.length === 0) {
        const pickedPt = pickOrAutoCreateIntersection(sx, sy, dag);
        if (pickedPt) {
          if (pickedPt.mutated) commitDag(pickedPt.nextDag, true);
          setPendingIds([pickedPt.pointId]);
          return;
        }
        const hitLine = hitTestCurvePiece(sx, sy, { maxPx: 12, onlyLineLike: true });
        if (hitLine) setPendingIds([hitLine.id]);
        return;
      }

      const firstId = pendingIds[0];
      const firstNode = nodeById.get(firstId);
      if (!firstNode) {
        setPendingIds([]);
        return;
      }

      if (POINT_KINDS.has(firstNode.kind)) {
        const hitLine = hitTestCurvePiece(sx, sy, { maxPx: 12, onlyLineLike: true });
        if (!hitLine) return;
        setPendingIds([]);
        const oid = nextNodeId(dag, tool === "perp_line" ? "PL" : "PR");
        commitDag([
          ...cloneDag(dag),
          {
            id: oid,
            kind: tool,
            parents: [firstId, hitLine.id],
            params: {},
            color: COLOR_RED_TAINTED,
            strokeWidth: 1.9,
            visible: true,
            alwaysHidden: false,
            hiddenPieces: [],
            label: "",
            owner: "player",
            draggable: false,
            deletable: true,
          },
        ]);
      } else {
        const pickedPt = pickOrAutoCreateIntersection(sx, sy, dag);
        if (!pickedPt) return;
        setPendingIds([]);
        const oid = nextNodeId(pickedPt.nextDag, tool === "perp_line" ? "PL" : "PR");
        commitDag(
          [
            ...cloneDag(pickedPt.nextDag),
            {
              id: oid,
              kind: tool,
              parents: [pickedPt.pointId, firstId],
              params: {},
              color: COLOR_RED_TAINTED,
              strokeWidth: 1.9,
              visible: true,
              alwaysHidden: false,
              hiddenPieces: [],
              label: "",
              owner: "player",
              draggable: false,
              deletable: true,
            },
          ],
          pickedPt.mutated,
        );
      }
      return;
    }

    // Инструменты на 3 точки (циркуль, угол, биссектриса, описанная, вписанная)
    if (
      tool === "circle_cr" ||
      tool === "angle_3p" ||
      tool === "angle_bisector" ||
      tool === "circumcircle" ||
      tool === "incircle"
    ) {
      const picked = pickOrAutoCreateIntersection(sx, sy, dag);
      if (!picked) return;
      const nextIds = [...pendingIds, picked.pointId];
      if (nextIds.length < 3) {
        if (picked.mutated) commitDag(picked.nextDag, true);
        setPendingIds(nextIds);
      } else {
        setPendingIds([]);
        if (tool === "circle_cr" && nextIds[1] === nextIds[2]) return;
        if (tool !== "circle_cr" && new Set(nextIds).size < 3) return;
        const prefixMap: Record<string, string> = {
          circle_cr: "C",
          angle_3p: "A",
          angle_bisector: "AB",
          circumcircle: "CC",
          incircle: "IC",
        };
        const oid = nextNodeId(picked.nextDag, prefixMap[tool]);
        const isHelper = HELPER_MACRO_KINDS.has(tool);
        commitDag(
          [
            ...cloneDag(picked.nextDag),
            {
              id: oid,
              kind: tool,
              parents: nextIds,
              params: {},
              color: isHelper
                ? COLOR_RED_TAINTED
                : tool === "angle_3p"
                  ? DEFAULT_ANGLE_COLOR
                  : DEFAULT_CURVE_COLOR,
              strokeWidth: 1.9,
              visible: true,
              alwaysHidden: false,
              hiddenPieces: [],
              label: "",
              owner: "player",
              draggable: false,
              deletable: true,
            },
          ],
          picked.mutated,
        );
      }
      return;
    }

    if (tool === "polygon") {
      const picked = pickOrAutoCreateIntersection(sx, sy, dag);
      if (!picked) return;
      if (pendingIds.length >= 3 && picked.pointId === pendingIds[0]) {
        const nextDag = cloneDag(picked.nextDag);
        for (let i = 0; i < pendingIds.length; i++) {
          const a = pendingIds[i];
          const b = pendingIds[(i + 1) % pendingIds.length];
          const sid = nextNodeId(nextDag, "S");
          nextDag.push({
            id: sid,
            kind: "segment_2p",
            parents: [a, b],
            params: {},
            color: DEFAULT_CURVE_COLOR,
            strokeWidth: 2.0,
            visible: true,
            alwaysHidden: false,
            hiddenPieces: [],
            label: "",
            owner: "player",
            draggable: false,
            deletable: true,
          });
        }
        setPendingIds([]);
        commitDag(nextDag, picked.mutated);
        return;
      }
      if (pendingIds.includes(picked.pointId)) return;
      if (picked.mutated) commitDag(picked.nextDag, true);
      setPendingIds([...pendingIds, picked.pointId]);
      return;
    }

    // Покраска ТОЛЬКО фигур (НЕ точек и НЕ красных вспомогательных объектов)
    if (tool === "color") {
      const hit = hitTestAny(sx, sy, { excludePoints: true });
      if (!hit) return;
      if (taintedMap.get(hit.id)) return;
      const hex = PAINT_PALETTE.find((p) => p.name === paintColor)?.hex ?? "#1565C0";
      const nextDag = cloneDag(dag);
      const target = nextDag.find((n) => n.id === hit.id);
      if (!target || target.alwaysHidden || POINT_KINDS.has(target.kind)) return;
      target.color = hex;
      commitDag(nextDag);
      return;
    }

    // Единое скрытие (исправленное: если скрыты все участки -> visible=false целиком)
    if (tool === "hide") {
      const hit = hitTestAny(sx, sy, { onlyVisible: true });
      if (!hit) return;
      const nextDag = cloneDag(dag);
      const target = nextDag.find((n) => n.id === hit.id);
      if (!target || target.alwaysHidden) return;
      if (hit.isPoint || hit.pieceKey === "whole") {
        target.visible = false;
        target.hiddenPieces = [];
      } else {
        const canon = canonicalPieceKey(hit.pieceKey);
        if (!target.hiddenPieces.includes(canon)) target.hiddenPieces.push(canon);
        const allKeys = new Set(
          allPrimitives
            .filter((p) => p.id === target.id && p.pieceKey !== "whole")
            .map((p) => canonicalPieceKey(p.pieceKey)),
        );
        const hiddenKeys = new Set(target.hiddenPieces.map(canonicalPieceKey));
        if (allKeys.size > 0 && Array.from(allKeys).every((k) => hiddenKeys.has(k))) {
          target.visible = false;
          target.hiddenPieces = [];
        }
      }
      commitDag(nextDag);
      return;
    }

    if (tool === "show") {
      const hit = hitTestAny(sx, sy, { onlyHidden: true });
      if (!hit) return;
      const nextDag = cloneDag(dag);
      const target = nextDag.find((n) => n.id === hit.id);
      if (!target || target.alwaysHidden) return;
      if (!target.visible) {
        target.visible = true;
        if (!hit.isPoint && hit.pieceKey !== "whole") {
          const canon = canonicalPieceKey(hit.pieceKey);
          const allCurveKeys = allPrimitives
            .filter((p) => p.id === target.id && p.pieceKey !== "whole")
            .map((p) => canonicalPieceKey(p.pieceKey));
          target.hiddenPieces = allCurveKeys.filter((k) => k !== canon);
        } else {
          target.hiddenPieces = [];
        }
      } else if (hit.pieceKey !== "whole") {
        const canon = canonicalPieceKey(hit.pieceKey);
        target.hiddenPieces = target.hiddenPieces.filter((k) => canonicalPieceKey(k) !== canon);
      } else {
        target.hiddenPieces = [];
      }
      commitDag(nextDag);
      return;
    }

    if (tool === "delete") {
      const hit = hitTestAny(sx, sy);
      if (!hit) return;
      const toRemove = getDependentsSet(dag, hit.id);
      for (const remId of toRemove) {
        const n = nodeById.get(remId);
        if (n && !n.deletable) return;
      }
      const nextDag = cloneDag(dag)
        .filter((n) => !toRemove.has(n.id))
        .map((n) => ({
          ...n,
          hiddenPieces: n.hiddenPieces.filter(
            (pk) => !pk.split(":").slice(1).some((tok) => toRemove.has(tok)),
          ),
        }));
      commitDag(nextDag);
    }
  }

  function handlePointerMove(e: ReactPointerEvent<SVGSVGElement>) {
    const { sx, sy } = eventToScreen(e);
    const wpt = screenToWorld(sx, sy);

    if (dragState) {
      const node = nodeById.get(dragState.pointId);
      if (!node) return;
      if (node.kind === "free_point") {
        const clamped = clampFreePointPosition(node.id, wpt.x, wpt.y);
        if (!clamped) return;
        setDag((prev) =>
          prev.map((n) =>
            n.id === node.id
              ? { ...n, params: { ...n.params, x: clamped.x, y: clamped.y } }
              : n,
          ),
        );
        if (!dragState.moved) setDragState({ ...dragState, moved: true });
      } else if (node.kind === "point_on_object") {
        const curveVal = dagVals.get(node.parents[0]);
        if (!curveVal || curveVal.t === "pt" || curveVal.t === "ang") return;
        const newParam = projectParamLive(curveVal, wpt.x, wpt.y);
        setDag((prev) =>
          prev.map((n) =>
            n.id === node.id
              ? { ...n, params: { ...n.params, param: newParam } }
              : n,
          ),
        );
        if (!dragState.moved) setDragState({ ...dragState, moved: true });
      }
      return;
    }

    if (panState) {
      const dx = sx - panState.startSx;
      const dy = sy - panState.startSy;
      setCam((prev) => ({
        ...prev,
        x: panState.camX - dx / prev.scale,
        y: panState.camY + dy / prev.scale,
      }));
      return;
    }

    if (tool === "intersect") {
      setHoveredTarget(null);
      setHoveredInter(findClosestIntersection(sx, sy, 20));
      return;
    }

    if (POINT_PICKING_TOOLS.has(tool)) {
      const existing = hitTestPoint(sx, sy, { maxPx: 12 });
      if (existing) {
        setHoveredInter(null);
        setHoveredTarget({ id: existing.id, pieceKey: "whole", hiddenPart: existing.hiddenPart, isPoint: true });
      } else {
        setHoveredTarget(null);
        setHoveredInter(findClosestIntersection(sx, sy, 15));
      }
      return;
    }

    if (POINT_AND_LINE_TOOLS.has(tool)) {
      const existing = hitTestPoint(sx, sy, { maxPx: 12 });
      if (existing) {
        setHoveredInter(null);
        setHoveredTarget({ id: existing.id, pieceKey: "whole", hiddenPart: existing.hiddenPart, isPoint: true });
      } else {
        const lineHit = hitTestCurvePiece(sx, sy, { maxPx: 11, onlyLineLike: true });
        if (lineHit) {
          setHoveredInter(null);
          setHoveredTarget(lineHit);
        } else {
          setHoveredTarget(null);
          setHoveredInter(findClosestIntersection(sx, sy, 15));
        }
      }
      return;
    }

    setHoveredInter(null);
    if (tool === "color") {
      const hit = hitTestAny(sx, sy, { excludePoints: true });
      setHoveredTarget(hit && !taintedMap.get(hit.id) ? hit : null);
    } else if (tool === "hide") {
      setHoveredTarget(hitTestAny(sx, sy, { onlyVisible: true }));
    } else if (tool === "show") {
      setHoveredTarget(hitTestAny(sx, sy, { onlyHidden: true }));
    } else {
      setHoveredTarget(hitTestAny(sx, sy));
    }
  }

  function handlePointerUp() {
    if (dragState) {
      if (dragState.moved) {
        setUndoStack((prev) => [...prev.slice(-49), dragState.snapshotBefore]);
        setRedoStack([]);
      }
      setDragState(null);
      return;
    }
    if (panState) setPanState(null);
  }

  function handleWheel(e: ReactWheelEvent<SVGSVGElement>) {
    e.preventDefault();
    const { sx, sy } = eventToScreen(e);
    const before = screenToWorld(sx, sy);
    const factor = e.deltaY < 0 ? 1.12 : 1 / 1.12;
    const nextScale = Math.max(16, Math.min(260, cam.scale * factor));
    const afterX = cam.x + (sx - svgSize.w / 2) / nextScale;
    const afterY = cam.y - (sy - svgSize.h / 2) / nextScale;
    setCam({
      scale: nextScale,
      x: cam.x + (before.x - afterX),
      y: cam.y + (before.y - afterY),
    });
  }

  const dangerSet = new Set<string>();
  if (tool === "delete" && hoveredTarget) {
    const deps = getDependentsSet(dag, hoveredTarget.id);
    const allDeletable = Array.from(deps).every((id) => nodeById.get(id)?.deletable !== false);
    if (allDeletable) {
      for (const id of deps) dangerSet.add(id);
    }
  }

  // Однородная сетка БЕЗ осей и БЕЗ координат
  const minW = screenToWorld(0, svgSize.h);
  const maxW = screenToWorld(svgSize.w, 0);
  const rawStep = 54 / cam.scale;
  const pow10 = Math.pow(10, Math.floor(Math.log10(Math.max(rawStep, 1e-4))));
  const norm = rawStep / pow10;
  const gridStep = norm < 2 ? pow10 : norm < 5 ? 2 * pow10 : 5 * pow10;

  const gridX: number[] = [];
  const gridY: number[] = [];
  if (showGrid) {
    const sx0 = Math.floor(minW.x / gridStep) * gridStep;
    for (let x = sx0; x <= maxW.x + gridStep; x += gridStep) gridX.push(x);
    const sy0 = Math.floor(minW.y / gridStep) * gridStep;
    for (let y = sy0; y <= maxW.y + gridStep; y += gridStep) gridY.push(y);
  }

  const pointPosMap = new Map<string, { sx: number; sy: number }>();
  for (const pt of pointPrimitives) {
    const sp = worldToScreen(pt.x, pt.y);
    pointPosMap.set(pt.id, { sx: sp.x, sy: sp.y });
  }

  const activePaintHex =
    PAINT_PALETTE.find((p) => p.name === paintColor)?.hex ?? "#1565C0";

  function isPieceHovered(id: string, pieceKey: string): boolean {
    if (!hoveredTarget) return false;
    if (tool === "hide" || tool === "show") {
      return hoveredTarget.id === id && hoveredTarget.pieceKey === pieceKey;
    }
    return hoveredTarget.id === id;
  }

  const svgCursorClass =
    dragState || panState
      ? "cursor-grabbing"
      : tool === "move"
        ? hoveredTarget?.isPoint && pointPrimitives.find((p) => p.id === hoveredTarget.id)?.draggable
          ? "cursor-grab"
          : "cursor-default"
        : tool === "hide" || tool === "show" || tool === "delete" || tool === "color"
          ? "cursor-pointer"
          : "";

  const toolGroups: { title: string; isHelper?: boolean; items: [ToolId, string][] }[] = [
    {
      title: "Основные",
      items: [
        ["move", "Перемещать"],
        ["free_point", "Точка"],
        ["point_on_object", "Точка на объекте"],
        ["intersect", "Пересечение"],
      ],
    },
    {
      title: "Прямые",
      items: [
        ["line_2p", "Прямая"],
        ["segment_2p", "Отрезок"],
        ["ray_2p", "Луч"],
        ["polygon", "Многоугольник"],
      ],
    },
    {
      title: "Окружности и углы",
      items: [
        ["circle_cp", "Окружность (ц., точка)"],
        ["circle_cr", "Циркуль (ц., R=AB)"],
        ["angle_3p", "Угол"],
      ],
    },
    {
      title: "Вспомогательные (не в зачёт)",
      isHelper: true,
      items: [
        ["midpoint", "Середина"],
        ["perp_bisector", "Серед. перпендикуляр"],
        ["perp_line", "Перпендикуляр"],
        ["parallel_line", "Параллельная"],
        ["angle_bisector", "Биссектриса угла"],
        ["circumcircle", "Описанная окр."],
        ["incircle", "Вписанная окр."],
      ],
    },
    {
      title: "Оформление",
      items: [
        ["color", "Цвет фигур"],
        ["hide", "Скрыть"],
        ...(showHidden ? ([["show", "Открыть"]] as [ToolId, string][]) : []),
        ["delete", "Удалить"],
      ],
    },
  ];

  return (
    <figure className={`ggb-root ${isFullscreen ? "is-fullscreen" : ""}`} aria-label="Полотно динамической геометрии">
      <div className="ggb-topbar">
        <button
          type="button"
          className="ggb-top-btn"
          disabled={!canAct || undoStack.length === 0}
          onClick={handleUndo}
          title="Отменить (Ctrl+Z)"
        >
          ↶ Отмена
        </button>
        <button
          type="button"
          className="ggb-top-btn"
          disabled={!canAct || redoStack.length === 0}
          onClick={handleRedo}
          title="Повторить (Ctrl+Y / Ctrl+Shift+Z)"
        >
          ↷ Повтор
        </button>
        <button
          type="button"
          className="ggb-top-btn"
          disabled={!canAct}
          onClick={handleReset}
        >
          Сбросить
        </button>

        <span className="ggb-top-sep" />

        <button
          type="button"
          className={`ggb-top-btn ${showHidden ? "is-active" : ""}`}
          onClick={() => setShowHidden((v) => !v)}
        >
          {showHidden ? "Невидимый режим: ВКЛ" : "Невидимый режим"}
        </button>

        <button
          type="button"
          className={`ggb-top-btn ${showGrid ? "is-active" : ""}`}
          onClick={() => setShowGrid((v) => !v)}
        >
          Сетка
        </button>

        <button
          type="button"
          className="ggb-top-btn"
          onClick={() =>
            setCam({
              x: (initVp.xmin + initVp.xmax) / 2,
              y: (initVp.ymin + initVp.ymax) / 2,
              scale: 56,
            })
          }
        >
          1:1
        </button>

        <button
          type="button"
          className={`ggb-top-btn ${isFullscreen ? "is-active" : ""}`}
          onClick={() => setIsFullscreen((v) => !v)}
          title={isFullscreen ? "Выйти из полноэкранного режима (Esc)" : "Открыть геометрический редактор на весь экран"}
        >
          {isFullscreen ? "✕ Выйти (Esc)" : "⛶ На весь экран"}
        </button>

        <span className="ggb-top-spacer" />

        <button
          type="button"
          className="ggb-top-btn is-primary"
          disabled={!canAct}
          onClick={() => onCommand(compilePlayerDagToAnswer(dag, dagVals))}
        >
          Проверить построение
        </button>
      </div>

      <div className="ggb-workspace">
        <aside className="ggb-sidebar" role="toolbar" aria-label="Инструменты">
          {toolGroups.map((group) => (
            <div className="ggb-group" key={group.title}>
              <div className={`ggb-group-title ${group.isHelper ? "is-helper" : ""}`}>
                {group.title}
              </div>
              {group.items.map(([id, label]) => (
                <div key={id}>
                  <button
                    type="button"
                    className={[
                      "ggb-tool-btn",
                      tool === id ? "is-active" : "",
                      group.isHelper ? "is-helper" : "",
                      id === "delete" ? "is-danger" : "",
                      id === "show" ? "is-reveal" : "",
                    ]
                      .filter(Boolean)
                      .join(" ")}
                    disabled={id !== "move" && !canAct}
                    onClick={() => selectTool(id)}
                  >
                    <span className="ggb-tool-icon" aria-hidden="true">
                      <ToolIcon tool={id} activeColorHex={activePaintHex} />
                    </span>
                    <span className="ggb-tool-label">{label}</span>
                  </button>
                  {id === "color" && (
                    <div className="ggb-palette" aria-label="Выбор цвета фигур">
                      {PAINT_PALETTE.map((sw) => (
                        <button
                          key={sw.name}
                          type="button"
                          className={`ggb-color-dot ${paintColor === sw.name && tool === "color" ? "is-active" : ""}`}
                          style={{ backgroundColor: sw.hex }}
                          title={sw.title}
                          disabled={!canAct}
                          onClick={() => {
                            setPaintColor(sw.name);
                            selectTool("color");
                          }}
                        />
                      ))}
                    </div>
                  )}
                </div>
              ))}
            </div>
          ))}
        </aside>

        <div className="ggb-canvas-wrap">
          <svg
            ref={svgRef}
            className={`ggb-svg ${svgCursorClass}`}
            viewBox={`0 0 ${svgSize.w} ${svgSize.h}`}
            onPointerDown={handlePointerDown}
            onPointerMove={handlePointerMove}
            onPointerUp={handlePointerUp}
            onWheel={handleWheel}
          >
            {/* Однородная сетка БЕЗ осей и БЕЗ чисел */}
            {showGrid && (
              <g pointerEvents="none">
                {gridX.map((x, idx) => {
                  const sx = worldToScreen(x, 0).x;
                  return (
                    <line key={`gx-${idx}`} x1={sx} y1={0} x2={sx} y2={svgSize.h} stroke="#ececec" strokeWidth={1} />
                  );
                })}
                {gridY.map((y, idx) => {
                  const sy = worldToScreen(0, y).y;
                  return (
                    <line key={`gy-${idx}`} x1={0} y1={sy} x2={svgSize.w} y2={sy} stroke="#ececec" strokeWidth={1} />
                  );
                })}
              </g>
            )}

            {/* Фигуры */}
            <g>
              {displayedPrimitives.map((prim, idx) => {
                if (prim.primitive === "point" || prim.primitive === "text") return null;
                const isDanger = dangerSet.has(prim.id);
                const isHov = isPieceHovered(prim.id, prim.pieceKey);
                const isPendCurve = pendingIds.includes(prim.id);
                const isHideHov = tool === "hide" && isHov && !prim.hiddenPart;
                const isShowHov = tool === "show" && isHov && prim.hiddenPart;
                const isColorHov = tool === "color" && isHov && !prim.isRed;

                const highlightColor = isDanger
                  ? "#D32F2F"
                  : isShowHov
                    ? "#2E7D32"
                    : isHideHov
                      ? "#6557D2"
                      : isColorHov
                        ? activePaintHex
                        : isPendCurve
                          ? "#1565C0"
                          : null;

                if (prim.primitive === "line") {
                  const a = worldToScreen(prim.x1, prim.y1);
                  const b = worldToScreen(prim.x2, prim.y2);
                  return (
                    <g key={`l-${prim.id}-${prim.pieceKey}-${idx}`}>
                      {(isHov || isDanger || isPendCurve) && (
                        <line
                          x1={a.x} y1={a.y} x2={b.x} y2={b.y}
                          stroke={highlightColor ?? "#1565C0"}
                          strokeWidth={prim.strokeWidth + 5}
                          strokeLinecap="round"
                          opacity={0.22}
                        />
                      )}
                      <line
                        x1={a.x} y1={a.y} x2={b.x} y2={b.y}
                        stroke={highlightColor ?? prim.stroke}
                        strokeWidth={prim.strokeWidth}
                        strokeDasharray={prim.dashed ? "6 4" : undefined}
                        strokeLinecap="round"
                        opacity={prim.opacity}
                      />
                    </g>
                  );
                }

                if (prim.primitive === "circle") {
                  const c = worldToScreen(prim.cx, prim.cy);
                  const rPx = prim.r * cam.scale;
                  return (
                    <g key={`c-${prim.id}-${prim.pieceKey}-${idx}`}>
                      {(isHov || isDanger) && (
                        <circle
                          cx={c.x} cy={c.y} r={rPx}
                          fill="none"
                          stroke={highlightColor ?? "#1565C0"}
                          strokeWidth={prim.strokeWidth + 5}
                          opacity={0.22}
                        />
                      )}
                      <circle
                        cx={c.x} cy={c.y} r={rPx}
                        fill={prim.fill}
                        stroke={highlightColor ?? prim.stroke}
                        strokeWidth={prim.strokeWidth}
                        strokeDasharray={prim.dashed ? "6 4" : undefined}
                        opacity={prim.opacity}
                      />
                    </g>
                  );
                }

                if (prim.primitive === "arc") {
                  const a1 = prim.startAngle;
                  const a2 = prim.startAngle + prim.sweepAngle;
                  const p1 = worldToScreen(prim.cx + prim.r * Math.cos(a1), prim.cy + prim.r * Math.sin(a1));
                  const p2 = worldToScreen(prim.cx + prim.r * Math.cos(a2), prim.cy + prim.r * Math.sin(a2));
                  const rPx = prim.r * cam.scale;
                  const largeArc = prim.sweepAngle > Math.PI ? 1 : 0;
                  const d = `M ${p1.x} ${p1.y} A ${rPx} ${rPx} 0 ${largeArc} 0 ${p2.x} ${p2.y}`;
                  return (
                    <g key={`a-${prim.id}-${prim.pieceKey}-${idx}`}>
                      {(isHov || isDanger) && (
                        <path
                          d={d} fill="none"
                          stroke={highlightColor ?? "#1565C0"}
                          strokeWidth={prim.strokeWidth + 5}
                          strokeLinecap="round"
                          opacity={0.22}
                        />
                      )}
                      <path
                        d={d} fill="none"
                        stroke={highlightColor ?? prim.stroke}
                        strokeWidth={prim.strokeWidth}
                        strokeDasharray={prim.dashed ? "6 4" : undefined}
                        strokeLinecap="round"
                        opacity={prim.opacity}
                      />
                    </g>
                  );
                }

                if (prim.primitive === "sector") {
                  const sv = worldToScreen(prim.cx, prim.cy);
                  const rPx = Math.max(22, prim.r * cam.scale);
                  const a1 = prim.startAngle;
                  const a2 = prim.startAngle + prim.sweepAngle;
                  const p1x = sv.x + rPx * Math.cos(a1);
                  const p1y = sv.y - rPx * Math.sin(a1);
                  const p2x = sv.x + rPx * Math.cos(a2);
                  const p2y = sv.y - rPx * Math.sin(a2);
                  const largeArc = prim.sweepAngle > Math.PI ? 1 : 0;
                  const d = `M ${sv.x} ${sv.y} L ${p1x} ${p1y} A ${rPx} ${rPx} 0 ${largeArc} 0 ${p2x} ${p2y} Z`;
                  return (
                    <path
                      key={`s-${prim.id}-${idx}`}
                      d={d}
                      fill={highlightColor ?? prim.fill}
                      fillOpacity={prim.opacity}
                      stroke={highlightColor ?? prim.stroke}
                      strokeWidth={1.4}
                    />
                  );
                }

                return null;
              })}
            </g>

            {/* Превью незамкнутого многоугольника */}
            {tool === "polygon" && pendingIds.length > 1 && (
              <g pointerEvents="none">
                {pendingIds.slice(0, -1).map((pid, i) => {
                  const a = pointPosMap.get(pid);
                  const b = pointPosMap.get(pendingIds[i + 1]);
                  if (!a || !b) return null;
                  return (
                    <line
                      key={`prev-${i}`}
                      x1={a.sx} y1={a.sy} x2={b.sx} y2={b.sy}
                      stroke="#1565C0" strokeWidth={1.6} strokeDasharray="4 3"
                    />
                  );
                })}
              </g>
            )}

            {/* Подсветка области пересечения при наведении */}
            {hoveredInter && (tool === "intersect" || POINT_PICKING_TOOLS.has(tool) || POINT_AND_LINE_TOOLS.has(tool)) && (() => {
              const sp = worldToScreen(hoveredInter.wx, hoveredInter.wy);
              return (
                <g pointerEvents="none">
                  <circle cx={sp.x} cy={sp.y} r={9} fill="rgba(21, 101, 192, 0.16)" stroke="#1565C0" strokeWidth={1.4} />
                  <circle cx={sp.x} cy={sp.y} r={3.5} fill="#000000" stroke="#000000" strokeWidth={0.9} />
                </g>
              );
            })()}

            {/* Точки (без белого ободка; цвета фиксированы по правилам) */}
            <g>
              {pointPrimitives.map((pt) => {
                const pos = pointPosMap.get(pt.id);
                if (!pos) return null;
                const isDanger = dangerSet.has(pt.id);
                const isHov = hoveredTarget?.id === pt.id;
                const isPend = pendingIds.includes(pt.id);
                const isShowHov = tool === "show" && isHov && pt.hiddenPart;
                const fill = isDanger
                  ? "#D32F2F"
                  : isShowHov
                    ? "#2E7D32"
                    : pt.fill;

                return (
                  <g key={`pt-${pt.id}`}>
                    {(isHov || isPend || isDanger) && (
                      <circle
                        cx={pos.sx} cy={pos.sy} r={pt.r + 5}
                        fill={
                          isDanger
                            ? "rgba(211, 47, 47, 0.2)"
                            : isShowHov
                              ? "rgba(46, 125, 50, 0.2)"
                              : "rgba(21, 101, 192, 0.2)"
                        }
                      />
                    )}
                    <circle
                      cx={pos.sx} cy={pos.sy} r={pt.r}
                      fill={fill}
                      stroke="#000000"
                      strokeWidth={1}
                      opacity={pt.opacity}
                    />
                  </g>
                );
              })}
            </g>

            {/* Подписи точек (экранные пиксели +8, -8, тонкий курсив GeoGebra) */}
            <g pointerEvents="none">
              {displayedPrimitives.map((prim, idx) => {
                if (prim.primitive !== "text") return null;
                let tx: number;
                let ty: number;
                if (prim.anchorId && pointPosMap.has(prim.anchorId)) {
                  const p = pointPosMap.get(prim.anchorId)!;
                  tx = p.sx + 8;
                  ty = p.sy - 8;
                } else {
                  const sp = worldToScreen(prim.x, prim.y);
                  tx = sp.x;
                  ty = sp.y;
                }
                const isAnchorDanger = prim.anchorId ? dangerSet.has(prim.anchorId) : false;
                return (
                  <text
                    key={`t-${prim.id}-${idx}`}
                    x={tx}
                    y={ty}
                    fill={isAnchorDanger ? "#D32F2F" : prim.color}
                    fontSize={14}
                    fontWeight={400}
                    fontStyle={prim.anchorId ? "italic" : "normal"}
                    fontFamily='"Segoe UI", Roboto, Arial, sans-serif'
                    paintOrder="stroke"
                    stroke="#ffffff"
                    strokeWidth={3}
                    strokeLinejoin="round"
                    opacity={prim.opacity}
                  >
                    {prim.text}
                  </text>
                );
              })}
            </g>
          </svg>
        </div>
      </div>
    </figure>
  );
}

export const dynamicGeometry: TaskKind<DynamicGeometryPublicState> = {
  parse: parseDynamicGeometryState,
  renderScene: ({ state, canAct, onCommand }) => (
    <DynamicGeometryScene state={state} canAct={canAct} onCommand={onCommand} />
  ),
  commands: () => [],
  statement: ({ state }) => ({
    heading: state.title,
    prompt: state.prompt.replace(/\s*\n+\s*/g, " ").trim(),
  }),
  help: () => (
    <>
      <strong>Как работать с полотном:</strong>
      <br />• Голубые точки условия можно перетаскивать (инструмент «Перемещать») — вся фигура перестраивается на лету.
      <br />• Стройте нужный объект базовыми инструментами слева (точка, прямая, отрезок, луч, окружность, циркуль). Пересечения подхватываются автоматически при клике.
      <br />• Красные вспомогательные инструменты можно использовать для проверки идей, но они и всё, что от них зависит, <strong>не засчитываются</strong> в ответ.
      <br />• Горячие клавиши: <code>Ctrl+Z</code> — отмена, <code>Ctrl+Y</code> / <code>Ctrl+Shift+Z</code> — повтор, <code>Esc</code> — сбросить выбор точек или выйти из полноэкранного режима.
      <br />• Когда построение готово, нажмите <strong>«Проверить построение»</strong>.
    </>
  ),
  opening: ({ state }, number) => ({
    opened: (
      <>
        Открыта задача по интерактивной геометрии {number}: <strong>{state.title}</strong>.
      </>
    ),
    guide:
      "Перетаскивайте голубые точки условия, чтобы проверить, как ведёт себя чертёж. Выполните построение базовыми инструментами слева (красные вспомогательные инструменты не идут в зачёт), используйте Ctrl+Z / Ctrl+Y для отмены и повтора, а в конце нажмите «Проверить построение».",
  }),
  answerGuide: () => (
    <>
      Выполните точное построение базовыми инструментами слева от полотна (координаты не нужны — проверка сдвигает точки условия). Когда всё готово, нажмите{" "}
      <strong>«Проверить построение»</strong>.
    </>
  ),
  commandGuide: () => (
    <>
      <code>Ctrl+Z</code> — отмена · <code>Ctrl+Y</code> — повтор · <code>Esc</code> — сброс выбора / выход из полного экрана.
    </>
  ),
  answerExample: () => "/answer check",
  metaLines: () => [],
  quickActions: () => [],
};
