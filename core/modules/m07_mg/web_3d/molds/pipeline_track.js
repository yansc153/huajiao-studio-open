window.registerMold3D('ED_3D_PipelineTrack', {
  mount(studio, P, CUES) {
    const { clamp, smoothstep, prog, springCrit, esc } = window.ED3D;
    const { scene, camera, lights, hudLayer, matteMat, makeRoundedBox, mt, palette } = studio;

    const titleStr = String((P && P.title) || '').trim();
    const rawSteps = P && Array.isArray(P.steps) ? P.steps : [];
    if (!titleStr || rawSteps.length < 3) {
      throw new Error('ED_3D_PipelineTrack requires props.title and 3 props.steps');
    }
    const steps = rawSteps.slice(0, 3).map(function (item, idx) {
      if (!item || typeof item !== 'object' || !String(item.title || '').trim()) {
        throw new Error('ED_3D_PipelineTrack steps[' + idx + '] requires non-empty title');
      }
      return { title: String(item.title).trim(), sub: String(item.sub || '').trim() };
    });

    const root = new THREE.Group();
    root.position.set(0, 0.06, 0);
    root.scale.setScalar(0.76);
    scene.add(root);
    lights.keyLight.intensity = 0.86;
    lights.hemi.intensity = 0.70;

    const railBed = new THREE.Mesh(makeRoundedBox(4.85, 0.14, 1.38, 0.06, 3), matteMat(palette.dark, 0.56, 0.08));
    railBed.position.set(0, 0.07, 0);
    railBed.castShadow = true;
    railBed.receiveShadow = true;
    root.add(railBed);

    [-2.38, 2.38].forEach(function (ex) {
      const stop = new THREE.Mesh(makeRoundedBox(0.18, 0.38, 1.18, 0.04, 2), matteMat(palette.coral, 0.42, 0.08));
      stop.position.set(ex, 0.26, 0);
      stop.castShadow = true;
      root.add(stop);
    });

    const xs = [-1.52, 0.0, 1.52];
    const hs = [0.58, 0.94, 1.30];
    const stColors = [palette.blue, palette.coral, palette.amber];

    function makeSignTexture(idx, step, accentHex) {
      const cc = document.createElement('canvas'); cc.width = 480; cc.height = 300;
      const g = cc.getContext('2d');
      g.fillStyle = '#EAE2D1'; g.fillRect(0, 0, 480, 300);
      g.strokeStyle = palette.ink; g.lineWidth = 14; g.strokeRect(7, 7, 466, 286);
      g.fillStyle = accentHex; g.fillRect(14, 14, 452, 72);
      g.fillStyle = accentHex === palette.amber ? palette.ink : '#FFFDF8';
      g.font = '900 38px EdMono, monospace'; g.textAlign = 'left';
      g.fillText('0' + (idx + 1) + ' // STEP', 32, 63);
      g.fillStyle = palette.ink; g.font = '900 54px EdHeavy, sans-serif'; g.fillText(step.title, 32, 166, 416);
      if (step.sub) { g.fillStyle = '#4A463E'; g.font = '600 34px EdSemi, sans-serif'; g.fillText(step.sub, 32, 232, 416); }
      g.fillStyle = accentHex; g.fillRect(32, 258, 128, 14);
      const tex = new THREE.CanvasTexture(cc);
      if (THREE.sRGBEncoding !== undefined) tex.encoding = THREE.sRGBEncoding;
      return tex;
    }

    const stations = [];
    steps.forEach(function (step, idx) {
      const col = stColors[idx];
      const stGroup = new THREE.Group();
      stGroup.position.set(xs[idx], 0.14, 0);
      root.add(stGroup);

      const block = new THREE.Mesh(makeRoundedBox(1.16, hs[idx], 1.12, 0.08, 4), matteMat(col, 0.58, 0.05));
      block.position.set(0, hs[idx] / 2, 0);
      block.castShadow = true;
      block.receiveShadow = true;
      stGroup.add(block);

      const deckPad = new THREE.Mesh(makeRoundedBox(0.92, 0.08, 0.86, 0.03, 2), matteMat(palette.paper, 0.56, 0.04));
      deckPad.position.set(0, hs[idx] + 0.04, 0);
      deckPad.receiveShadow = true;
      stGroup.add(deckPad);

      const ledMat = matteMat('#3B3A36', { roughness: 0.30, metalness: 0.08, emissive: palette.amber, emissiveIntensity: 0.0 });
      const led = new THREE.Mesh(new THREE.SphereGeometry(0.08, 14, 14), ledMat);
      led.position.set(0.38, hs[idx] - 0.18, 0.57);
      stGroup.add(led);

      const signPivot = new THREE.Group();
      signPivot.position.set(0, hs[idx] + 0.08, -0.34);
      stGroup.add(signPivot);

      const stalk = new THREE.Mesh(new THREE.CylinderGeometry(0.035, 0.035, 0.58, 12), matteMat(palette.ink, 0.55, 0.12));
      stalk.position.set(0, 0.29, 0);
      stalk.castShadow = true;
      signPivot.add(stalk);

      const frame = new THREE.Mesh(makeRoundedBox(1.30, 0.86, 0.08, 0.04, 2), matteMat(palette.ink, 0.50, 0.08));
      frame.position.set(0, 0.86, 0);
      frame.castShadow = true;
      signPivot.add(frame);

      const face = new THREE.Mesh(
        new THREE.PlaneGeometry(1.22, 0.78),
        new THREE.MeshBasicMaterial({ map: makeSignTexture(idx, step, col) })
      );
      face.position.set(0, 0.86, 0.046);
      signPivot.add(face);

      stations.push({ group: stGroup, signPivot: signPivot, ledMat: ledMat, block: block, targetH: hs[idx], idx: idx });
    });

    const railCurve = new THREE.CatmullRomCurve3([
      new THREE.Vector3(-1.52, 0.14 + hs[0] + 0.08, 0),
      new THREE.Vector3(-0.76, 0.14 + (hs[0] + hs[1]) * 0.5 + 0.34, 0),
      new THREE.Vector3(0.0, 0.14 + hs[1] + 0.08, 0),
      new THREE.Vector3(0.76, 0.14 + (hs[1] + hs[2]) * 0.5 + 0.34, 0),
      new THREE.Vector3(1.52, 0.14 + hs[2] + 0.08, 0),
    ]);
    [-0.30, 0.30].forEach(function (rz) {
      const pts = railCurve.getPoints(28).map(function (p) { return new THREE.Vector3(p.x, p.y - 0.05, rz); });
      const tube = new THREE.Mesh(
        new THREE.TubeGeometry(new THREE.CatmullRomCurve3(pts), 32, 0.036, 8, false),
        matteMat(palette.paper, 0.38, 0.24)
      );
      tube.castShadow = true;
      root.add(tube);
    });

    const cubeGroup = new THREE.Group();
    const cubeCore = new THREE.Mesh(makeRoundedBox(0.46, 0.46, 0.46, 0.07, 3), matteMat(palette.amber, 0.34, 0.14));
    cubeCore.castShadow = true;
    cubeCore.receiveShadow = true;
    cubeGroup.add(cubeCore);
    const cubeBand = new THREE.Mesh(makeRoundedBox(0.49, 0.12, 0.49, 0.03, 2), matteMat(palette.dark, 0.46, 0.10));
    cubeGroup.add(cubeBand);
    const cubePip = new THREE.Mesh(makeRoundedBox(0.18, 0.07, 0.18, 0.02, 2), matteMat(palette.coral, 0.36, 0.08));
    cubePip.position.y = 0.24;
    cubeGroup.add(cubePip);
    root.add(cubeGroup);

    hudLayer.innerHTML = (P.stamp ? '<div id="pt-stamp" class="stamp-3d">' + esc(P.stamp) + '</div>' : '')
      + (P.caption ? '<div id="pt-cap" class="caption-strip">' + esc(P.caption) + '</div>' : '');

    const t1 = Math.max(0.12, Math.min(0.28, (CUES[0] || 0.20)));
    const t2 = Math.max(t1 + 0.42, Math.min(0.88, (CUES[1] || 0.72)));
    const t3 = Math.max(t2 + 0.42, Math.min(1.42, (CUES[2] || 1.24)));
    const hitTimes = [t1, t2, t3];
    const stampT = Math.min(1.66, t3 + 0.28);

    return {
      seek(t) {
        let u = 0;
        if (t < t1) {
          u = 0;
        } else if (t < t2) {
          u = 0.5 * smoothstep(clamp((t - t1) / Math.max(0.18, t2 - t1)));
        } else if (t < t3) {
          u = 0.5 + 0.5 * smoothstep(clamp((t - t2) / Math.max(0.18, t3 - t2)));
        } else {
          u = 1.0;
        }
        const pt = railCurve.getPointAt(clamp(u, 0, 1));
        const dropP = springCrit(t + 0.08, 16.0, 0.48);
        const hop = t > t3 + 0.12 ? Math.abs(Math.sin((t - t3) * 2.2)) * 0.04 : 0;
        const moving = (t > t1 && t < t2) || (t > t2 && t < t3);
        cubeGroup.position.set(pt.x, pt.y + 0.23 + (1 - clamp(dropP, 0, 1.06)) * 0.65 + hop, 0);
        cubeGroup.rotation.z = moving ? -0.18 * Math.sin(u * Math.PI * 2) : 0;
        cubeGroup.rotation.y = smoothstep(u) * 0.32;

        stations.forEach(function (st, idx) {
          const dt = t - hitTimes[idx];
          const rise = springCrit(dt + 0.14, mt.spring_overshoot.freq, mt.spring_overshoot.damp);
          const bounce = dt >= 0 ? Math.exp(-8.5 * dt) * Math.sin(16.0 * dt) * 0.08 : 0;
          const scY = Math.max(0.45, 0.62 + 0.38 * clamp(rise, 0, 1.12) + bounce);
          st.group.scale.set(1, scY, 1);
          const signP = springCrit(dt - 0.02, mt.spring_overshoot.freq, mt.spring_overshoot.damp);
          st.signPivot.visible = dt >= -0.06;
          st.signPivot.scale.setScalar(Math.max(0.01, clamp(signP, 0, 1.10)));
          st.signPivot.rotation.x = (1 - clamp(signP, 0, 1.06)) * -0.95;
          const lit = clamp(prog(t, hitTimes[idx] - 0.02, 0.14));
          st.ledMat.emissiveIntensity = lit * 0.65;
          st.ledMat.color.set(lit > 0.3 ? palette.amber : '#3B3A36');
        });

        const uCam = smoothstep(clamp((t + 0.25) / 1.90));
        const micro = t > 1.8 ? Math.sin((t - 1.8) * 1.3) * 0.05 : 0;
        camera.position.set(-0.60 + 1.05 * uCam + micro, 3.60 - 0.18 * uCam, 12.65 - 0.45 * uCam);
        camera.lookAt(0, 1.14, 0);
        lights.rimLight.intensity = 0.28 + 0.08 * Math.sin(t * 2.5);

        const stEl = document.getElementById('pt-stamp');
        if (stEl) {
          const sp = springCrit(t - stampT, 16.0, 0.46);
          stEl.style.opacity = String(clamp(prog(t, stampT - 0.04, 0.16)));
          stEl.style.transform = 'rotate(-3deg) scale(' + (0.68 + 0.32 * sp).toFixed(3) + ')';
        }
        const cap = document.getElementById('pt-cap');
        if (cap) {
          const cp = springCrit(t - (t2 + mt.follow_through_s), mt.spring_overshoot.freq, mt.spring_overshoot.damp);
          cap.style.opacity = String(clamp(prog(t, t2, 0.18)));
          cap.style.transform = 'translateY(' + ((1 - cp) * 20).toFixed(1) + 'px)';
        }
      },
    };
  },
});
