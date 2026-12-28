// The topic map: a 3D cloud of topics on a plain canvas, similar ones close to each other.
// map.html includes this file, after its markup and data (#map-data, from site.map_data).
//
// A topic has a fixed position in space, and leaves it only to sway. Each drawing turns the
// positions into points on the screen (project), then draws the links, the dots and the names
// from back to front.

const byId = (id) => document.getElementById(id);
const clamp = (value, least, most) => Math.max(least, Math.min(most, value));
// From 0 to 1, starting and ending gently.
const smooth = (part) => {
  const t = clamp(part, 0, 1);
  return t * t * (3 - 2 * t);
};
// The point at `part` (0-1) of the way between two points.
const between = (from, to, part) => from.map((value, axis) => value + (to[axis] - value) * part);

const add = (a, b) => a.map((value, axis) => value + b[axis]);

const canvas = byId("canvas");
const context = canvas.getContext("2d");
const reducedMotion = matchMedia("(prefers-reduced-motion:reduce)").matches;

const colors = {};
for (const name of ["bg", "fg", "muted", "dot", "accent", "line"]) {
  colors[name] = getComputedStyle(document.documentElement).getPropertyValue("--" + name).trim();
}


// ---------------------------------------------------------------------------------- the topics

const SPHERE_RADIUS = 0.926;

// By the number of feeds, levelling off, or a few huge topics would cover the others.
function dotSize(feeds) {
  const width = 0.17 * Math.sqrt(feeds);
  return 0.9 + width / Math.hypot(1, width / 5);
}

function makeTopic([name, slug, feeds, x, y, z]) {
  return {
    name,
    slug,
    feeds,
    size: dotSize(feeds),
    similar: [],
    cloudPosition: [x, y, z],
    position: [x, y, z], // in the current shape (setRoundness)
    sway: null, // how far it is from its position, while it sways
    lon: Math.atan2(x, z),
    lat: Math.atan2(y, Math.hypot(x, z)),
    linkPoints: new Map(), // similar topic -> the points of the link to it
    // on the screen, set by each drawing
    x: 0,
    y: 0,
    swayX: 0, // how much of x and y is the sway
    swayY: 0,
    distance: 1, // from the viewer
    restDistance: 1, // the same without the sway
    opacity: 0,
    enlarged: 1,
    nameWanted: 0, // the opacity its name goes to
    nameShown: 0, // the opacity its name has
    nameWidths: {},
  };
}

const pageOf = (topic) => "topic/" + topic.slug + "/";

const mapData = JSON.parse(byId("map-data").textContent);
const topics = mapData.topics.map(makeTopic);
const topicsBySize = [...topics].sort((a, b) => b.feeds - a.feeds);
const topicsByName = new Map(topics.map((topic) => [topic.name, topic]));
// Not on the map: the search box leads to their pages.
const otherTopics = mapData.others.map(([name, slug, feeds]) => ({ name, slug, feeds }));
const links = mapData.links.map(([from, to]) => [topics[from], topics[to]]);
for (const [from, to] of links) {
  from.similar.push(to);
  to.similar.push(from);
}

let roundness = 0;

// 0: the cloud as it was laid out; 1: every topic on a sphere.
function setRoundness(value) {
  roundness = value;
  for (const topic of topics) {
    const radius = Math.hypot(...topic.cloudPosition) || 1;
    const factor = 1 - roundness + (roundness * SPHERE_RADIUS) / radius;
    topic.position = topic.cloudPosition.map((coordinate) => coordinate * factor);
    topic.linkPoints.clear();
  }
}
setRoundness(0.25);

function distanceBetween(a, b) {
  return Math.hypot(...a.position.map((coordinate, axis) => coordinate - b.position[axis]));
}

const MOST_LINKS = 0.6 * links.length; // about as many are in view, from outside the cloud
let linksDrawn = 0.4 * MOST_LINKS; // at most, the closest to the viewer


// ---------------------------------------------------------------------- the view and the screen

const NEAREST = 0.12; // anything closer to the viewer is not drawn
const MAX_LAT = 1.45; // just short of the poles
const HOME_DISTANCE = 3.1;
const HOME_TOPIC = topicsByName.get("software") || topicsBySize[0] || { lon: 0 };
const HOME = { lon: HOME_TOPIC.lon + 0.35, lat: 0.2 };
const HEADER = 61;
const FOOTER = 36;
const NARROW = 760; // px: below it, the explainer goes under the search box

// The viewer looks at `centre` from `distance` away, in the direction lon, lat (radians), and
// turns around it: the selected topic, or else the cloud's centre.
const view = { lon: HOME.lon, lat: HOME.lat, distance: HOME_DISTANCE, centre: [0, 0, 0] };
const turned = { sinLon: 0, cosLon: 1, sinLat: 0, cosLat: 1 };
const CLOUD_CENTRE = [0, 0, 0];
const viewport = { width: 0, height: 0, x: 0, y: 0, radius: 1 }; // x, y: where the centre is

let selected = null;
let hovered = null;

const LEAST_SHARP = 0.5; // of the screen's own pixels
let sharpnessByHand = null; // 0-1, once its slider is moved

// The canvas's pixels for each px. Phones have up to 3, but painting them all is slow, above all
// in Firefox, and hardly looks better: they are only used when asked for.
function sharpness() {
  const full = devicePixelRatio || 1;
  if (sharpnessByHand === null) return Math.min(full, isSlow ? 1.5 : 2);
  return full * (LEAST_SHARP + (1 - LEAST_SHARP) * sharpnessByHand);
}

function showSharpness() {
  const share = sharpness() / (devicePixelRatio || 1);
  showSlider("sharpness", (100 * (share - LEAST_SHARP)) / (1 - LEAST_SHARP));
}

function resize() {
  const ratio = sharpness();
  viewport.width = innerWidth;
  viewport.height = innerHeight;
  canvas.width = viewport.width * ratio;
  canvas.height = viewport.height * ratio;
  // between the search box, with the explainer, and the footer
  const top = HEADER + (viewport.width < NARROW ? 124 : 60);
  const height = viewport.height - top - FOOTER;
  viewport.x = viewport.width / 2;
  viewport.y = top + height / 2;
  viewport.radius = Math.max(120, Math.min(viewport.width - 28, height - 24) / 2);
  if (sharpnessByHand === null) showSharpness();
  redraw();
}

function turn() {
  turned.sinLon = Math.sin(view.lon);
  turned.cosLon = Math.cos(view.lon);
  turned.sinLat = Math.sin(view.lat);
  turned.cosLat = Math.cos(view.lat);
}

// Sets the x, y and distance of `target` to where a position in space is on the screen.
function project(position, target) {
  const x = position[0] - view.centre[0];
  const y = position[1] - view.centre[1];
  const z = position[2] - view.centre[2];
  const { sinLon, cosLon, sinLat, cosLat } = turned;
  const right = x * cosLon - z * sinLon;
  const forward = x * sinLon + z * cosLon;
  const up = y * cosLat - forward * sinLat;
  const distance = view.distance - (y * sinLat + forward * cosLat);
  const scale = ((viewport.radius * 2.9) / Math.max(distance, NEAREST)) * cloudSize;
  target.x = viewport.x + right * scale;
  target.y = viewport.y - up * scale;
  target.distance = distance;
}

const isInFront = (topic) => topic.distance > NEAREST;

function isOnScreen(topic) {
  const inside = topic.x > 0 && topic.x < viewport.width;
  return inside && topic.y > 0 && topic.y < viewport.height;
}

// On the screen or close enough for its name to be.
function isInSight(topic) {
  const beside = topic.x > -120 && topic.x < viewport.width + 120;
  return topic.opacity > 0 && beside && topic.y > -30 && topic.y < viewport.height + 30;
}

const closeness = (topic) => 2.2 / Math.max(topic.distance, 0.35);

function dotRadius(topic) {
  return clamp(topic.size * closeness(topic), 0.7, 24) * topic.enlarged;
}


// -------------------------------------------------------------------- breathing, and its clock

const CYCLE = 9000; // ms: one breath, with its sways and pulses
const HOLD = 1250; // ms around the smallest size: a pulse's first topic lights
const SWELL = 0.1; // how much bigger the cloud is at its largest
const CALMING = 350; // ms: how fast breathing starts and stops
const REST = 2000; // ms: how long everything waits after the mouse moved
const SLEEP_AFTER = 180000; // ms without any input: an unwatched map should cost nothing
const FALLING_ASLEEP = 2000; // ms
const REACH = 60; // px: how close to the cloud the mouse has to be for that

let breathing = !reducedMotion;
let pulsing = !reducedMotion;
// The rotation, breathing and pulses follow this clock. It stops while the mouse moves on the
// cloud or close to it, so nothing has to be aimed at, and starts again gently.
let clock = 0;
let pace = 1; // of the clock: 0 stopped, 1 full speed
let mouseMovedAt = -Infinity;
let usedAt = performance.now(); // the latest input of any kind
let cloudSize = 1;
let breathDepth = reducedMotion ? 0 : 1;
let breathedAt = 0;
let leftover = 0; // what is left of the size of an interrupted breath

// Sets the cloud's size: one smooth curve that lingers at the smallest size.
function breathe() {
  const elapsed = Math.min(60, clock - breathedAt);
  const remaining = Math.exp(-elapsed / CALMING);
  const depth = breathing && !selected ? 1 : 0;
  breathedAt = clock;
  breathDepth = depth + (breathDepth - depth) * remaining;
  if (Math.abs(depth - breathDepth) < 0.002) breathDepth = depth;
  leftover *= remaining;
  const wave = Math.abs(Math.sin(((clock - HOLD / 2) / CYCLE) * Math.PI)) ** 3;
  cloudSize = 1 + SWELL * breathDepth * wave + leftover;
}

// Starts a new breath and a new pulse together.
function restartBreath() {
  leftover = cloudSize - 1;
  clock = (Math.floor(clock / CYCLE) + 1) * CYCLE;
  breathedAt = clock;
  breathDepth = breathing ? 1 : 0;
}


// ------------------------------------------------------------------------------------- the sway

// With each breath a few topics move to one side while the cloud grows, and come back while it
// shrinks. Each pulls its similar topics along, which pull theirs, less and less.
const STILL = [0, 0, 0];
const LONGEST_SWAY = 0.3; // of a pulling topic (the cloud's radius is about 1)
const SWAYS = 6; // in one breath
const SWAYS_APART = 0.55; // at least, between two pulling topics
const PULL_LEFT = [0.8, 0.75, 0.65, 0.5]; // the share of the pull that each step passes on
const LONG_PULL = 0.6; // a link this long passes on half of that, a longer one even less

let swayDistance = LONGEST_SWAY * 0.35; // set by the slider
let swaying = new Map(); // topic -> its move, for a distance of 1
let swayBreath = null;

function sway() {
  const breath = Math.floor((clock - HOLD / 2) / CYCLE); // changes at the smallest size
  if (breath !== swayBreath) {
    swayBreath = breath;
    chooseSways();
  }
  const growth = (cloudSize - 1) / SWELL; // 0-1
  const distance = swayDistance * growth;
  for (const [topic, move] of swaying) {
    topic.sway = distance ? move.map((value) => value * distance) : null;
  }
}

function chooseSways() {
  for (const topic of swaying.keys()) topic.sway = null;
  swaying = new Map();
  randomOrigins(SWAYS, SWAYS_APART).forEach(addSway);
}

// A topic pulled by two origins gets both moves.
function addSway(origin) {
  const direction = randomSideways(origin);
  for (const [topic, pull] of findPulls(origin)) {
    const move = direction.map((value) => value * pull);
    swaying.set(topic, add(move, swaying.get(topic) || STILL));
  }
}

// How much (0-1) each topic within a few steps of the origin moves with it.
function findPulls(origin) {
  const pulls = new Map([[origin, 1]]);
  let latest = pulls;
  for (const share of PULL_LEFT) {
    const next = new Map();
    for (const [from, pull] of latest) {
      for (const to of from.similar) {
        if (pulls.has(to)) continue;
        const passedOn = (pull * share) / (1 + (distanceBetween(from, to) / LONG_PULL) ** 2);
        next.set(to, Math.max(passedOn, next.get(to) || 0));
      }
    }
    for (const [topic, pull] of next) pulls.set(topic, pull);
    latest = next;
  }
  return pulls;
}

// A random direction of length 1 along the cloud's surface, not in or out of it.
function randomSideways(topic) {
  const { lon, lat } = topic;
  const east = [Math.cos(lon), 0, -Math.sin(lon)];
  const north = [-Math.sin(lat) * Math.sin(lon), Math.cos(lat), -Math.sin(lat) * Math.cos(lon)];
  const angle = Math.random() * 2 * Math.PI;
  return east.map((value, axis) => value * Math.cos(angle) + north[axis] * Math.sin(angle));
}

// Random topics, well in view, with a few similar ones, and at least `apart` from each other.
// Fewer than `count` when there is no room for more.
function randomOrigins(count, apart) {
  let candidates = topics.filter(
    (topic) => topic.opacity > 0.35 && topic.similar.length > 3 && isOnScreen(topic),
  );
  const origins = [];
  while (origins.length < count && candidates.length) {
    const origin = candidates[Math.floor(Math.random() * candidates.length)];
    origins.push(origin);
    candidates = candidates.filter((topic) => distanceBetween(topic, origin) > apart);
  }
  return origins;
}


// ---------------------------------------------------------------------------------- the drawing

const FADE = 170; // ms: how fast names come and go, and circles grow
const ENLARGED = 1.5; // the selected topic and its similar ones, to be easy to click
const LAYOUT_EVERY = 160; // ms between two choices of the names that fit, which is slow
const LINK_OPACITIES = [0.05, 0.1, 0.17, 0.24]; // from the faintest links to the clearest
const DOT_OPACITIES = 12;

// The latest choice of names; in between, the names move with their topics.
let layout = { key: "", at: -Infinity, backToFront: [] };
let layoutIsOld = false;
let changing = false; // a name is fading, or a circle growing
let changedAt = 0;

function draw() {
  const ratio = sharpness();
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  context.clearRect(0, 0, viewport.width, viewport.height);
  turn();
  breathe();
  sway();
  updateExplainer();

  const now = performance.now();
  const step = 1 - Math.exp(-Math.min(60, now - changedAt) / FADE);
  const highlighted = new Set(selected ? [selected, ...selected.similar] : []);
  placeTopics();
  const growing = growCircles(highlighted, step);
  const isNew = updateLayout();
  const visible = layout.backToFront.filter(isInSight);

  drawLinks();
  drawDots(visible);
  if (selected) drawSelection(highlighted);
  drawPulses();
  if (hovered && hovered !== selected && isInFront(hovered)) drawHovered(highlighted);
  if (isNew) chooseNames(visible, highlighted);
  const fading = fadeNames(step);
  drawNames(highlighted);

  context.globalAlpha = 1;
  changing = growing || fading;
  changedAt = performance.now();
  layoutIsOld = !isNew;
}

function placeTopic(topic) {
  project(topic.position, topic);
  const { x, y, distance } = topic;
  if (topic.sway) project(add(topic.position, topic.sway), topic);
  topic.swayX = topic.x - x;
  topic.swayY = topic.y - y;
  topic.restDistance = distance;
}

// The opacity ignores the sway, or lines would come and go with each breath (drawLinks).
function placeTopics() {
  const front = selected ? view.distance : Math.max(view.distance - 1, 0.55);
  for (const topic of topics) {
    placeTopic(topic);
    const behind = Math.max(0, topic.restDistance - front);
    const appearing = clamp((topic.restDistance - NEAREST) / 0.15, 0, 1);
    topic.opacity = appearing * Math.max(0.06, Math.exp(-1.25 * behind));
  }
}

// Moves `value` a step towards `goal`, and onto it when close.
function approach(value, goal, step, close) {
  const next = value + (goal - value) * step;
  return Math.abs(goal - next) < close ? goal : next;
}

function growCircles(highlighted, step) {
  let growing = false;
  for (const topic of topics) {
    const goal = highlighted.has(topic) ? ENLARGED : 1;
    topic.enlarged = approach(topic.enlarged, goal, step, 0.02);
    if (topic.enlarged !== goal) growing = true;
  }
  return growing;
}

// Starts a new layout if the latest is too old or something else is to be shown.
function updateLayout() {
  const { width, height } = viewport;
  const key = [selected?.name, hovered?.name, namesOn, width, height].join();
  const now = performance.now();
  if (key === layout.key && now - layout.at <= LAYOUT_EVERY) return false;
  const backToFront = [...topics].sort((a, b) => b.distance - a.distance);
  layout = { key, at: now, backToFront };
  return true;
}

function fillCircle(topic, extra) {
  context.beginPath();
  context.arc(topic.x, topic.y, dotRadius(topic) + extra, 0, 2 * Math.PI);
  context.fill();
}

// The points of a link: straight in the cloud, along the surface on the sphere.
function findLinkPoints(from, to) {
  const start = from.position;
  const end = to.position;
  const startRadius = Math.hypot(...start);
  const endRadius = Math.hypot(...end);
  const product = start[0] * end[0] + start[1] * end[1] + start[2] * end[2];
  const angle = Math.acos(clamp(product / (startRadius * endRadius), -1, 1));
  const bendShows = angle * roundness >= 0.12 && angle <= 3.1;
  if (!bendShows) return [start, end];

  const points = [start];
  const pieces = Math.ceil(angle / 0.15);
  for (let i = 1; i < pieces; i++) {
    const part = i / pieces;
    const radius = (startRadius + (endRadius - startRadius) * part) / Math.sin(angle);
    const startShare = (Math.sin((1 - part) * angle) * radius) / startRadius;
    const endShare = (Math.sin(part * angle) * radius) / endRadius;
    const straight = between(start, end, part);
    const curved = start.map((value, axis) => value * startShare + end[axis] * endShare);
    points.push(between(straight, curved, roundness));
  }
  points.push(end);
  return points;
}

function linkPoints(from, to) {
  if (!from.linkPoints.has(to)) from.linkPoints.set(to, findLinkPoints(from, to));
  return from.linkPoints.get(to);
}

const spot = { x: 0, y: 0, distance: 0 };

// Adds the first part (0-1) of a link to the path.
function traceLink(from, to, part = 1) {
  const points = linkPoints(from, to);
  const last = points.length - 1;
  const reach = part * last;
  const sways = from.sway || to.sway;
  let wasInFront = true;
  context.moveTo(from.x, from.y);
  for (let i = 1; i < points.length && i - 1 < reach; i++) {
    const isWhole = i <= reach;
    let point = isWhole ? points[i] : between(points[i - 1], points[i], reach - i + 1);
    if (sways) {
      const share = Math.min(i, reach) / last;
      point = add(point, between(from.sway || STILL, to.sway || STILL, share));
    }
    project(point, spot);
    const inFront = isInFront(spot);
    if (inFront && wasInFront) context.lineTo(spot.x, spot.y);
    if (inFront && !wasInFront) context.moveTo(spot.x, spot.y);
    wasInFront = inFront;
  }
}

function isLinkVisible(from, to) {
  if (!isInFront(from) || !isInFront(to)) return false;
  const { width, height } = viewport;
  const beside = (from.x < 0 && to.x < 0) || (from.x > width && to.x > width);
  const aboveOrBelow = (from.y < 0 && to.y < 0) || (from.y > height && to.y > height);
  return !beside && !aboveOrBelow;
}

const linkDistance = ([from, to]) => from.restDistance + to.restDistance;

// The links that can be seen: the faintest are left out, and more of them on a slow device.
function visibleLinks() {
  const least = isSlow ? 0.7 : 0.5;
  return links.filter(
    ([from, to]) => from.opacity + to.opacity >= least && isLinkVisible(from, to),
  );
}

// Draws the links closest to the viewer, whatever their length, in groups of the same opacity:
// much faster than one by one. The last tenths of them are the faintest, so that links come and
// go gently while the cloud turns.
function drawLinks() {
  const groups = LINK_OPACITIES.map(() => []);
  const visible = visibleLinks();
  const distances = Float64Array.from(visible, linkDistance).sort();
  const count = Math.min(visible.length, Math.floor(linksDrawn));
  const limits = groups.map((_, i) => distances[Math.floor(count * (1 - i / 10)) - 1]);
  for (const link of visible) {
    const distance = linkDistance(link);
    if (!(distance <= limits[0])) continue;
    let group = Math.min(groups.length - 1, Math.floor((link[0].opacity + link[1].opacity) * 2));
    while (group > 0 && distance > limits[group]) group--;
    groups[group].push(link);
  }
  context.lineWidth = 1;
  context.strokeStyle = colors.line;
  groups.forEach((group, i) => {
    context.globalAlpha = LINK_OPACITIES[i] * (selected ? 0.6 : 1);
    context.beginPath();
    for (const [from, to] of group) traceLink(from, to);
    context.stroke();
  });
}

function addDot(topic) {
  const radius = dotRadius(topic);
  if (radius < 1.2) {
    const side = radius * 1.8; // too small to look round
    context.rect(topic.x - side / 2, topic.y - side / 2, side, side);
    return;
  }
  context.moveTo(topic.x + radius, topic.y);
  context.arc(topic.x, topic.y, radius, 0, 2 * Math.PI);
}

function drawDots(visible) {
  const groups = Array.from({ length: DOT_OPACITIES + 1 }, () => []);
  for (const topic of visible) groups[Math.round(topic.opacity * DOT_OPACITIES)].push(topic);
  context.fillStyle = colors.dot;
  groups.forEach((group, i) => {
    context.globalAlpha = (i / DOT_OPACITIES) * (selected ? 0.4 : 1);
    context.beginPath();
    group.forEach(addDot);
    context.fill();
  });
}

function drawSelection(highlighted) {
  context.strokeStyle = colors.accent;
  context.lineWidth = 1.5;
  const ends = isInFront(selected) ? selected.similar.filter(isInFront) : [];
  for (const topic of ends) {
    context.globalAlpha = Math.max(0.35, topic.opacity);
    context.beginPath();
    traceLink(selected, topic);
    context.stroke();
  }
  const circles = [...highlighted].filter(isInFront).sort((a, b) => b.distance - a.distance);
  circles.forEach(drawHighlighted);
}

// Its outline, in the background's colour, keeps overlapping circles apart.
function drawHighlighted(topic) {
  context.globalAlpha = 1;
  context.strokeStyle = colors.bg;
  context.fillStyle = colors.bg;
  context.lineWidth = 3;
  fillCircle(topic, 1);
  context.stroke();
  context.globalAlpha = Math.max(0.5, topic.opacity);
  context.fillStyle = colors.accent;
  context.fill();
}

function drawHovered(highlighted) {
  context.globalAlpha = 1;
  context.fillStyle = colors.accent;
  fillCircle(hovered, 1);
  if (!highlighted.has(hovered)) return;
  context.strokeStyle = colors.fg;
  context.lineWidth = 2;
  context.stroke();
}


// ------------------------------------------------------------------------------------ the names

const LIGHT = 500;
const HEAVY = 700;
const NAMES_SHOWN = 230; // at most
const CELL = 40; // px

let namesOn = false;
let namesSetByHand = false;

const nameFont = (heavy, size) => `${heavy ? HEAVY : LIGHT} ${size}px Map,system-ui,sans-serif`;
const isNameHeavy = (topic) => topic.feeds > 250 || topic === selected;

function nameSize(topic) {
  const size = 9 + Math.sqrt(topic.feeds) * 0.26;
  return clamp(size * closeness(topic) ** 0.75, 8, 34);
}

// Above the topic's circle.
const nameY = (topic) => topic.y - dotRadius(topic) - nameSize(topic) * 0.62;

// The width of a topic's name in a font of 1 px.
function nameWidth(topic) {
  const heavy = isNameHeavy(topic);
  if (!topic.nameWidths[heavy]) {
    context.font = nameFont(heavy, 20);
    topic.nameWidths[heavy] = context.measureText(topic.name).width / 20;
  }
  return topic.nameWidths[heavy];
}

// The places taken by names, in cells, so that a new one is only compared with those around it.
class TakenPlaces {
  cells = new Map();

  // Takes a box if it is free, and says whether it was.
  take(box) {
    const cells = this.cellsOf(box);
    const overlaps = (other) =>
      box.left < other.right && box.right > other.left &&
      box.top < other.bottom && box.bottom > other.top;
    if (cells.some((cell) => cell.some(overlaps))) return false;
    for (const cell of cells) cell.push(box);
    return true;
  }

  cellsOf(box) {
    const cells = [];
    const lastColumn = Math.floor(box.right / CELL);
    const lastRow = Math.floor(box.bottom / CELL);
    for (let column = Math.floor(box.left / CELL); column <= lastColumn; column++) {
      for (let row = Math.floor(box.top / CELL); row <= lastRow; row++) {
        cells.push(this.cell(column * 10000 + row));
      }
    }
    return cells;
  }

  cell(key) {
    if (!this.cells.has(key)) this.cells.set(key, []);
    return this.cells.get(key);
  }
}

// Where a name is without the sway and at the cloud's smallest size, or names would blink with
// each breath.
function nameBox(topic) {
  const size = nameSize(topic);
  const x = viewport.x + (topic.x - topic.swayX - viewport.x) / cloudSize;
  const y = viewport.y + (nameY(topic) - topic.swayY - viewport.y) / cloudSize;
  const halfWidth = (nameWidth(topic) * size) / 2 + 3;
  const halfHeight = size * 0.62;
  return {
    left: x - halfWidth,
    right: x + halfWidth,
    top: y - halfHeight,
    bottom: y + halfHeight,
  };
}

// Decides which names to show, the most important first: the hovered topic's, the selected
// topic's and its similar ones', then the largest and nearest topics'.
function chooseNames(visible, highlighted) {
  const taken = new TakenPlaces();
  const want = (topic, opacity) => {
    if (!isInSight(topic) || opacity < 0.1) return;
    if (taken.take(nameBox(topic))) topic.nameWanted = opacity;
  };
  for (const topic of topics) topic.nameWanted = 0;
  if (hovered) want(hovered, 1);
  if (selected && selected !== hovered) want(selected, 1);
  const similar = selected ? [...selected.similar].sort((a, b) => b.feeds - a.feeds) : [];
  for (const topic of similar) {
    if (topic !== hovered) want(topic, Math.max(0.6, topic.opacity));
  }
  if (!namesOn) return;
  for (const topic of mostImportant(visible)) {
    if (topic === hovered || highlighted.has(topic)) continue;
    want(topic, Math.min(1, 0.12 + topic.opacity) * (selected ? 0.3 : 1));
  }
}

function mostImportant(visible) {
  const importance = (topic) => {
    const staying = topic.nameShown > 0.2 ? 1.4 : 1; // or names would come and go too easily
    return (6 + Math.sqrt(topic.feeds)) * topic.opacity ** 1.3 * staying;
  };
  return visible
    .map((topic) => ({ topic, importance: importance(topic) }))
    .sort((a, b) => b.importance - a.importance)
    .slice(0, NAMES_SHOWN)
    .map(({ topic }) => topic);
}

function fadeNames(step) {
  let fading = false;
  for (const topic of topics) {
    if (!isInFront(topic)) {
      topic.nameShown = 0;
      continue;
    }
    topic.nameShown = approach(topic.nameShown, topic.nameWanted, step, 0.015);
    if (topic.nameShown !== topic.nameWanted) fading = true;
  }
  return fading;
}

function drawNames(highlighted) {
  const shown = topics.filter((topic) => topic.nameShown > 0.015 && isInSight(topic));
  shown.sort((a, b) => a.nameWanted - b.nameWanted || b.distance - a.distance);
  for (const topic of shown) {
    const isClear = topic.feeds > 60 || topic === hovered || highlighted.has(topic);
    const size = nameSize(topic);
    const picture = namePicture(topic, size, isClear ? colors.fg : colors.muted);
    const width = picture.width * size;
    const height = picture.height * size;
    context.globalAlpha = topic.nameShown;
    context.drawImage(
      picture.image, topic.x - width / 2, nameY(topic) - height / 2, width, height,
    );
  }
}

// Drawing text is slow: each name is drawn once per colour and font size (of these few), and
// the picture is copied from then on. Its width and height are for a font of 1 px.
const PICTURE_SIZES = [13, 19, 27, 36];
const MAX_PICTURES = 3000;
const pictures = new Map();

function namePicture(topic, size, color) {
  const fontSize = PICTURE_SIZES.find((step) => size < step) || PICTURE_SIZES.at(-1);
  const heavy = isNameHeavy(topic);
  const ratio = sharpness();
  const key = [topic.name, fontSize, heavy, color, ratio].join("|");
  if (!pictures.has(key)) {
    if (pictures.size > MAX_PICTURES) pictures.clear();
    pictures.set(key, paintName(topic, fontSize, heavy, color, ratio));
  }
  return pictures.get(key);
}

function paintName(topic, fontSize, heavy, color, ratio) {
  const width = nameWidth(topic) * fontSize + 8;
  const height = fontSize * 1.5 + 4;
  const image = document.createElement("canvas");
  image.width = Math.ceil(width * ratio);
  image.height = Math.ceil(height * ratio);
  const pen = image.getContext("2d");
  pen.scale(ratio, ratio);
  pen.font = nameFont(heavy, fontSize);
  pen.textAlign = "center";
  pen.textBaseline = "middle";
  pen.lineJoin = "round";
  pen.lineWidth = fontSize / 4;
  pen.strokeStyle = colors.bg;
  pen.strokeText(topic.name, width / 2, height / 2);
  pen.fillStyle = color;
  pen.fillText(topic.name, width / 2, height / 2);
  return { image, width: width / fontSize, height: height / fontSize };
}


// ----------------------------------------------------------------------------------- the pulses

// A few pulses a breath: a topic lights up while the cloud is at its smallest, the light spreads
// over the links while the cloud grows, and it leaves the same way while the cloud shrinks.
const PULSES = 2; // in one breath
const PULSES_APART = 0.8; // at least, between their first topics
const SPREADING = 2900; // ms
const LEAVING = CYCLE / 2; // ms
const DIMMING = 900; // ms: a topic going dark, on the time scale of the spreading
const PULSE_TOPICS = 120; // about how many a pulse reaches
const PULSE_OPACITY = 0.28;
const LEAVING_AT = (CYCLE - HOLD) / 2; // ms after the light starts to spread

let pulses = [];
let lastBreath = -1;

// From a topic to its similar ones, then theirs, the nearest first. Times are in ms after the
// light starts to spread.
function makePulse(origin, startedAt) {
  const arrivals = new Map([[origin, 0]]);
  const paths = [];
  const waiting = [origin];
  while (waiting.length && arrivals.size < PULSE_TOPICS) {
    waiting.sort((a, b) => arrivals.get(a) - arrivals.get(b));
    const from = waiting.shift();
    const start = arrivals.get(from);
    for (const to of from.similar) {
      const end = start + 0.06 + 0.64 * distanceBetween(to, from);
      if (end >= 1 || arrivals.has(to)) continue;
      arrivals.set(to, end);
      paths.push({ from, to, start, end });
      waiting.push(to);
    }
  }
  // however far it goes, it takes the same time
  const scale = SPREADING / Math.max(...arrivals.values(), 0.01);
  for (const path of paths) {
    path.start *= scale;
    path.end *= scale;
  }
  return { origin, startedAt, paths };
}

function startPulses() {
  const breath = Math.floor(clock / CYCLE);
  const startedAt = breath * CYCLE;
  if (!pace || breath === lastBreath || clock - startedAt >= 150) return;
  lastBreath = breath;
  for (const origin of randomOrigins(PULSES, PULSES_APART)) {
    pulses.push(makePulse(origin, startedAt));
  }
}

function drawPulses() {
  if (selected || !pulsing) {
    pulses = []; // in the selection's colour: never both
    return;
  }
  startPulses();
  pulses = pulses.filter((pulse) => clock - pulse.startedAt < HOLD + LEAVING_AT + LEAVING);
  context.strokeStyle = colors.accent;
  context.fillStyle = colors.accent;
  context.lineWidth = 1.6;
  pulses.forEach(drawPulse);
}

function drawPulse(pulse) {
  const age = clock - pulse.startedAt - HOLD;
  // How far the dark has come, on the time scale of the spreading.
  const isLeaving = age >= LEAVING_AT;
  const dark = isLeaving ? ((age - LEAVING_AT) / LEAVING) * (SPREADING + DIMMING) : -1;
  const lightLeft = (time) => 1 - smooth((dark - time) / DIMMING);

  if (pulse.origin.opacity > 0) {
    const lighting = smooth((age + HOLD) / 600);
    const opacity = Math.max(0.6, pulse.origin.opacity);
    context.globalAlpha = PULSE_OPACITY * lightLeft(0) * lighting * opacity;
    fillCircle(pulse.origin, 1.2);
  }
  if (age <= 0) return;
  for (const path of pulse.paths) drawPulsePath(path, age, dark);
  for (const { to, end } of pulse.paths) drawPulseTopic(to, end, age, lightLeft(end));
}

const fainterWithTime = (time) => 1 - (time / SPREADING) * 0.5;

function drawPulsePath({ from, to, start, end }, age, dark) {
  const lit = Math.min(1, (age - start) / (end - start));
  const gone = (dark - DIMMING / 2 - start) / (end - start);
  if (lit <= 0 || gone >= 1 || !isInFront(from) || !isInFront(to)) return;
  const opacity = Math.max(0.25, (from.opacity + to.opacity) / 2);
  context.globalAlpha = PULSE_OPACITY * fainterWithTime(end) * opacity * 0.85;
  context.beginPath();
  if (gone > 0) traceLink(to, from, 1 - gone);
  else traceLink(from, to, lit);
  context.stroke();
}

function drawPulseTopic(topic, time, age, light) {
  if (age <= time || topic.opacity <= 0 || light <= 0) return;
  const lighting = Math.min(1, (age - time) / 140);
  const opacity = Math.max(0.3, topic.opacity);
  context.globalAlpha = PULSE_OPACITY * light * lighting * fainterWithTime(time) * opacity;
  fillCircle(topic, 1.2);
}


// -------------------------------------------------------------------------------- the explainer

// One line at a time, once, on its own timer: nothing else on the map changes it. The last line
// stays. It waits, hidden, while a topic is selected or the map is zoomed in.
const LINE_IN = 1300; // ms
const LINE_OUT = 1400;
const ZOOMED_IN = 2.4; // closer than this

const explainer = byId("explainer");
const explainerText = explainer.firstElementChild;
const explainerItems = document.querySelectorAll("#explainer-lines li");
const explainerLines = [...explainerItems].map((item) => item.textContent);
let explainerFade = null;

function lineDuration(line) {
  return LINE_IN + LINE_OUT + 400 + 45 * line.length;
}

function showLine(index) {
  const line = explainerLines[index];
  explainerText.textContent = line;
  if (index === explainerLines.length - 1) {
    const appearing = { opacity: [0, 1], easing: "ease-in-out" };
    explainerFade = explainerText.animate(appearing, { duration: LINE_IN, fill: "forwards" });
    return;
  }
  const duration = lineDuration(line);
  explainerFade = explainerText.animate(
    [
      { opacity: 0, easing: "ease-in-out" },
      { opacity: 1, offset: LINE_IN / duration },
      { opacity: 1, offset: 1 - LINE_OUT / duration, easing: "ease-in-out" },
      { opacity: 0 },
    ],
    duration,
  );
  explainerFade.onfinish = () => showLine(index + 1);
}

function updateExplainer() {
  const isOff = !byId("show-explainer").checked || !!selected || view.distance < ZOOMED_IN;
  if (isOff === explainer.classList.contains("off")) return;
  explainer.classList.toggle("off", isOff);
  if (explainerFade?.playState === "finished") return; // play would start it again
  if (!explainerFade) showLine(0);
  else if (isOff) explainerFade.pause();
  else explainerFade.play();
}


// ---------------------------------------------------------------------------------- the movement

const FLIGHT = 650; // ms
const COAST = 2200; // ms: how long a spin goes on after letting go
const ROTATION = 0.00003; // radians per ms
const SLOW_FRAME = 38; // ms
const IDLE_FRAME = 30; // ms: enough for breathing and pulses

const pointers = new Map(); // the fingers or the mouse button down: id -> [x, y]
const speed = { lon: 0, lat: 0 }; // of a spin, in radians per ms
let isRotating = !reducedMotion;
let flight = null; // of the viewer
let glide = null; // of the centre: unlike a flight, a drag does not stop it

let frameIsAsked = false;
let isOutdated = true; // something changed: draw at the next frame
let isMoving = false;
let frameAt = 0;
let drawnAt = 0;
let hasDrawn = false; // in the latest frame
let slowFrames = 0;
let isSlow = false;

function askFrame() {
  if (frameIsAsked) return;
  frameIsAsked = true;
  requestAnimationFrame(frame);
}

function redraw() {
  isOutdated = true;
  askFrame();
}

function frame(now) {
  frameIsAsked = false;
  const sinceLast = now - frameAt;
  const elapsed = Math.min(50, sinceLast || 16);
  frameAt = now;
  noticeSlowness(sinceLast);

  const isPaused = hovered || pointers.size > 0 || now - mouseMovedAt < REST;
  const isUnused = now - usedAt > SLEEP_AFTER;
  if (isPaused) pace = 0;
  else if (isUnused) pace = Math.max(0, pace - elapsed / FALLING_ASLEEP);
  else pace = Math.min(1, pace + elapsed / 800);
  clock += elapsed * pace;

  const wasMoving = isMoving;
  const viewMoves = moveView(now, elapsed);
  isMoving = viewMoves || pointers.size > 0;
  const mustDraw = viewMoves || isOutdated || changing || wasMoving !== isMoving;
  const isBreathDue = !isPaused && now - drawnAt > IDLE_FRAME;
  const isLayoutDue = layoutIsOld && performance.now() - layout.at > LAYOUT_EVERY;
  hasDrawn = mustDraw || isBreathDue || isLayoutDue;
  if (hasDrawn) {
    draw();
    drawnAt = now;
  }
  isOutdated = false;

  const isAnimated = isRotating || breathDepth > 0 || ((breathing || pulsing) && !selected);
  const isAsleep = isUnused && pace === 0;
  if (viewMoves || changing || layoutIsOld || (isAnimated && !isAsleep)) askFrame();
}

function wake() {
  usedAt = performance.now();
  askFrame();
}
for (const type of ["pointermove", "pointerdown", "wheel", "keydown", "visibilitychange"]) {
  addEventListener(type, wake, { capture: true, passive: true });
}

// A device that is slow for a while gets fewer links (drawLinks) and pixels (sharpness).
function noticeSlowness(sinceLast) {
  if (isSlow || !hasDrawn || sinceLast >= 500) return;
  const slowness = sinceLast > SLOW_FRAME ? Math.min(3, sinceLast / SLOW_FRAME) : -1;
  slowFrames = Math.max(0, slowFrames + slowness);
  isSlow = slowFrames > 20;
  if (isSlow) resize();
}

// Moves the view by one frame, and says whether it goes on.
function moveView(now, elapsed) {
  const centreMoves = glideCentre(now);
  const viewerMoves = moveViewer(now, elapsed);
  return centreMoves || viewerMoves;
}

function moveViewer(now, elapsed) {
  if (flight) return fly(now);
  if (isRotating) {
    view.lon -= elapsed * ROTATION * pace;
    return pace > 0;
  }
  if (pointers.size > 0 || Math.hypot(speed.lon, speed.lat) <= 2e-5) return false;
  turnBy(-speed.lon * elapsed, speed.lat * elapsed);
  speed.lon *= Math.exp(-elapsed / COAST);
  speed.lat *= Math.exp((-elapsed / COAST) * 3); // sooner, or it would end at a pole
  return true;
}

function turnBy(lon, lat) {
  view.lon += lon;
  view.lat = clamp(view.lat + lat, -MAX_LAT, MAX_LAT);
}

function stopMoving() {
  isRotating = false;
  flight = null;
  speed.lon = 0;
  speed.lat = 0;
}

function zoom(factor) {
  isRotating = false;
  view.distance = clamp(view.distance / factor, 0.3, 5);
  redraw();
}

function flyTo(goal) {
  stopMoving();
  goal.lat = clamp(goal.lat, -MAX_LAT, MAX_LAT);
  if (reducedMotion) {
    Object.assign(view, goal);
  } else {
    const start = { ...view };
    const fullTurn = 2 * Math.PI;
    const turns = Math.round((goal.lon - start.lon) / fullTurn);
    const shortest = goal.lon - start.lon - turns * fullTurn;
    flight = { startedAt: performance.now(), start, goal, lonChange: shortest };
  }
  redraw();
}

function fly(now) {
  const { startedAt, start, goal, lonChange } = flight;
  const part = flightPart(now - startedAt);
  view.lon = start.lon + lonChange * part;
  view.lat = start.lat + (goal.lat - start.lat) * part;
  view.distance = start.distance * (goal.distance / start.distance) ** part;
  if (part === 1) flight = null;
  return part < 1;
}

// How much of a flight or glide is done after some ms: fast at first, then slower.
const flightPart = (elapsed) => 1 - (1 - Math.min(1, elapsed / FLIGHT)) ** 3;

// Makes a position the centre, which everything turns around.
function moveCentre(goal) {
  if (reducedMotion) view.centre = goal;
  else glide = { startedAt: performance.now(), start: view.centre, goal };
  redraw();
}

function glideCentre(now) {
  if (!glide) return false;
  const part = flightPart(now - glide.startedAt);
  view.centre = between(glide.start, glide.goal, part);
  if (part === 1) glide = null;
  return part < 1;
}

// The whole cloud, with the selected topic in front.
function flyHome() {
  const { lon, lat } = selected || HOME;
  moveCentre(CLOUD_CENTRE);
  flyTo({ lon, lat, distance: HOME_DISTANCE });
}

// Turns around the whole cloud again. A viewer close to a topic stays about as far from the
// cloud's centre, instead of ending up inside the cloud.
function returnToCloud() {
  const { sinLon, cosLon, sinLat, cosLat } = turned;
  const direction = [sinLon * cosLat, sinLat, cosLon * cosLat];
  const viewer = view.centre.map((value, axis) => value + direction[axis] * view.distance);
  const distance = Math.max(view.distance, Math.min(HOME_DISTANCE, Math.hypot(...viewer)));
  moveCentre(CLOUD_CENTRE);
  flyTo({ lon: view.lon, lat: view.lat, distance });
}

// Seen from outside the cloud.
function flyToTopic(topic) {
  const distance = Math.min(view.distance, 1.25);
  flyTo({ lon: topic.lon, lat: topic.lat, distance });
}


// --------------------------------------------------------------------------------- the selection

const card = byId("card");

function element(tag, text) {
  const made = document.createElement(tag);
  if (text) made.textContent = text;
  return made;
}

function select(topic) {
  if (selected && !topic) {
    restartBreath();
    returnToCloud();
  }
  selected = topic;
  hovered = null;
  card.hidden = !topic;
  card.replaceChildren(...(topic ? [cardLink(topic), blogsButton(topic)] : []));
  if (topic && blogsOpen) showBlogs(topic);
  if (topic) moveCentre(topic.position);
  redraw();
  try {
    const page = location.pathname + location.search;
    history.replaceState(null, "", topic ? "#" + encodeURIComponent(topic.name) : page);
  } catch {
    // not allowed in a sandboxed frame
  }
}

// The name in the card is a link to the topic's page.
function cardLink(topic) {
  const link = element("a");
  link.href = pageOf(topic);
  link.title = "See the feeds of this topic";
  const count = element("span", topic.feeds.toLocaleString("en") + " feeds");
  link.append(element("h2", topic.name), count, arrow());
  return link;
}

// The icon of what leads to another page.
function arrow() {
  const icon = element("i");
  icon.className = "arrow";
  return icon;
}

const BLOGS_SHOWN = 2;
let blogsOpen = false; // stays as it is from one topic to the next

function blogsButton(topic) {
  const button = element("button");
  button.type = "button";
  button.title = "Blogs about this topic";
  button.setAttribute("aria-label", "Blogs about this topic");
  button.setAttribute("aria-expanded", String(blogsOpen));
  const icon = byId("options-button").querySelector("svg").cloneNode(true);
  button.append(element("span", "Blogs"), icon);
  button.onclick = () => {
    blogsOpen = !blogsOpen;
    button.setAttribute("aria-expanded", String(blogsOpen));
    if (blogsOpen) showBlogs(topic);
    else card.querySelector("ul")?.remove();
  };
  return button;
}

// Adds a few of the topic's blogs to its card, others each time.
async function showBlogs(topic) {
  topic.blogs ??= fetchBlogs(topic);
  const found = shuffled(await topic.blogs);
  if (selected !== topic || !blogsOpen || !found.length) return;
  const list = element("ul");
  list.append(...found.slice(0, BLOGS_SHOWN).map(blogItem));
  card.querySelector("ul")?.remove(); // selected again before they came
  card.append(list);
}

// The blogs on the topic's page: those with the most recent posts about it.
async function fetchBlogs(topic) {
  try {
    const response = await fetch(pageOf(topic));
    if (!response.ok) return [];
    const page = new DOMParser().parseFromString(await response.text(), "text/html");
    const rows = [...page.querySelectorAll(".feeds tbody tr")];
    return rows.map(readBlog).filter((blog) => /^https?:/i.test(blog.address));
  } catch {
    topic.blogs = null; // tried again the next time
    return [];
  }
}

function readBlog(row) {
  const title = row.querySelector(".title");
  return {
    name: title?.textContent.trim(),
    address: title?.getAttribute("href"),
    host: row.querySelector(".hostname")?.textContent.trim().replace(/^www\./, ""),
  };
}

function blogItem({ name, address, host }) {
  const link = element("a");
  link.href = address;
  link.rel = "nofollow";
  link.title = name;
  const title = element("b", name);
  title.dir = "auto";
  link.append(title, element("span", host));
  const item = element("li");
  item.append(link);
  return item;
}

function shuffled(items) {
  const mixed = [...items];
  for (let i = mixed.length - 1; i > 0; i--) {
    const other = Math.floor(Math.random() * (i + 1));
    [mixed[i], mixed[other]] = [mixed[other], mixed[i]];
  }
  return mixed;
}

const isEnlarged = (topic) => topic.enlarged > 1;

// The topic at a point of the screen: the one whose name is there, as names are drawn over the
// circles, or else whose circle is there or near.
function topicAt(x, y, reach = 14) {
  return topicNamedAt(x, y) || topicCircledAt(x, y, reach);
}

function topicNamedAt(x, y) {
  let top = null;
  for (const topic of topics) {
    if (!isNameAt(topic, x, y)) continue;
    if (!top || topic.nameWanted > top.nameWanted) top = topic;
  }
  return top;
}

function isNameAt(topic, x, y) {
  if (!topic.nameWanted || topic.nameShown < 0.1 || !isInSight(topic)) return false;
  const size = nameSize(topic);
  const halfWidth = (nameWidth(topic) * size) / 2 + 3;
  return Math.abs(x - topic.x) < halfWidth && Math.abs(y - nameY(topic)) < size * 0.62;
}

// The circle seen on top at a point, or else the one with the closest edge within reach.
function topicCircledAt(x, y, reach) {
  let top = null;
  let nearest = null;
  let nearestGap = reach;
  for (const topic of topics) {
    if (!isInFront(topic) || (topic.opacity < 0.12 && !isEnlarged(topic))) continue;
    const outline = isEnlarged(topic) ? 1 : 0;
    const gap = Math.hypot(topic.x - x, topic.y - y) - dotRadius(topic) - outline;
    const weighted = isEnlarged(topic) ? gap / 2 : gap;
    if (gap <= 0) {
      if (!top || isDrawnOver(topic, top)) top = topic;
    } else if (weighted < nearestGap) {
      nearestGap = weighted;
      nearest = topic;
    }
  }
  return top || nearest;
}

// The enlarged circles are drawn over the others, and the near ones over the far ones.
function isDrawnOver(topic, other) {
  if (isEnlarged(topic) !== isEnlarged(other)) return isEnlarged(topic);
  return topic.distance < other.distance;
}


// ------------------------------------------------------------------------- the mouse and fingers

const CLICK_MOVE = 6; // px: more is a drag

let movedBy = 0; // px, since the pointer went down
let pinchGap = 0;
let draggedAt = 0;

function setHovered(topic) {
  if (topic === hovered) return;
  hovered = topic;
  canvas.classList.toggle("hit", !!topic);
  redraw();
}

// How far the dragged dots are from the viewer. Around the cloud's centre they are the nearest
// ones, which follow the pointer. Around a selected topic nothing does: the speed is the same
// from near and far.
function dragDistance() {
  const distance = selected ? HOME_DISTANCE : view.distance;
  return Math.max(0.45, distance - 0.8);
}

function drag(dx, dy, now) {
  const elapsed = Math.max(4, now - draggedAt);
  const scale = (viewport.radius * 2.9) / dragDistance();
  const lon = dx / (scale * Math.max(0.35, Math.cos(view.lat)));
  const lat = dy / scale;
  draggedAt = now;
  turnBy(-lon, lat);
  speed.lon = speed.lon * 0.6 + (lon / elapsed) * 0.4;
  speed.lat = speed.lat * 0.6 + (lat / elapsed) * 0.4;
  hovered = null;
  canvas.classList.add("drag");
  redraw();
}

function pinch() {
  const [first, second] = [...pointers.values()];
  const gap = Math.hypot(first[0] - second[0], first[1] - second[1]);
  if (pinchGap) zoom(gap / pinchGap);
  pinchGap = gap;
  speed.lon = 0;
  speed.lat = 0;
}

canvas.onpointerdown = (event) => {
  document.querySelector(".nav-menu").open = false;
  canvas.setPointerCapture(event.pointerId);
  stopMoving();
  pointers.set(event.pointerId, [event.clientX, event.clientY]);
  if (pointers.size === 1) movedBy = 0;
  pinchGap = 0;
  draggedAt = event.timeStamp;
};

canvas.onpointermove = (event) => {
  const pointer = pointers.get(event.pointerId);
  if (!pointer) {
    if (event.pointerType !== "touch") setHovered(topicAt(event.clientX, event.clientY));
    return;
  }
  const dx = event.clientX - pointer[0];
  const dy = event.clientY - pointer[1];
  pointers.set(event.pointerId, [event.clientX, event.clientY]);
  movedBy += Math.abs(dx) + Math.abs(dy);
  if (pointers.size === 1) drag(dx, dy, event.timeStamp);
  else pinch();
};

function releasePointer(event) {
  const isClick = event.type === "pointerup" && pointers.size === 1 && movedBy < CLICK_MOVE;
  const heldStill = event.timeStamp - draggedAt > 100;
  pointers.delete(event.pointerId);
  pinchGap = 0;
  canvas.classList.remove("drag");
  if (reducedMotion || heldStill) {
    speed.lon = 0;
    speed.lat = 0;
  }
  if (isClick) {
    const reach = event.pointerType === "touch" ? 20 : 14;
    select(topicAt(event.clientX, event.clientY, reach));
  }
  redraw();
}
canvas.onpointerup = releasePointer;
canvas.onpointercancel = releasePointer;

canvas.onpointerleave = () => {
  if (!hovered) return;
  hovered = null;
  redraw();
};

function zoomWithWheel(event) {
  event.preventDefault();
  const perStep = event.deltaMode ? 0.05 : 0.0016; // lines or pixels
  zoom(Math.exp(-event.deltaY * perStep));
}
canvas.addEventListener("wheel", zoomWithWheel, { passive: false });

addEventListener("pointermove", (event) => {
  if (event.target !== canvas || !topicAt(event.clientX, event.clientY, REACH)) return;
  mouseMovedAt = performance.now();
  pace = 0;
});


// ------------------------------------------------------------------- the buttons and the options

byId("zoom-in").onclick = () => zoom(1.5);
byId("zoom-out").onclick = () => zoom(1 / 1.5);
byId("go-home").onclick = flyHome;

function showOptions(on) {
  byId("options").hidden = !on;
  byId("options-button").setAttribute("aria-expanded", String(on));
}

byId("options-button").onclick = () => showOptions(byId("options").hidden);

// A click anywhere else closes them.
function closeOptions(event) {
  if (!event.target.closest?.("#tools")) showOptions(false);
}
addEventListener("pointerdown", (event) => closeOptions(event), { capture: true });

function setNames(on) {
  byId("show-names").checked = on;
  if (namesOn === on) return;
  namesOn = on;
  redraw();
}

byId("show-names").onchange = (event) => {
  namesSetByHand = true;
  setNames(event.target.checked);
};

// The names come with the first click, scroll, tap or key, unless they were set by hand.
function showNamesAtFirst(event) {
  const isOption = event.target.closest?.(".tick, #options-button");
  if (!namesSetByHand && !isOption) setNames(true);
}
for (const type of ["pointerdown", "wheel", "keydown"]) {
  addEventListener(type, showNamesAtFirst, { capture: true, passive: true });
}

byId("show-breathing").checked = breathing;
byId("show-breathing").onchange = (event) => {
  breathing = event.target.checked;
  redraw();
};

byId("show-pulses").checked = pulsing;
byId("show-pulses").onchange = (event) => {
  pulsing = event.target.checked;
  if (pulsing && !selected) restartBreath(); // the first pulse comes right away
  redraw();
};

byId("show-explainer").onchange = (event) => {
  if (event.target.checked && explainerFade) {
    explainerFade.cancel();
    explainerFade = null; // from the first line again
  }
  updateExplainer();
};

function showSlider(id, percent) {
  const slider = byId(id);
  slider.value = percent;
  slider.style.setProperty("--at", slider.value + "%");
}

// Calls `change` with the slider's new value (0-1).
function onSlide(id, change) {
  byId(id).oninput = (event) => {
    showSlider(id, event.target.value);
    change(event.target.value / 100);
    redraw();
  };
}

onSlide("roundness", (value) => {
  setRoundness(value);
  followSelected();
});
onSlide("sway", (value) => {
  swayDistance = value * LONGEST_SWAY;
});
onSlide("lines", (value) => {
  linksDrawn = value * MOST_LINKS;
});
onSlide("sharpness", (value) => {
  sharpnessByHand = value;
  resize();
});

// If the view is centred on the selected topic, or on its way there, it stays so.
function followSelected() {
  if (!selected) return;
  const centre = glide ? glide.goal : view.centre;
  const isOnTopic = centre.some((coordinate) => coordinate !== 0);
  if (!isOnTopic) return; // back home, with the topic still selected
  if (glide) glide.goal = selected.position;
  else view.centre = selected.position;
}


// --------------------------------------------------------------------------------- the search box

const MATCHES_SHOWN = 6;

const search = byId("search");
const matchList = byId("matches");
let matches = [];
let current = 0; // the index of the match that Enter takes

// Exact matches first, then those starting with the text, then the others.
function matchRank(topic, text) {
  if (topic.name === text) return 0;
  return topic.name.startsWith(text) ? 1 : 2;
}

function findMatches(text) {
  if (!text) return [];
  return [...topics, ...otherTopics]
    .filter((topic) => topic.name.includes(text))
    .sort((a, b) => matchRank(a, text) - matchRank(b, text) || b.feeds - a.feeds)
    .slice(0, MATCHES_SHOWN);
}

const isOnMap = (topic) => topicsByName.has(topic.name);

function matchItem(topic, index) {
  const item = element("li");
  item.id = "match" + index;
  item.setAttribute("role", "option");
  const count = topic.feeds.toLocaleString("en");
  item.append(topic.name, element("span", count));
  if (!isOnMap(topic)) item.lastChild.append(arrow());
  item.onpointerdown = (event) => event.preventDefault(); // keeps the focus in the box
  item.onclick = () => takeMatch(topic);
  return item;
}

function updateMatches() {
  const text = search.value.trim().toLowerCase().replace(/\s+/g, "-");
  matches = findMatches(text);
  matchList.replaceChildren(...matches.map(matchItem));
  matchList.hidden = !matches.length;
  search.setAttribute("aria-expanded", String(matches.length > 0));
  markCurrent(0);
}

function markCurrent(index) {
  current = index;
  [...matchList.children].forEach((item, i) => {
    item.classList.toggle("on", i === current);
    item.setAttribute("aria-selected", String(i === current));
  });
  if (matches.length) search.setAttribute("aria-activedescendant", "match" + current);
  else search.removeAttribute("aria-activedescendant");
}

function closeMatches() {
  matchList.hidden = true;
  search.setAttribute("aria-expanded", "false");
}

function takeMatch(topic) {
  search.value = "";
  matches = [];
  closeMatches();
  search.blur();
  if (!isOnMap(topic)) {
    location.href = pageOf(topic);
    return;
  }
  select(topic);
  flyToTopic(topic);
}

search.oninput = updateMatches;
search.onfocus = updateMatches;
search.onblur = closeMatches;
search.onkeydown = (event) => {
  const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
  if (step && matches.length) {
    event.preventDefault();
    markCurrent((current + step + matches.length) % matches.length);
  } else if (event.key === "Enter" && matches.length) {
    takeMatch(matches[current]);
  } else if (event.key === "Escape" && search.value) {
    event.stopPropagation();
    search.value = "";
    updateMatches();
  }
};


// -------------------------------------------------------------------- the keyboard, and the start

const ARROWS = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] };

addEventListener("keydown", (event) => {
  if (event.key === "Escape") {
    select(null);
    flyHome();
  }
  const arrow = ARROWS[event.key];
  if (!arrow || event.target.tagName === "INPUT") return;
  stopMoving();
  turnBy(arrow[0] * 0.1, arrow[1] * 0.1);
  redraw();
});

addEventListener("resize", resize);

// The names measured and painted before the font arrived are done again.
function forgetNames() {
  pictures.clear();
  for (const topic of topics) topic.nameWidths = {};
  layout.at = -Infinity;
  redraw();
}
const fonts = [LIGHT, HEAVY].map((weight) => document.fonts.load(`${weight} 20px Map`));
Promise.all(fonts).then(forgetNames, () => {});

// The topic named in the address: topics#hiking.
function topicInAddress() {
  try {
    return topicsByName.get(decodeURIComponent(location.hash.slice(1)));
  } catch {
    return undefined; // not a valid address
  }
}

resize();
const firstTopic = topicInAddress();
if (firstTopic) {
  setNames(true);
  select(firstTopic);
  flyToTopic(firstTopic);
}
