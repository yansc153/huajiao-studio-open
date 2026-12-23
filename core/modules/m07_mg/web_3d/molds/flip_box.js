window.registerMold3D('ED_3D_FlipBox', {
  mount(studio, P, CUES) {
    const { clamp, smoothstep, prog, springCrit, esc } = window.ED3D;
    const { scene, camera, lights, hudLayer, matteMat, makeRoundedBox, makeCanvasLabel, mt, palette } = studio;
    const rawCards = Array.isArray(P.cards) ? P.cards : [];
    if (!rawCards.length) {
      throw new Error('ED_3D_FlipBox requires non-empty props.cards');
    }
    const cardsSpec = rawCards.slice(0, 3);
    const root = new THREE.Group();
    scene.add(root);

    const boxShell = new THREE.Mesh(makeRoundedBox(2.35, 1.25, 1.85, 0.12), matteMat(palette.blue, 0.44, 0.08));
    boxShell.position.set(0, 0.64, 0);
    boxShell.castShadow = true;
    boxShell.receiveShadow = true;
    root.add(boxShell);

    const innerWell = new THREE.Mesh(makeRoundedBox(2.05, 0.18, 1.56, 0.03), matteMat(palette.ink, 0.72, 0.04));
    innerWell.position.set(0, 1.21, 0);
    root.add(innerWell);

    const clasp = new THREE.Mesh(makeRoundedBox(0.56, 0.24, 0.14, 0.04), matteMat(palette.amber, 0.34, 0.24));
    clasp.position.set(0, 1.06, 0.94);
    clasp.castShadow = true;
    root.add(clasp);

    const seal = new THREE.Mesh(makeRoundedBox(0.46, 0.46, 0.08, 0.05), matteMat(palette.coral, 0.40, 0.06));
    seal.position.set(0.76, 0.48, 0.93);
    seal.rotation.z = -0.14;
    root.add(seal);

    const lidPivot = new THREE.Group();
    lidPivot.position.set(0, 1.26, -0.90);
    root.add(lidPivot);

    const lidMesh = new THREE.Mesh(makeRoundedBox(2.42, 0.30, 1.92, 0.10), matteMat(palette.dark, 0.42, 0.10));
    lidMesh.position.set(0, 0.15, 0.90);
    lidMesh.castShadow = true;
    lidMesh.receiveShadow = true;
    lidPivot.add(lidMesh);

    const lidStripe = new THREE.Mesh(makeRoundedBox(1.80, 0.06, 0.36, 0.02), matteMat(palette.coral, 0.42, 0.06));
    lidStripe.position.set(0, 0.31, 0.90);
    lidPivot.add(lidStripe);

    const barCols = [palette.blue, palette.coral, palette.amber];
    const cardMeshes = [];
    cardsSpec.forEach((c, idx) => {
      const label = makeCanvasLabel(
        [
          { text: String(c.title || '').trim(), color: palette.ink, font: '900 56px EdHeavy, sans-serif', y: 238, maxWidth: 428 },
          { text: String(c.sub || '').trim(), color: '#4A463E', font: '600 34px EdSemi, sans-serif', y: 330, maxWidth: 428 },
        ],
        {
          headerBg: barCols[idx % 3],
          headerText: '0' + (idx + 1) + ' // CARD',
          headerColor: idx === 2 ? palette.ink : '#FFFDF8',
          accent: palette.coral,
        }
      );
      const mats = [
        matteMat(palette.paper, 0.6), matteMat(palette.paper, 0.6),
        matteMat(palette.paper, 0.6), matteMat(palette.paper, 0.6),
        new THREE.MeshStandardMaterial({ map: label.texture, roughness: 0.48 }),
        matteMat(palette.blue, 0.5),
      ];
      const cm = new THREE.Mesh(new THREE.BoxGeometry(1.18, 1.48, 0.055), mats);
      cm.castShadow = true;
      cm.position.set(0, 0.72, 0.05 * idx);
      root.add(cm);
      cardMeshes.push(cm);
    });

    hudLayer.innerHTML = (P.stamp ? `<div id="fb-stamp" class="stamp-3d">${esc(P.stamp)}</div>` : '')
      + (P.caption ? `<div id="fb-cap" class="caption-strip">${esc(P.caption)}</div>` : '');

    const openT = Math.max(0.24, Math.min(0.45, CUES[0] || 0.34));
    const stampT = Math.min(1.38, Math.max(openT + 0.55, CUES[2] || 1.25));

    return {
      seek(t) {
        let sqY = 0.88;
        let sqXZ = 0.88;
        if (t >= openT - mt.anticipation_s && t < openT) {
          const a = smoothstep((t - (openT - mt.anticipation_s)) / mt.anticipation_s);
          sqY = 0.88 * (1.0 - 0.09 * a);
          sqXZ = 0.88 * (1.0 + 0.07 * a);
        }
        root.scale.set(sqXZ, sqY, sqXZ);
        root.position.y = 0.28;
        const uRot = smoothstep(clamp((t + 0.25) / 1.75));
        const micro = t > 1.55 ? Math.sin((t - 1.55) * 1.4) * 0.004 : 0;
        root.rotation.y = (-22 + 30 * uRot) * Math.PI / 180 + micro;

        const lidP = springCrit(t - openT, mt.spring_overshoot.freq, mt.spring_overshoot.damp);
        lidPivot.rotation.x = -clamp(lidP, 0, 1.15) * (112 * Math.PI / 180);

        const spreadX = cardsSpec.length === 3 ? [-1.08, 0.0, 1.08] : [-0.66, 0.66];
        const spreadRot = cardsSpec.length === 3 ? [0.16, 0.0, -0.16] : [0.12, -0.12];
        cardMeshes.forEach((cm, idx) => {
          const ct = openT + 0.06 + idx * (mt.stagger_s * 2.2);
          const cp = springCrit(t - ct, mt.spring_overshoot.freq, mt.spring_overshoot.damp);
          const floatY = t > ct + 0.45 ? Math.sin(t * 2.0 + idx) * 0.015 : 0;
          cm.position.set(
            spreadX[idx % spreadX.length] * clamp(cp, 0, 1.10),
            0.72 + 1.08 * clamp(cp, 0, 1.10) + floatY,
            0.16 + idx * 0.08
          );
          cm.rotation.z = spreadRot[idx % spreadRot.length] * clamp(cp, 0, 1.08);
          cm.visible = (t >= ct - 0.04);
        });

        const uCam = smoothstep(clamp((t + 0.25) / 1.80));
        camera.position.set(0.50 - 0.85 * uCam, 3.35 - 0.16 * uCam, 10.65 - 0.55 * uCam);
        camera.lookAt(0, 1.18, 0);
        lights.rimLight.intensity = 0.44 + 0.16 * Math.sin(t * 2.6);

        const st = document.getElementById('fb-stamp');
        if (st) {
          const sp = springCrit(t - stampT, 16.0, 0.46);
          st.style.opacity = String(clamp(prog(t, stampT - 0.04, 0.16)));
          st.style.transform = `rotate(-3deg) scale(${(0.68 + 0.32 * sp).toFixed(3)})`;
        }
        const cap = document.getElementById('fb-cap');
        if (cap) {
          const cp = springCrit(t - (openT + 0.26 + mt.follow_through_s), mt.spring_overshoot.freq, mt.spring_overshoot.damp);
          cap.style.opacity = String(clamp(prog(t, openT + 0.22, 0.18)));
          cap.style.transform = `translateY(${((1 - cp) * 20).toFixed(1)}px)`;
        }
      },
    };
  },
});
