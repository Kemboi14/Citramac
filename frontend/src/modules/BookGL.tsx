import { useEffect, useRef } from "react";
import * as THREE from "three";

// The manual's open spread drawn in 3D, so a turning leaf bends like paper:
// it lifts from the spine in a curve, its lower corner leading, and lands
// flat on the other side. Flat pages stay pixel-sharp: the camera is set so
// the book plane maps one page unit to `pageW` CSS pixels.

const H = 297 / 210; // page height in page widths
const PAD = 1.3; // canvas margin around the book, room for the lifting leaf
const FOV = 20;
const COLS = 48;
const ROWS = 10;

const glSrc = (n: number) =>
  n === 0 ? "/manual/gl-blank.webp" : `/manual/gl-${String(n).padStart(2, "0")}.webp`;

export function webglAvailable(): boolean {
  try {
    const c = document.createElement("canvas");
    return !!(c.getContext("webgl2") || c.getContext("webgl"));
  } catch {
    return false;
  }
}

type Turn = { dir: "next" | "prev"; go: boolean } | null;

export function BookGL({
  pageW,
  pageCount,
  left,
  right,
  leaf,
  turn,
  turnMs,
}: {
  pageW: number;
  /** The last page, so warming the cache stops at the back cover. */
  pageCount: number;
  /** Pages lying flat (under the leaf during a turn). */
  left: number | null;
  right: number | null;
  /** The turning leaf's faces: front is what shows before the turn. */
  leaf: { front: number | null; back: number | null } | null;
  turn: Turn;
  turnMs: number;
}) {
  const host = useRef<HTMLDivElement>(null);
  const api = useRef<ReturnType<typeof build> | null>(null);

  useEffect(() => {
    const el = host.current;
    if (!el) return;
    api.current = build(el, pageCount);
    return () => {
      api.current?.dispose();
      api.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- built once; the page count is fixed.
  }, []);

  useEffect(() => {
    api.current?.resize(pageW);
  }, [pageW]);

  useEffect(() => {
    api.current?.setPages(left, right, leaf, turn?.dir ?? null);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the leaf's faces, not its object identity.
  }, [left, right, leaf?.front, leaf?.back, turn?.dir]);

  useEffect(() => {
    if (turn?.go) api.current?.play(turnMs);
  }, [turn?.go, turnMs]);

  return (
    <div
      ref={host}
      aria-hidden
      className="pointer-events-none absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2"
      style={{ width: pageW * 2 * PAD, height: pageW * H * PAD }}
    />
  );
}

function gradientTexture(stops: [number, string][]) {
  const c = document.createElement("canvas");
  c.width = 256;
  c.height = 1;
  const g = c.getContext("2d")!;
  const grad = g.createLinearGradient(0, 0, 256, 0);
  for (const [at, color] of stops) grad.addColorStop(at, color);
  g.fillStyle = grad;
  g.fillRect(0, 0, 256, 1);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

function build(el: HTMLDivElement, pageCount: number) {
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.setClearColor(0x000000, 0);
  el.appendChild(renderer.domElement);
  renderer.domElement.style.width = "100%";
  renderer.domElement.style.height = "100%";
  const maxAniso = renderer.capabilities.getMaxAnisotropy();

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(FOV, 2 / H, 0.1, 100);
  camera.position.set(0, 0, (H * PAD) / (2 * Math.tan(THREE.MathUtils.degToRad(FOV / 2))));
  camera.lookAt(0, 0, 0);

  // Textures: a small cache of decoded pages near the reader.
  const loader = new THREE.TextureLoader();
  const cache = new Map<number, THREE.Texture>();
  const mirrored = new Map<number, THREE.Texture>();
  const pending = new Map<number, Promise<THREE.Texture>>();
  const load = (n: number) => {
    const hit = cache.get(n);
    if (hit) return Promise.resolve(hit);
    let p = pending.get(n);
    if (!p) {
      p = new Promise<THREE.Texture>((done) => {
        loader.load(glSrc(n), (t) => {
          t.colorSpace = THREE.SRGBColorSpace;
          t.anisotropy = maxAniso;
          t.minFilter = THREE.LinearMipmapLinearFilter;
          t.generateMipmaps = true;
          cache.set(n, t);
          pending.delete(n);
          done(t);
        });
      });
      pending.set(n, p);
    }
    return p;
  };
  const back = (n: number) => {
    let m = mirrored.get(n);
    const t = cache.get(n);
    if (!m && t) {
      m = t.clone();
      m.wrapS = THREE.RepeatWrapping;
      m.repeat.x = -1;
      m.needsUpdate = true;
      mirrored.set(n, m);
    }
    return m;
  };
  const trim = (keep: Set<number>) => {
    for (const [n, t] of cache) {
      if (keep.has(n) || cache.size <= 8) continue;
      t.dispose();
      mirrored.get(n)?.dispose();
      cache.delete(n);
      mirrored.delete(n);
    }
  };

  // Flat pages.
  const flatGeo = new THREE.PlaneGeometry(1, H);
  const leftMat = new THREE.MeshBasicMaterial({ color: 0xffffff });
  const rightMat = new THREE.MeshBasicMaterial({ color: 0xffffff });
  const leftPage = new THREE.Mesh(flatGeo, leftMat);
  const rightPage = new THREE.Mesh(flatGeo, rightMat);
  leftPage.position.x = -0.5;
  rightPage.position.x = 0.5;
  scene.add(leftPage, rightPage);

  // Shadow the lifting leaf casts on the page it uncovers.
  const castTex = gradientTexture([
    [0, "rgba(0,0,0,0.55)"],
    [0.5, "rgba(0,0,0,0.18)"],
    [1, "rgba(0,0,0,0)"],
  ]);
  const castMat = new THREE.MeshBasicMaterial({
    map: castTex,
    transparent: true,
    opacity: 0,
    depthWrite: false,
  });
  const cast = new THREE.Mesh(new THREE.PlaneGeometry(1, H), castMat);
  cast.position.z = 0.002;
  scene.add(cast);

  // The leaf: a finely divided sheet bent every frame.
  const leafGeo = new THREE.PlaneGeometry(1, H, COLS, ROWS);
  leafGeo.translate(0.5, 0, 0);
  const base = Float32Array.from(leafGeo.attributes.position.array as Float32Array);
  const colors = new Float32Array((COLS + 1) * (ROWS + 1) * 3).fill(1);
  leafGeo.setAttribute("color", new THREE.BufferAttribute(colors, 3));
  const frontMat = new THREE.MeshBasicMaterial({ side: THREE.FrontSide, vertexColors: true });
  const backMat = new THREE.MeshBasicMaterial({ side: THREE.BackSide, vertexColors: true });
  const leafGroup = new THREE.Group();
  leafGroup.add(new THREE.Mesh(leafGeo, frontMat), new THREE.Mesh(leafGeo, backMat));
  leafGroup.position.z = 0.004;
  leafGroup.visible = false;
  scene.add(leafGroup);

  const light = new THREE.Vector3(0.25, 0.35, 0.9).normalize();
  const normal = new THREE.Vector3();
  let dir: "next" | "prev" | null = null;

  /** Bend the leaf for progress t (0 = start side, 1 = landed). */
  const pose = (t: number) => {
    const pos = leafGeo.attributes.position.array as Float32Array;
    const lift = Math.sin(Math.PI * t);
    const m = dir === "prev" ? -1 : 1;
    const theta = dir === "prev" ? Math.PI * (1 - t) : Math.PI * t;
    const ds = 1 / COLS;
    for (let r = 0; r <= ROWS; r++) {
      const y = base[r * (COLS + 1) * 3 + 1];
      const corner = -y / H + 0.5; // 0 at top, 1 at bottom: the bottom corner leads
      let x = 0;
      let z = 0;
      for (let c = 0; c <= COLS; c++) {
        const i = (r * (COLS + 1) + c) * 3;
        if (c > 0) {
          const s = (c - 0.5) / COLS;
          // The free edge lags behind the spine (paper drags through air),
          // the lower corner runs ahead.
          let phi = theta + m * lift * (-1.05 * s + 0.55 * s * corner);
          phi = Math.min(Math.PI, Math.max(0, phi));
          x += Math.cos(phi) * ds;
          z += Math.sin(phi) * ds;
        }
        pos[i] = x;
        pos[i + 1] = y;
        pos[i + 2] = z;
      }
    }
    leafGeo.attributes.position.needsUpdate = true;
    leafGeo.computeVertexNormals();
    // Shade by how each part of the sheet faces the light.
    const nrm = leafGeo.attributes.normal.array as Float32Array;
    for (let v = 0; v < colors.length; v += 3) {
      normal.set(nrm[v], nrm[v + 1], nrm[v + 2]);
      const shade = Math.min(1, 0.6 + 0.44 * Math.abs(normal.dot(light)));
      colors[v] = colors[v + 1] = colors[v + 2] = shade;
    }
    leafGeo.attributes.color.needsUpdate = true;
    castMat.opacity = 0.35 * lift;
  };

  const render = () => renderer.render(scene, camera);

  let raf = 0;
  const play = (ms: number) => {
    cancelAnimationFrame(raf);
    const start = performance.now();
    const step = (now: number) => {
      const k = Math.min(1, (now - start) / ms);
      const t = k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2;
      pose(t);
      render();
      if (k < 1) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
  };

  const apply = (mat: THREE.MeshBasicMaterial, tex: THREE.Texture | undefined) => {
    mat.map = tex ?? null;
    mat.color.set(0xffffff);
    mat.needsUpdate = true;
  };

  let seq = 0;
  const setPages = (
    l: number | null,
    r: number | null,
    lf: { front: number | null; back: number | null } | null,
    d: "next" | "prev" | null,
  ) => {
    const my = ++seq;
    dir = d;
    const want = [l, r, lf?.front ?? null, lf?.back ?? null].filter((n): n is number => n !== null);
    Promise.all(want.map(load)).then(() => {
      if (my !== seq) return;
      leftPage.visible = l !== null;
      rightPage.visible = r !== null;
      if (l !== null) apply(leftMat, cache.get(l));
      if (r !== null) apply(rightMat, cache.get(r));
      if (lf && d) {
        // Next: front side shows the right page now; the back lands on the left.
        // Prev: the leaf starts on the left, seen from its back.
        const f = d === "next" ? lf.front : lf.back;
        const b = d === "next" ? lf.back : lf.front;
        if (f !== null) apply(frontMat, cache.get(f));
        else frontMat.map = null;
        if (b !== null) apply(backMat, back(b));
        else backMat.map = null;
        frontMat.visible = f !== null;
        backMat.visible = b !== null;
        cast.position.x = d === "next" ? 0.5 : -0.5;
        cast.scale.x = d === "next" ? 1 : -1;
        leafGroup.visible = true;
        pose(0);
      } else {
        leafGroup.visible = false;
        castMat.opacity = 0;
      }
      render();
      trim(new Set(want));
      // Warm the next spreads so turning never waits.
      if (!want.length) return;
      const edge = Math.max(...want);
      for (const n of [edge + 1, edge + 2, Math.min(...want) - 1, Math.min(...want) - 2])
        if (n >= 1 && n <= pageCount) void load(n);
    });
  };

  const resize = (pageW: number) => {
    // Sharp on high-density screens, but never a canvas too big for the GPU.
    const cssW = pageW * 2 * PAD;
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 4096 / cssW));
    renderer.setSize(cssW, pageW * H * PAD, false);
    render();
  };

  const dispose = () => {
    cancelAnimationFrame(raf);
    for (const t of cache.values()) t.dispose();
    for (const t of mirrored.values()) t.dispose();
    castTex.dispose();
    flatGeo.dispose();
    leafGeo.dispose();
    castMat.dispose();
    leftMat.dispose();
    rightMat.dispose();
    frontMat.dispose();
    backMat.dispose();
    renderer.dispose();
    renderer.domElement.remove();
  };

  return { setPages, play, resize, dispose };
}
