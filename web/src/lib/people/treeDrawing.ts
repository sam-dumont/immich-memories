import type { components } from '#lib/api-types.ts';

export type FamilyTree = components['schemas']['FamilyTree'];
type TreePerson = components['schemas']['TreePerson'];
type TreeFamily = FamilyTree['families'][number];

// The server places people in person widths and rows; the drawing turns those into pixels.
const UNIT = 136;
const ROW = 196;
const PAD_X = 76;
const PAD_TOP = 64;
export const FACE = 30;
// Below a face: the name and the birth year. A line leaving a person downward starts under them.
const LABEL = 46;
// Where a family's line to its children runs, above the children's faces: one height per row,
// high enough that a child's own leg carries a suggestion's tick and still shows dotted.
const BUS = 78;
// Lines that would meet on one row run at different heights (the server's lanes), this far
// apart, all within the room between the parents' labels and the lowest line.
const LANE = 12;
const LANE_ROOM = 30;
// A same-row suggestion between people who aren't side by side runs this far over the faces.
const BRACKET = 22;
const MARGIN = 16;
// Half the widest name under a face (sixteen characters at most).
const NAME = 64;
// The confirm tick's radius.
const TICK = 11;

export type Node = TreePerson & { cx: number; cy: number; initials: string };
// `family`: the index of the family the line belongs to, so a suggestion may run along it.
export type Line = { d: string; dashed: boolean; testid: string; family?: number };
export type Knot = { x: number; y: number; dashed: boolean };
export type Dotted = { source: Node; target: Node; kind: string; d: string; button: { x: number; y: number } };

export type Drawing = { left: number; top: number; width: number; height: number; nodes: Node[]; lines: Line[]; knots: Knot[]; dotted: Dotted[] };

type BusAt = (row: number, lane: number) => number;

const initials = (name: string) =>
  name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((word) => word[0]?.toUpperCase() ?? '')
    .join('');

const px = (x: number) => PAD_X + x * UNIT;
const pair = (a: string, b: string) => [a, b].sort().join('|');

/** Pixels for every person, couple, family line and suggestion of a laid-out tree. */
export function draw(tree: FamilyTree): Drawing {
  const nodes = tree.people.map((p) => ({ ...p, cx: px(p.x), cy: PAD_TOP + p.generation * ROW, initials: initials(p.name) }));
  const at = new Map(nodes.map((node) => [node.person_id, node]));
  const lines: Line[] = [];
  const knots: Knot[] = [];
  const legs = new Map<string, { d: string; button: { x: number; y: number }; parents: string[] }>();

  for (const [a, b] of tree.couples) {
    const [left, right] = [at.get(a), at.get(b)].sort((m, n) => (m?.cx ?? 0) - (n?.cx ?? 0));
    if (left && right) lines.push({ d: `M${left.cx + FACE},${left.cy}H${right.cx - FACE}`, dashed: false, testid: 'tree-couple' });
  }

  const childRow = (family: TreeFamily) => Math.min(...family.children.flatMap((c) => at.get(c.person_id)?.cy ?? []));
  const lanes = new Map<number, number>();
  for (const family of tree.families) lanes.set(childRow(family), Math.max(lanes.get(childRow(family)) ?? 0, family.lane));
  const busAt: BusAt = (row, lane) => row - BUS - lane * Math.min(LANE, LANE_ROOM / Math.max(1, lanes.get(row) ?? 0));

  for (const [index, family] of tree.families.entries()) {
    const parents = family.parents.flatMap((id) => at.get(id) ?? []);
    const children = family.children.flatMap((child) => {
      const node = at.get(child.person_id);
      return node ? [{ node, dashed: child.through_sibling, suggested: child.suggested }] : [];
    });
    if (!children.length) continue;
    const busY = busAt(childRow(family), family.lane);
    const knotX = px(family.knot);
    const parentY = Math.max(...parents.map((p) => p.cy));
    let knot: Knot | null = { x: knotX, y: parentY, dashed: false };
    let startY = parentY;
    if (!parents.length) {
      // Siblings whose parents aren't in the tree: a dashed bracket, its knot on the bracket.
      knot = { x: knotX, y: busY, dashed: true };
      startY = busY;
    } else if (parents.length === 1 && Math.abs(knotX - parents[0].cx) > 1) {
      // A single parent with a partner on the row: a stub out on the parent's own side.
      const side = Math.sign(knotX - parents[0].cx);
      lines.push({ d: `M${parents[0].cx + side * FACE},${parentY}H${knotX}`, dashed: false, testid: 'tree-stub', family: index });
    } else if (parents.length === 1) {
      // A single parent alone: the line leaves from under the name, straight down.
      knot = null;
      startY = parentY + FACE + LABEL;
    }
    if (knot) knots.push(knot);
    // A child under the couple by a suggestion: only their own leg is the suggestion, or the
    // whole line down from the knot when no child of the couple is confirmed yet.
    const confirmed = children.some((child) => !child.suggested);
    for (const child of children.filter((c) => c.suggested)) {
      const top = child.node.cy - FACE;
      legs.set(child.node.person_id, {
        d: confirmed ? `M${child.node.cx},${busY}V${top}` : `M${knotX},${startY}V${busY}H${child.node.cx}V${top}`,
        button: { x: child.node.cx, y: (busY + top) / 2 },
        parents: family.parents,
      });
    }
    if (!confirmed) continue;
    const xs = [knotX, ...children.map((c) => c.node.cx)];
    lines.push({ d: `M${knotX},${startY}V${busY}M${Math.min(...xs)},${busY}H${Math.max(...xs)}`, dashed: !parents.length, testid: 'tree-family', family: index });
    for (const child of children.filter((c) => !c.suggested)) {
      lines.push({ d: `M${child.node.cx},${busY}V${child.node.cy - FACE}`, dashed: child.dashed, testid: 'tree-child', family: index });
    }
  }

  const route = new SuggestionRoute(nodes, tree, at, busAt, lanes, lines);
  for (const leg of legs.values()) route.reserve(leg.d);
  const dotted = tree.suggestions.flatMap((s): Dotted[] => {
    const source = at.get(s.source);
    const target = at.get(s.target);
    if (!source || !target) return [];
    const leg = legs.get(target.person_id);
    if (leg && s.kind === 'parent-of' && leg.parents.includes(source.person_id)) return [{ source, target, kind: s.kind, d: leg.d, button: leg.button }];
    return [{ source, target, kind: s.kind, ...route.between(source, target) }];
  });

  // The drawing's own extent, from everything it draws: faces with their names, lines,
  // brackets, knots and ticks.
  const xs: number[] = [];
  const ys: number[] = [];
  for (const node of nodes) {
    xs.push(node.cx - NAME, node.cx + NAME);
    ys.push(node.cy - FACE, node.cy + FACE + LABEL);
  }
  for (const [x1, y1, x2, y2] of [...lines, ...dotted].flatMap((line) => segments(line.d))) xs.push(x1, x2), ys.push(y1, y2);
  for (const { x, y } of [...knots, ...dotted.map((line) => line.button)]) xs.push(x - TICK, x + TICK), ys.push(y - TICK, y + TICK);
  if (!xs.length) xs.push(0), ys.push(0);
  const left = Math.floor(Math.min(...xs) - MARGIN);
  const top = Math.floor(Math.min(...ys) - MARGIN);
  const width = Math.ceil(Math.max(...xs) + MARGIN) - left;
  const height = Math.ceil(Math.max(...ys) + MARGIN) - top;
  return { left, top, width, height, nodes, lines, knots, dotted };
}

type Segment = [x1: number, y1: number, x2: number, y2: number];
type Piece = { segment: Segment; family?: number };
// The family a suggestion already drawn counts as: never one a later suggestion may run along.
const SUGGESTED = -2;

/** The straight pieces of a path drawn with M, H and V only. */
export function segments(d: string): Segment[] {
  const pieces: Segment[] = [];
  let [x, y] = [0, 0];
  for (const [, command, value] of d.matchAll(/([MHV])([-\d.,e]+)/g)) {
    if (command === 'M') [x, y] = value.split(',').map(Number);
    else if (command === 'H') pieces.push([x, y, (x = Number(value)), y]);
    else pieces.push([x, y, x, (y = Number(value))]);
  }
  return pieces;
}

const level = ([, y1, , y2]: Segment) => y1 === y2;
const within = (value: number, a: number, b: number) => Math.min(a, b) < value && value < Math.max(a, b);

/** A level piece and an upright one passing through each other; meeting at an end is a join. */
function crosses(a: Segment, b: Segment): boolean {
  const [flat, upright] = level(a) ? [a, b] : [b, a];
  return level(flat) && !level(upright) && within(upright[0], flat[0], flat[2]) && within(flat[1], upright[1], upright[3]);
}

/** Two level pieces on one height sharing a stretch. */
function runsAlong(a: Segment, b: Segment): boolean {
  return level(a) && level(b) && a[1] === b[1] && Math.min(Math.max(a[0], a[2]), Math.max(b[0], b[2])) - Math.max(Math.min(a[0], a[2]), Math.min(b[0], b[2])) > 1;
}

/**
 * The line a suggestion would become, dotted, in the same right angles as the tree's own lines.
 * A suggested parent who is partnered with the child's parent runs from the couple's knot down
 * and along to the child: the couple's line reaching one more child. A tie on one row runs
 * between neighbours, or over or under the people between. Of the heights the row offers, the
 * route takes the first that crosses no line and runs along no other family's, and its tick
 * goes where the most room is.
 */
class SuggestionRoute {
  private readonly couples: Set<string>;
  private readonly familyOf: Map<string, TreeFamily>;
  private readonly pieces: Piece[];

  constructor(
    private readonly nodes: Node[],
    private readonly tree: FamilyTree,
    private readonly at: Map<string, Node>,
    private readonly busAt: BusAt,
    private readonly lanes: Map<number, number>,
    lines: Line[],
  ) {
    this.couples = new Set(tree.couples.map(([a, b]) => pair(a, b)));
    this.familyOf = new Map(tree.families.flatMap((family) => family.children.map((child) => [child.person_id, family] as const)));
    this.pieces = lines.flatMap((line) => segments(line.d).map((segment) => ({ segment, family: line.family })));
  }

  /** A dotted line already drawn, for the routes after it to keep off. */
  reserve(d: string) {
    this.pieces.push(...segments(d).map((segment) => ({ segment, family: SUGGESTED })));
  }

  between(source: Node, target: Node): { d: string; button: { x: number; y: number } } {
    if (source.cy === target.cy) return this.sameRow(source, target);
    const [upper, lower] = source.cy < target.cy ? [source, target] : [target, source];
    const family = this.familyOf.get(lower.person_id);
    const partner = family?.parents
      .map((id) => this.at.get(id))
      .find((p) => p && p.cy === upper.cy && this.couples.has(pair(p.person_id, upper.person_id)));
    const own = partner
      ? this.tree.families.findIndex((f) => f.parents.length === 2 && pair(f.parents[0], f.parents[1]) === pair(upper.person_id, partner.person_id))
      : -1;
    const [fromX, fromY] = partner ? [(upper.cx + partner.cx) / 2, upper.cy] : [upper.cx, upper.cy + FACE + LABEL];
    const heights = lower.cy - upper.cy === ROW ? this.busHeights(lower.cy, own >= 0 ? this.tree.families[own].lane : (family?.lane ?? 0)) : [(fromY + lower.cy - FACE) / 2];
    return this.best(heights.map((y) => `M${fromX},${fromY}V${y}H${lower.cx}V${lower.cy - FACE}`), own);
  }

  private sameRow(source: Node, target: Node) {
    const [left, right] = [source, target].sort((a, b) => a.cx - b.cx);
    const between = this.nodes.some((n) => n.cy === left.cy && n.cx > left.cx && n.cx < right.cx);
    if (!between) return this.best([`M${left.cx + FACE},${left.cy}H${right.cx - FACE}`], -1);
    const over = [left.cy - FACE - BRACKET, ...this.busHeights(left.cy, 0).map((y) => y - BRACKET)];
    const under = left.cy + FACE + LABEL;
    return this.best([
      ...over.map((y) => `M${left.cx},${left.cy - FACE}V${y}H${right.cx}V${right.cy - FACE}`),
      `M${left.cx},${under}V${under + BRACKET}H${right.cx}V${under}`,
    ]);
  }

  /** The row's line heights, the preferred lane's first, then one over the highest. */
  private busHeights(row: number, preferred: number): number[] {
    const top = (this.lanes.get(row) ?? 0) + 1;
    const order = [preferred, ...Array.from({ length: top + 1 }, (_, lane) => lane).filter((lane) => lane !== preferred)];
    return order.map((lane) => (lane === top ? this.busAt(row, top - 1) - LANE : this.busAt(row, lane)));
  }

  /** The first route that crosses nothing and runs along no other family's line, else the least bad. */
  private best(routes: string[], own = -1) {
    const cost = (d: string) =>
      segments(d).reduce(
        (sum, piece) => sum + this.pieces.reduce((n, { segment, family }) => n + (crosses(piece, segment) ? 10 : 0) + (family !== own && runsAlong(piece, segment) ? 1 : 0), 0),
        0,
      );
    const costs = routes.map(cost);
    const d = routes[costs.indexOf(Math.min(...costs))];
    const button = this.tick(segments(d));
    // The next suggestion keeps off this one too.
    this.reserve(d);
    return { d, button };
  }

  /** On the route's longest level piece, as far from every line meeting it as the piece allows. */
  private tick(route: Segment[]): { x: number; y: number } {
    const flat = route.filter(level).sort((a, b) => Math.abs(b[2] - b[0]) - Math.abs(a[2] - a[0]))[0];
    if (!flat || Math.abs(flat[2] - flat[0]) < 4 * TICK) {
      const upright = route.filter((piece) => !level(piece)).sort((a, b) => Math.abs(b[3] - b[1]) - Math.abs(a[3] - a[1]))[0] ?? route[0];
      return { x: upright[0], y: (upright[1] + upright[3]) / 2 };
    }
    const [x1, y, x2] = flat;
    const meeting = this.pieces.filter(({ segment }) => !level(segment) && Math.min(segment[1], segment[3]) <= y + TICK && y - TICK <= Math.max(segment[1], segment[3])).map(({ segment }) => segment[0]);
    const room = (x: number) => Math.min(Math.abs(x - x1), Math.abs(x - x2), ...meeting.map((m) => Math.abs(x - m)));
    const middle = (x1 + x2) / 2;
    const steps = Array.from({ length: 41 }, (_, i) => x1 + ((x2 - x1) * i) / 40);
    const x = steps.reduce((pick, step) => {
      const [a, b] = [Math.min(room(step), 2 * TICK), Math.min(room(pick), 2 * TICK)];
      return a > b || (a === b && Math.abs(step - middle) < Math.abs(pick - middle)) ? step : pick;
    }, middle);
    return { x, y };
  }
}
