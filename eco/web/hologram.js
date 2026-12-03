const TAU = Math.PI * 2;
const INITIAL_YAW = -0.23;
const INITIAL_PITCH = 0.16;
const HEAD = {y:0.35, width:0.72, height:0.68, depth:0.57, curve:0.76};
const PHASES = {
  idle: {ink:"111, 224, 220", pulse:0},
  starting: {ink:"112, 194, 255", pulse:1.5},
  listening: {ink:"106, 232, 255", pulse:2},
  thinking: {ink:"159, 163, 255", pulse:2.6},
  speaking: {ink:"135, 255, 207", pulse:3.8},
  paused: {ink:"145, 177, 195", pulse:0},
};

function signedPower(value, exponent) {
  return Math.sign(value) * Math.abs(value) ** exponent;
}

// Meshes are stored in model coordinates and projected from the current viewing angle.
function shell({y, width, height, depth, curve}, bands, slices, light) {
  const vertices = Array.from({length:bands + 1}, (_, row) => {
    const latitude = Math.PI * (row / bands - 0.5);
    const radius = signedPower(Math.cos(latitude), curve);
    return Array.from({length:slices}, (_, column) => {
      const longitude = column / slices * TAU;
      return [
        width * radius * signedPower(Math.sin(longitude), curve),
        y + height * signedPower(Math.sin(latitude), curve),
        depth * radius * signedPower(Math.cos(longitude), curve),
      ];
    });
  });
  return vertices.slice(0, -1).flatMap((row, index) => row.map((point, column) => {
    const next = (column + 1) % slices;
    return {points:[point, row[next], vertices[index + 1][next], vertices[index + 1][column]], light};
  }));
}

const MODEL = [
  ...shell(HEAD, 12, 22, 1),
  ...shell({y:-0.48, width:0.41, height:0.048, depth:0.34, curve:0.60}, 3, 18, 1.2),
  ...shell({y:-0.68, width:0.62, height:0.115, depth:0.40, curve:0.80}, 5, 20, 0.68),
];

function projector(width, height, yaw, pitch, lift = 0) {
  const scale = Math.min(width / 2.58, height / 2.68);
  const cy = Math.cos(yaw), sy = Math.sin(yaw);
  const cp = Math.cos(pitch), sp = Math.sin(pitch);
  return ([x, y, z]) => {
    const turnedX = x * cy + z * sy;
    const turnedZ = z * cy - x * sy;
    const raisedY = y + lift;
    const depth = raisedY * sp + turnedZ * cp;
    const perspective = 5 / (5 - depth);
    return [
      width * 0.5 + turnedX * scale * perspective,
      height * 0.46 - (raisedY * cp - turnedZ * sp) * scale * perspective,
      depth,
    ];
  };
}

function path(context, points, close = true) {
  context.beginPath();
  context.moveTo(points[0][0], points[0][1]);
  for (let index = 1; index < points.length; index += 1) {
    context.lineTo(points[index][0], points[index][1]);
  }
  if (close) context.closePath();
}

function loop(radius, y, angle = 0, sweep = TAU) {
  return Array.from({length:49}, (_, index) => {
    const a = angle + index * sweep / 48;
    return [radius * Math.cos(a), y, radius * Math.sin(a)];
  });
}

function roundedPlate(cx, cy, width, height, radius) {
  return [[1, 1], [-1, 1], [-1, -1], [1, -1]].flatMap(([x, y], corner) =>
    Array.from({length:5}, (_, step) => {
      const angle = (corner + step / 4) * Math.PI / 2;
      return [
        cx + x * (width / 2 - radius) + Math.cos(angle) * radius,
        cy + y * (height / 2 - radius) + Math.sin(angle) * radius,
      ];
    }));
}

function faceSurface(x, y) {
  const power = 2 / HEAD.curve;
  const available = 1 - (Math.abs(x) / HEAD.width) ** power - (Math.abs(y - HEAD.y) / HEAD.height) ** power;
  return [x, y, HEAD.depth * Math.max(0, available) ** (1 / power) + 0.025];
}

const VISOR = roundedPlate(0, 0.38, 1.07, 0.50, 0.17).map(([x, y]) => faceSurface(x, y));
const EMBLEM = [[0, 0.84], [0.057, 0.765], [0, 0.69], [-0.057, 0.765]]
  .map(([x, y]) => faceSurface(x, y));

function drawAvatar(ctx, width, height, yaw, pitch, phase, time) {
  const {ink, pulse} = PHASES[phase];
  const color = (alpha) => `rgba(${ink}, ${alpha})`;
  const rhythm = pulse ? (1 + Math.sin(time * pulse)) / 2 : 0;
  const project = projector(width, height, yaw, pitch, pulse ? Math.sin(time * 2) * 0.035 : 0);
  const floor = projector(width, height, 0, 0.34);

  ctx.clearRect(0, 0, width, height);
  ctx.lineWidth = 1;
  ctx.lineJoin = "round";

  // Draw the projection cone below the mesh so it stays behind the silhouette.
  const beam = ctx.createLinearGradient(0, height * 0.17, 0, height * 0.92);
  beam.addColorStop(0, color(0));
  beam.addColorStop(0.65, color(0.10));
  beam.addColorStop(1, color(0.27 + rhythm * 0.13));
  ctx.fillStyle = beam;
  path(ctx, [floor([-0.62, -1.04, 0]), floor([-0.93, 0.80, 0]),
             floor([0.93, 0.80, 0]), floor([0.62, -1.04, 0])]);
  ctx.fill();
  for (const [radius, alpha] of [[1.11, 0.19], [0.97, 0.26], [0.81, 0.66], [0.63, 0.37], [0.39, 0.18]]) {
    ctx.strokeStyle = color(alpha);
    path(ctx, loop(radius, -1.04).map(floor));
    ctx.stroke();
  }
  ctx.strokeStyle = color(0.92);
  ctx.lineWidth = 2.2;
  ctx.shadowBlur = 11;
  ctx.shadowColor = color(0.78);
  path(ctx, loop(0.81, -1.04, time * (pulse ? 1.2 : 0) + 0.45, 1.6).map(floor), false);
  ctx.stroke();
  ctx.shadowBlur = 0;

  const faces = MODEL.map(({points, light}) => {
    const shape = points.map(project);
    const depth = shape.reduce((sum, p) => sum + p[2], 0) / shape.length;
    const [x, y] = shape[0];
    const tint = Math.max(0, 0.4 + depth * 0.4 + (0.5 - y / height) * 0.55 + (0.5 - x / width) * 0.38) * light;
    return {shape, depth, tint};
  }).sort((a, b) => a.depth - b.depth);
  ctx.lineWidth = 0.7;
  for (const {shape, tint} of faces) {
    ctx.fillStyle = `rgba(${10 + Math.round(tint * 24)}, ${25 + Math.round(tint * 86)}, ${45 + Math.round(tint * 101)}, 0.95)`;
    ctx.strokeStyle = color(0.10 + tint * 0.26);
    path(ctx, shape);
    ctx.fill();
    ctx.stroke();
  }

  const front = Math.cos(yaw);
  if (front > 0.27) {
    const visor = ctx.createLinearGradient(0, height * 0.25, 0, height * 0.62);
    visor.addColorStop(0, "#1d5466");
    visor.addColorStop(0.45, "#081824");
    visor.addColorStop(1, "#0b2936");
    ctx.fillStyle = visor;
    ctx.strokeStyle = color(0.77);
    ctx.lineWidth = 1.5;
    path(ctx, VISOR.map(project));
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = color(0.96);
    ctx.shadowColor = color(0.71);
    ctx.shadowBlur = 12;
    for (const side of [-1, 1]) {
      const eyeHeight = phase === "paused" ? 0.047 : 0.093 + rhythm * 0.023;
      path(ctx, roundedPlate(side * 0.22, 0.43, 0.135, eyeHeight, eyeHeight / 2)
        .map(([x, y]) => project(faceSurface(x, y))));
      ctx.fill();
    }
    path(ctx, EMBLEM.map(project));
    ctx.fill();
    ctx.shadowBlur = 0;
    ctx.strokeStyle = color(0.85);
    ctx.lineWidth = 2;
    ctx.lineCap = "round";
    if (phase === "speaking") {
      for (let index = -2; index <= 2; index += 1) {
        const x = index * 0.044;
        const amplitude = 0.022 + 0.016 * Math.cos(time * 10 + index * 1.15);
        path(ctx, [[x, 0.26 - amplitude], [x, 0.26 + amplitude]]
          .map(([px, py]) => project(faceSurface(px, py))), false);
        ctx.stroke();
      }
    } else {
      path(ctx, [[-0.075, 0.26], [0.075, 0.26]].map(([x, y]) => project(faceSurface(x, y))), false);
      ctx.stroke();
    }
  }
  ctx.lineCap = "butt";

  // A short orbit segment gives the hologram visible depth around its collar.
  ctx.lineWidth = 1;
  ctx.strokeStyle = color(0.34 + rhythm * 0.32);
  path(ctx, loop(0.83, -0.49, 0.16 + time * (pulse ? 0.9 : 0), 2.72).map(floor), false);
  ctx.stroke();
}

export function createHologram(figure) {
  const view = figure.querySelector("[data-hologram-view]");
  const canvas = figure.querySelector("[data-hologram]");
  let ctx;
  try { ctx = canvas.getContext("2d"); } catch { /* A disabled canvas can use the crest. */ }
  if (!ctx) {
    figure.dataset.hologramRenderer = "static";
    view.removeAttribute("tabindex");
    view.removeAttribute("aria-label");
    return {show() {}, hide() {}, setPhase() {}};
  }

  const motion = matchMedia("(prefers-reduced-motion: reduce)");
  let shown = false;
  let phase = "idle";
  let yaw = INITIAL_YAW, pitch = INITIAL_PITCH;
  let frame = 0, last = 0, elapsed = 0;
  let drag;
  figure.dataset.hologramRenderer = "canvas";

  function draw() {
    const width = view.clientWidth, height = view.clientHeight;
    if (!width || !height) return;
    const ratio = Math.min(devicePixelRatio || 1, 2);
    const pixelsWide = Math.round(width * ratio), pixelsHigh = Math.round(height * ratio);
    if (canvas.width !== pixelsWide || canvas.height !== pixelsHigh) {
      canvas.width = pixelsWide;
      canvas.height = pixelsHigh;
    }
    ctx.setTransform(pixelsWide / width, 0, 0, pixelsHigh / height, 0, 0);
    drawAvatar(ctx, width, height, yaw, pitch, phase, motion.matches ? 0 : elapsed);
  }

  function tick(time) {
    frame = 0;
    if (!shown || document.hidden) return;
    if (last === 0 || time - last >= 33) {
      if (last) elapsed += Math.min(time - last, 100) / 1000;
      last = time;
      draw();
    }
    if (!motion.matches && !drag && PHASES[phase].pulse) frame = requestAnimationFrame(tick);
  }

  function repaint() {
    if (!shown || document.hidden) return;
    if (frame) cancelAnimationFrame(frame);
    last = 0;
    frame = requestAnimationFrame(tick);
  }

  function rotate(horizontal, vertical) {
    yaw = (yaw + horizontal) % TAU;
    pitch = Math.min(0.66, Math.max(-0.42, pitch + vertical));
    repaint();
  }

  view.addEventListener("pointerdown", (event) => {
    if (!shown || !event.isPrimary || event.button !== 0) return;
    drag = {id:event.pointerId, x:event.clientX, y:event.clientY};
    view.setPointerCapture(event.pointerId);
  });
  view.addEventListener("pointermove", (event) => {
    if (drag?.id !== event.pointerId) return;
    rotate((event.clientX - drag.x) * 0.014, (event.clientY - drag.y) * 0.010);
    drag.x = event.clientX;
    drag.y = event.clientY;
  });
  view.addEventListener("lostpointercapture", (event) => {
    if (drag?.id !== event.pointerId) return;
    drag = null;
    repaint();
  });
  view.addEventListener("keydown", (event) => {
    const angles = {ArrowLeft:[-0.18, 0], ArrowRight:[0.18, 0], ArrowUp:[0, -0.14], ArrowDown:[0, 0.14]};
    if (event.key === "Home") {
      yaw = INITIAL_YAW;
      pitch = INITIAL_PITCH;
      repaint();
    } else if (Object.hasOwn(angles, event.key)) {
      rotate(...angles[event.key]);
    } else return;
    event.preventDefault();
  });
  if ("ResizeObserver" in window) new ResizeObserver(repaint).observe(view);
  else window.addEventListener("resize", repaint);
  motion.addEventListener("change", repaint);

  return {
    show() {
      shown = true;
      yaw = INITIAL_YAW;
      pitch = INITIAL_PITCH;
      elapsed = 0;
      repaint();
    },
    hide() {
      shown = false;
      drag = null;
      if (frame) cancelAnimationFrame(frame);
      frame = 0;
      phase = "idle";
    },
    setPhase(next) {
      phase = next;
      elapsed = 0;
      repaint();
    },
  };
}
