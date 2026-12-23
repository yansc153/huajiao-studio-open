/* Shared Plan-A Three.js Studio Rig & Mold Plugin Registry.
 * Wave 2 molds call window.registerMold3D(templateId, { mount(studio, props, cues), seek(t, duration) }).
 */
(function () {
  const DEFAULT_MT = {
    anticipation_s: 0.08,
    spring_overshoot: { freq: 14.5, damp: 0.50 },
    stagger_s: 0.055,
    enter_exit_ratio: 0.70,
    follow_through_s: 0.06,
  };

  const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v));
  const smoothstep = (x) => { x = clamp(x); return x * x * (3 - 2 * x); };
  const expoOut = (x) => { x = clamp(x); return x >= 1 ? 1 : 1 - Math.pow(2, -9.2 * x); };
  const prog = (t, a, d = 0.4) => clamp((t - a) / Math.max(0.05, d));

  function springCrit(dt, freq = DEFAULT_MT.spring_overshoot.freq, damp = DEFAULT_MT.spring_overshoot.damp) {
    if (dt <= 0) return 0;
    const w0 = freq;
    const wd = w0 * Math.sqrt(Math.max(0.01, 1 - damp * damp));
    const env = Math.exp(-damp * w0 * dt);
    return 1 - env * (Math.cos(wd * dt) + (damp * w0 / wd) * Math.sin(wd * dt));
  }

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  const PLAN_A_DEFAULT_PALETTE = {
    blue: '#2B4D8A',
    paper: '#DDD4C0',
    dark: '#222220',
    coral: '#CF623B',
    amber: '#E5B633',
    ink: '#1B1A18',
  };

  const registry = {};
  window.__ED3D_MOLDS__ = registry;

  window.registerMold3D = function registerMold3D(templateId, moldDef) {
    if (!templateId || !moldDef || typeof moldDef.mount !== 'function') {
      throw new Error('registerMold3D requires (templateId, { mount(studio, props, cues), seek(t, duration) })');
    }
    registry[templateId] = moldDef;
  };

  window.__mountMold3D = function mountMold3D(templateId, studio, props, cues) {
    const mold = registry[templateId];
    if (!mold) {
      throw new Error('Unknown or unregistered 3D mold: ' + String(templateId));
    }
    const mounted = mold.mount(studio, props || {}, cues || []);
    if (mounted && typeof mounted.seek === 'function') {
      return mounted;
    }
    if (typeof mold.seek === 'function') {
      return { seek: (t, dur) => mold.seek(t, dur, studio) };
    }
    throw new Error('3D mold did not provide seek(t, duration): ' + String(templateId));
  };

  function makeRoundedBox(w, h, d, radius = 0.08, bevelSegs = 4) {
    const r = Math.min(radius, w * 0.22, h * 0.22, d * 0.22);
    const bw = Math.max(0.02, w - 2 * r);
    const bh = Math.max(0.02, h - 2 * r);
    const shape = new THREE.Shape();
    const x = -bw / 2;
    const y = -bh / 2;
    shape.moveTo(x, y + r);
    shape.lineTo(x, y + bh - r);
    shape.quadraticCurveTo(x, y + bh, x + r, y + bh);
    shape.lineTo(x + bw - r, y + bh);
    shape.quadraticCurveTo(x + bw, y + bh, x + bw, y + bh - r);
    shape.lineTo(x + bw, y + r);
    shape.quadraticCurveTo(x + bw, y, x + bw - r, y);
    shape.lineTo(x + r, y);
    shape.quadraticCurveTo(x, y, x, y + r);
    const geo = new THREE.ExtrudeGeometry(shape, {
      depth: Math.max(0.02, d - 2 * r),
      bevelEnabled: true,
      bevelSegments: bevelSegs,
      steps: 1,
      bevelSize: r,
      bevelThickness: r,
    });
    geo.center();
    return geo;
  }

  function matteMat(hex, optsOrRoughness = 0.52, metalnessArg = 0.06) {
    if (optsOrRoughness && typeof optsOrRoughness === 'object') {
      const o = optsOrRoughness;
      const params = {
        color: hex,
        roughness: o.roughness !== undefined ? o.roughness : 0.48,
        metalness: o.metalness !== undefined ? o.metalness : 0.06,
      };
      if (o.emissive !== undefined) params.emissive = o.emissive;
      if (o.emissiveIntensity !== undefined) params.emissiveIntensity = o.emissiveIntensity;
      if (o.transparent !== undefined) params.transparent = o.transparent;
      if (o.opacity !== undefined) params.opacity = o.opacity;
      return new THREE.MeshStandardMaterial(params);
    }
    return new THREE.MeshStandardMaterial({
      color: hex,
      roughness: optsOrRoughness,
      metalness: metalnessArg,
    });
  }

  function makeCanvasLabel(lines, opts = {}) {
    const w = opts.width || 512;
    const h = opts.height || 640;
    const bg = opts.bg || '#EAE2D1';
    const border = opts.border || '#1B1A18';
    const borderW = opts.borderWidth !== undefined ? opts.borderWidth : 18;
    const headerBg = opts.headerBg || null;
    const headerText = opts.headerText || '';
    const headerColor = opts.headerColor || '#FFFDF8';
    const accent = opts.accent || '#CF623B';

    const cc = document.createElement('canvas');
    cc.width = w;
    cc.height = h;
    const g = cc.getContext('2d');
    if (!g) throw new Error('Failed to acquire 2D context for makeCanvasLabel');

    g.fillStyle = bg;
    g.fillRect(0, 0, w, h);
    if (borderW > 0) {
      g.strokeStyle = border;
      g.lineWidth = borderW;
      g.strokeRect(borderW / 2, borderW / 2, w - borderW, h - borderW);
    }
    if (headerBg) {
      g.fillStyle = headerBg;
      g.fillRect(borderW, borderW, w - borderW * 2, 92);
      if (headerText) {
        g.fillStyle = headerColor;
        g.font = '900 42px EdMono, sans-serif';
        g.fillText(String(headerText), 42, 78);
      }
    }
    const list = Array.isArray(lines) ? lines : [String(lines || '')];
    list.forEach((entry, idx) => {
      if (entry && typeof entry === 'object') {
        g.fillStyle = entry.color || '#1B1A18';
        g.font = entry.font || (idx === 0 ? '900 58px EdHeavy, sans-serif' : '600 36px EdSemi, sans-serif');
        const x = entry.x !== undefined ? entry.x : 42;
        const y = entry.y !== undefined ? entry.y : (headerBg ? 238 + idx * 92 : 140 + idx * 80);
        const maxW = entry.maxWidth !== undefined ? entry.maxWidth : (w - x - 42);
        g.fillText(String(entry.text || ''), x, y, maxW);
      } else {
        g.fillStyle = idx === 0 ? '#1B1A18' : '#4A463E';
        g.font = idx === 0 ? '900 58px EdHeavy, sans-serif' : '600 36px EdSemi, sans-serif';
        const y = headerBg ? 238 + idx * 92 : 140 + idx * 80;
        g.fillText(String(entry || ''), 42, y, w - 84);
      }
    });
    if (opts.decorBars !== false && headerBg) {
      g.fillStyle = '#BBAE96';
      g.fillRect(42, h - 228, w - 84, 6);
      g.fillRect(42, h - 184, Math.round(w * 0.60), 6);
      g.fillStyle = accent;
      g.fillRect(42, h - 130, 148, 20);
    }
    const tex = new THREE.CanvasTexture(cc);
    if (THREE.sRGBEncoding !== undefined) tex.encoding = THREE.sRGBEncoding;
    tex.needsUpdate = true;
    return { canvas: cc, ctx: g, texture: tex };
  }

  function createStudio(canvas, cfg) {
    if (!canvas) {
      throw new Error('createStudio requires a valid <canvas> element');
    }
    if (typeof THREE === 'undefined' || !THREE.WebGLRenderer) {
      throw new Error('Three.js runtime missing');
    }

    const width = cfg.width || 1080;
    const height = cfg.height || 1440;
    const chassis = cfg.chassis || 'paper';
    const palette = Object.assign({}, PLAN_A_DEFAULT_PALETTE, cfg.palette || {});
    const mt = Object.assign({}, DEFAULT_MT, cfg.motion_tokens || {});

    const renderer = new THREE.WebGLRenderer({
      canvas,
      antialias: true,
      alpha: true,
      preserveDrawingBuffer: true,
    });
    const gl = renderer.getContext ? renderer.getContext() : null;
    if (!gl || (typeof gl.isContextLost === 'function' && gl.isContextLost())) {
      throw new Error('WebGL context unavailable or lost during studio initialization');
    }
    canvas.addEventListener('webglcontextlost', (e) => {
      window.__webgl_lost_err = (e && e.statusMessage) ? e.statusMessage : 'webgl context lost';
    }, false);

    renderer.setSize(width, height, false);
    renderer.setPixelRatio(1);
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    if (THREE.sRGBEncoding !== undefined) {
      renderer.outputEncoding = THREE.sRGBEncoding;
    }

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(cfg.fov || 32, width / height, 0.1, 100);

    const hemi = new THREE.HemisphereLight(0xfff9ee, 0x26344d, 0.88);
    scene.add(hemi);

    const keyLight = new THREE.DirectionalLight(0xfff6e6, 1.05);
    keyLight.position.set(5.2, 9.5, 6.4);
    keyLight.castShadow = true;
    keyLight.shadow.mapSize.width = 2048;
    keyLight.shadow.mapSize.height = 2048;
    keyLight.shadow.camera.near = 1.5;
    keyLight.shadow.camera.far = 26;
    const scSpan = 4.6;
    keyLight.shadow.camera.left = -scSpan;
    keyLight.shadow.camera.right = scSpan;
    keyLight.shadow.camera.top = scSpan;
    keyLight.shadow.camera.bottom = -scSpan;
    keyLight.shadow.bias = -0.00025;
    keyLight.shadow.normalBias = 0.04;
    keyLight.shadow.radius = 4.8;
    scene.add(keyLight);

    const rimLight = new THREE.DirectionalLight(0xe5b633, 0.44);
    rimLight.position.set(-5.8, 4.4, -4.2);
    scene.add(rimLight);

    const fillLight = new THREE.DirectionalLight(0xd9e4f5, 0.34);
    fillLight.position.set(-4.2, 3.0, 5.5);
    scene.add(fillLight);

    const shadowFloorMat = new THREE.ShadowMaterial({ opacity: 0.22 });
    shadowFloorMat.depthWrite = false;
    const shadowFloor = new THREE.Mesh(
      new THREE.PlaneGeometry(30, 30),
      shadowFloorMat
    );
    shadowFloor.rotation.x = -Math.PI / 2;
    // 置于圆台底面下方，彻底杜绝与 addPlinth() 顶面 (y=0) 重合产生 Z-fighting 碎阴影
    shadowFloor.position.y = -0.13;
    shadowFloor.receiveShadow = true;
    scene.add(shadowFloor);

    function addPlinth(opts = {}) {
      const topR = opts.topRadius || 3.45;
      const botR = opts.bottomRadius || 3.65;
      const plinthColor = opts.color || (chassis === 'paper' ? '#B8AC96' : (chassis === 'blue' ? '#233F73' : '#2E2E2B'));
      const rimColor = opts.rimColor || (chassis === 'paper' ? '#A49781' : '#3B5E9C');
      const plinthH = opts.height || 0.12;
      const disc = new THREE.Mesh(
        new THREE.CylinderGeometry(topR, botR, plinthH, 64),
        matteMat(plinthColor, 0.94, 0.0)
      );
      disc.position.set(0, opts.y !== undefined ? opts.y : -plinthH * 0.5, 0);
      disc.receiveShadow = true;
      disc.castShadow = false;
      scene.add(disc);
      // 有实体圆台时直接关闭透明地板阴影，单层受影杜绝双层叠加与锯齿闪烁
      shadowFloor.visible = false;

      const ring = new THREE.Mesh(
        new THREE.TorusGeometry(opts.ringRadius || 3.52, 0.025, 12, 64),
        matteMat(rimColor, 0.65, 0.08)
      );
      ring.rotation.x = Math.PI / 2;
      ring.position.y = 0.005;
      scene.add(ring);
      return { disc, ring };
    }

    if (cfg.autoPlinth !== false) {
      addPlinth();
    }

    function lerpCamera(t, dur, from, to) {
      const u = smoothstep(clamp(t / Math.max(0.2, dur)));
      const px = from.pos[0] + (to.pos[0] - from.pos[0]) * u;
      const py = from.pos[1] + (to.pos[1] - from.pos[1]) * u;
      const pz = from.pos[2] + (to.pos[2] - from.pos[2]) * u;
      camera.position.set(px, py, pz);
      const lf = from.look || [0, 1.0, 0];
      const lt = to.look || [0, 1.0, 0];
      camera.lookAt(
        lf[0] + (lt[0] - lf[0]) * u,
        lf[1] + (lt[1] - lf[1]) * u,
        lf[2] + (lt[2] - lf[2]) * u
      );
      return u;
    }

    function disposeScene() {
      const geometries = new Set();
      const materials = new Set();
      const textures = new Set();
      scene.traverse((obj) => {
        if (obj.geometry) geometries.add(obj.geometry);
        if (obj.material) {
          const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
          mats.forEach((m) => {
            if (!m) return;
            materials.add(m);
            ['map', 'normalMap', 'roughnessMap', 'metalnessMap', 'emissiveMap', 'alphaMap'].forEach((k) => {
              if (m[k]) textures.add(m[k]);
            });
          });
        }
      });
      textures.forEach((tx) => { if (tx.dispose) tx.dispose(); });
      materials.forEach((m) => { if (m.dispose) m.dispose(); });
      geometries.forEach((g) => { if (g.dispose) g.dispose(); });
      if (renderer && renderer.dispose) renderer.dispose();
    }

    return {
      scene,
      camera,
      renderer,
      canvas,
      cfg,
      chassis,
      palette,
      mt,
      width,
      height,
      lights: { hemi, keyLight, rimLight, fillLight },
      shadowFloor,
      hudLayer: document.getElementById('hud-layer'),
      matteMat,
      makeRoundedBox,
      addPlinth,
      makeCanvasLabel,
      lerpCamera,
      disposeScene,
    };
  }

  window.ED3D = {
    clamp,
    smoothstep,
    expoOut,
    prog,
    springCrit,
    esc,
    matteMat,
    makeRoundedBox,
    makeCanvasLabel,
    DEFAULT_MT,
  };
  window.createStudio = createStudio;
})();
