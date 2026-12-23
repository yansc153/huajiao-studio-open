window.registerLayout2D('ED_L13_UIFocus', ({ P, PAL, DUR, CFG, content, helpers }) => {
  const { clamp, smoothstep, expoOut, prog, esc, wrapSemanticHtml } = helpers;
  const title = String(P.title || '实操焦点').trim();
  const kicker = String(P.kicker || P.subtitle || 'PROMPT STEP // 关键参数').trim();
  const badgeText = String(P.badge || '核心参数').trim();
  const uiSpec = CFG.ui_focus || {};
  const regions = Array.isArray(uiSpec.regions) && uiSpec.regions.length ? uiSpec.regions : [
    {
      index: 0,
      rect: [0.10, 0.22, 0.78, 0.18],
      t_start: 0,
      t_end: DUR,
      label: title,
      style: 'box',
      bg_luma: 48,
      cursor: { fill: '#111111', stroke: '#FFFFFF', width_px: 60, height_px: 70, mode: 'dark_bg_black_fill_white_stroke' },
      transform: { zoom: 1.20, tx: -60, ty: -40, focus_cx: 446, focus_cy: 250 },
    },
  ];
  const stageBox = uiSpec.stage_box || { x: 58, y: 224, w: 892, h: 788 };
  const shotUri = uiSpec.screenshot_uri || '';
  const rawUiLines = Array.isArray(P.ui_lines) && P.ui_lines.length ? P.ui_lines : regions.map((r, i) => r.label || `步骤 ${i + 1}`);
  // 去掉传入文案中重复的前导编号（如 "01 " / "1. "），避免与样式化编号 01..04 重复
  const uiLines = rawUiLines.map((ln) => String(ln || '').replace(/^0?\d+[\s.、:：]+/, '').trim());
  const palette = CFG.palette || { blue: '#2B4D8A', paper: '#DDD4C0', dark: '#222220', coral: '#CF623B', amber: '#E5B633', ink: '#1B1A18' };

  // 舞台底图：真实录屏截图优先；无截图时渲染统一深海军蓝 Plan-A 面板（消除斑马跳亮断层）
  const innerUiHtml = shotUri
    ? `<img src="${shotUri}" style="width:100%;height:100%;object-fit:cover;display:block;" />`
    : `
      <div style="width:100%;height:100%;background:#152238;color:#EAE2D1;font-family:'EdSemi','PingFang SC',sans-serif;display:flex;flex-direction:column;">
        <div style="height:54px;background:#101B2E;border-bottom:2px solid rgba(221,212,192,0.18);display:flex;align-items:center;padding:0 24px;gap:12px;flex-shrink:0;">
          <span style="width:12px;height:12px;border-radius:50%;background:${palette.coral};"></span>
          <span style="width:12px;height:12px;border-radius:50%;background:${palette.amber};"></span>
          <span style="width:12px;height:12px;border-radius:50%;background:${palette.blue};"></span>
          <span style="margin-left:10px;font-family:'EdMono',monospace;font-size:18px;color:#F5EFE2;letter-spacing:0.08em;">${esc(P.window_title || 'LIVE WORKFLOW STAGE')}</span>
        </div>
        <div style="flex:1;padding:18px 0 98px 0;display:flex;flex-direction:column;gap:18px;justify-content:center;align-items:center;">
          ${uiLines.map((ln, idx) => `
            <div id="uif-row-${idx}" style="width:660px;padding:18px 20px;border-radius:10px;background:#1E3152;color:#F4EFE4;border:2px solid rgba(221,212,192,0.22);display:flex;align-items:center;box-sizing:border-box;">
              <span id="uif-row-text-${idx}" style="display:inline-flex;align-items:center;font-size:21px;font-weight:700;line-height:1.3;white-space:nowrap;">
                <span style="font-family:'EdMono',monospace;color:${palette.amber};margin-right:12px;font-size:22px;font-weight:900;">${String(idx + 1).padStart(2, '0')}</span><span>${esc(ln)}</span>
              </span>
            </div>
          `).join('')}
        </div>
      </div>
    `;

  content.innerHTML = `
    <div style="position:absolute;top:112px;left:${stageBox.x}px;width:${stageBox.w}px;z-index:30;display:flex;align-items:flex-end;justify-content:space-between;gap:16px;">
      <div style="min-width:0;">
        <div style="font-family:'EdMono','EdSemi',monospace;font-size:21px;font-weight:800;color:#E5B633;letter-spacing:0.10em;margin-bottom:6px;text-shadow:0 2px 6px rgba(0,0,0,0.45);">${esc(kicker)}</div>
        <div style="font-size:48px;font-weight:900;line-height:1.08;color:${String(P.chassis || 'blue').toLowerCase() === 'paper' ? PAL.ink : '#FFFDF7'};text-shadow:${String(P.chassis || 'blue').toLowerCase() === 'paper' ? 'none' : '0 3px 10px rgba(0,0,0,0.42)'};">${wrapSemanticHtml(title, 16)}</div>
      </div>
      <div id="uif-step-pill" style="background:${palette.paper};color:${palette.ink};border:2px solid ${palette.amber};border-radius:8px;padding:8px 18px;font-family:'EdSemi',sans-serif;font-size:22px;font-weight:900;white-space:nowrap;flex-shrink:0;">${esc(badgeText)}</div>
    </div>

    <div id="uif-viewport" class="ao-card" style="position:absolute;left:${stageBox.x}px;top:${stageBox.y}px;width:${stageBox.w}px;height:${stageBox.h}px;border-radius:18px;overflow:hidden;border:3px solid ${PAL.hairline};background:#152238;z-index:20;">
      <div id="uif-world" style="position:absolute;left:0;top:0;width:${stageBox.w}px;height:${stageBox.h}px;transform-origin:0 0;will-change:transform;">
        ${innerUiHtml}

        <!-- 深海军蓝低透明暗角聚光压暗（严禁纯黑脏蒙版，覆盖整个视口高度） -->
        <svg id="uif-vignette" viewBox="0 0 ${stageBox.w} ${stageBox.h}" style="position:absolute;inset:0;width:100%;height:100%;pointer-events:none;z-index:12;">
          <defs>
            <mask id="uif-spot-mask">
              <rect x="0" y="0" width="${stageBox.w}" height="${stageBox.h}" fill="white" />
              <rect id="uif-cutout" x="80" y="160" width="600" height="100" rx="12" ry="12" fill="black" />
            </mask>
          </defs>
          <rect x="0" y="0" width="${stageBox.w}" height="${stageBox.h}" fill="rgba(26, 48, 88, 0.58)" mask="url(#uif-spot-mask)" />
        </svg>

        <!-- 花椒琥珀黄描边框 + 暖黄荧光底条（对称 9px 呼吸距） -->
        <div id="uif-highlight-bar" style="position:absolute;left:0;top:0;width:0;height:0;background:rgba(229,182,51,0.34);border-left:7px solid ${palette.amber};border-radius:8px;pointer-events:none;z-index:14;transform-origin:left center;"></div>
        <div id="uif-focus-box" style="position:absolute;left:0;top:0;width:0;height:0;border:4px solid ${palette.amber};border-radius:12px;box-shadow:0 0 0 2px rgba(27,26,24,0.35), 0 8px 24px rgba(229,182,51,0.22);pointer-events:none;z-index:15;"></div>

        <!-- 2.5 倍黑白反相锐利指针（60x70px，平滑贝塞尔轨迹，避开文字笔画，零波纹圈） -->
        <svg id="uif-cursor" viewBox="0 0 48 56" style="position:absolute;left:0;top:0;width:60px;height:70px;pointer-events:none;z-index:25;filter:drop-shadow(0 4px 8px rgba(0,0,0,0.42));">
          <path id="uif-cursor-path" d="M 6 4 L 6 44 L 17 34 L 25 50 L 32 47 L 24 31 L 39 31 Z" fill="#111111" stroke="#FFFFFF" stroke-width="3.8" stroke-linejoin="round" />
        </svg>
      </div>

      <!-- 焦点注释纸条（固定安全位，随焦点切换平滑更新） -->
      <div id="uif-label-bar" style="position:absolute;left:22px;right:22px;bottom:18px;z-index:28;display:flex;align-items:center;justify-content:space-between;background:rgba(221,212,192,0.96);color:${palette.ink};border:2px solid ${palette.amber};border-radius:10px;padding:12px 20px;box-shadow:0 8px 20px rgba(18,24,38,0.36);">
        <span id="uif-label-text" style="font-size:26px;font-weight:900;line-height:1.25;"></span>
        <span id="uif-luma-tag" style="font-family:'EdMono',monospace;font-size:18px;color:${palette.blue};white-space:nowrap;margin-left:14px;">1.20x</span>
      </div>
    </div>
  `;

  function evalBezier(p0, ctrl, p1, u) {
    const t = clamp(u);
    const inv = 1 - t;
    return {
      x: inv * inv * p0.x + 2 * inv * t * ctrl.x + t * t * p1.x,
      y: inv * inv * p0.y + 2 * inv * t * ctrl.y + t * t * p1.y,
    };
  }

  function offsetInWorld(el) {
    const world = document.getElementById('uif-world');
    let x = 0;
    let y = 0;
    let node = el;
    while (node && node !== world) {
      x += node.offsetLeft || 0;
      y += node.offsetTop || 0;
      node = node.offsetParent;
    }
    return { x, y };
  }

  function resolveRowGeometry(reg, fallbackIdx) {
    const rIdx = Number.isInteger(reg.row_index) ? reg.row_index : fallbackIdx;
    const clampedIdx = clamp(rIdx, 0, Math.max(0, uiLines.length - 1));
    const rowEl = document.getElementById(`uif-row-${clampedIdx}`);
    const textEl = document.getElementById(`uif-row-text-${clampedIdx}`);
    if (!rowEl || shotUri) return null;
    const rPos = offsetInWorld(rowEl);
    const rw = rowEl.offsetWidth;
    const rh = rowEl.offsetHeight;
    let textRight = rPos.x + rw * 0.72;
    if (textEl) {
      const tPos = offsetInWorld(textEl);
      textRight = tPos.x + textEl.offsetWidth;
    }
    const pad = 9;
    const bx = rPos.x - pad;
    const by = rPos.y - pad;
    const bw = rw + pad * 2;
    const bh = rh + pad * 2;
    const maxSafeZoom = Math.min(1.22, (stageBox.w - 76) / Math.max(1, bw));
    const reqZoom = (reg.transform && reg.transform.zoom) ? reg.transform.zoom : 1.20;
    const zoom = Math.max(1.04, Math.min(reqZoom, maxSafeZoom));
    const minTx = stageBox.w * (1 - zoom);
    const minTy = stageBox.h * (1 - zoom);
    let tx = clamp(stageBox.w * 0.5 - (bx + bw * 0.5) * zoom, minTx, 0);
    // 左内壁安全守卫：确保行号 01..04 距视口左内壁 >= 38px
    if (bx * zoom + tx < 38) {
      tx = clamp(38 - bx * zoom, minTx, 0);
    }
    const usableCenterY = (stageBox.h - 92) * 0.5;
    const ty = clamp(usableCenterY - (by + bh * 0.5) * zoom, minTy, 0);
    // 指针严格放在文字右端空白区（绝不压住任何文字笔画）
    const curX = Math.min(rPos.x + rw - 62, Math.max(textRight + 16, rPos.x + rw - 88));
    const curY = rPos.y + rh * 0.44;
    return {
      rx: rPos.x, ry: rPos.y, rw, rh,
      bx, by, bw, bh,
      zoom, tx, ty,
      cursor: { x: curX, y: curY },
    };
  }

  function regionCenter(reg, idx) {
    const g = resolveRowGeometry(reg, idx);
    if (g) return g.cursor;
    const r = reg.rect;
    return {
      x: (r[0] + r[2] * 0.88) * stageBox.w,
      y: (r[1] + r[3] * 0.68) * stageBox.h,
    };
  }

  return {
    camOpts: { entrySlam: false, zoomEnd: 1.0, panAmpX: 0, panAmpY: 0 },
    seek: (t) => {
      let activeIdx = 0;
      for (let i = 0; i < regions.length; i++) {
        if (t >= regions[i].t_start) activeIdx = i;
      }
      const cur = regions[activeIdx];
      const prev = activeIdx > 0 ? regions[activeIdx - 1] : null;
      const transDur = 0.42;
      const u = prev ? smoothstep(prog(t, cur.t_start, transDur)) : expoOut(prog(t, -0.05, 0.48));

      const gCur = resolveRowGeometry(cur, activeIdx);
      const gPrev = prev ? resolveRowGeometry(prev, activeIdx - 1) : null;

      // 1. 平滑推近 ROI 变换插值（保证行号左侧 >= 36px 完整留白、内容垂直居中）
      let zoom, tx, ty;
      if (gCur) {
        const tf0 = gPrev ? { zoom: gPrev.zoom, tx: gPrev.tx, ty: gPrev.ty } : { zoom: 1.0, tx: 0, ty: 0 };
        zoom = tf0.zoom + (gCur.zoom - tf0.zoom) * u;
        tx = tf0.tx + (gCur.tx - tf0.tx) * u;
        ty = tf0.ty + (gCur.ty - tf0.ty) * u;
      } else {
        const tf0 = prev ? prev.transform : { zoom: 1.0, tx: 0, ty: 0 };
        const tf1 = cur.transform;
        zoom = tf0.zoom + (tf1.zoom - tf0.zoom) * u;
        tx = tf0.tx + (tf1.tx - tf0.tx) * u;
        ty = tf0.ty + (tf1.ty - tf0.ty) * u;
      }
      document.getElementById('uif-world').style.transform = `translate3d(${tx.toFixed(2)}px, ${ty.toFixed(2)}px, 0) scale(${zoom.toFixed(4)})`;

      // 2. 深海军蓝聚光抠洞 + 对称 9px 呼吸距琥珀黄框 / 暖黄荧光条
      let bx, by, bw, bh, hx, hy, hw, hh;
      if (gCur) {
        const b0 = gPrev || gCur;
        bx = b0.bx + (gCur.bx - b0.bx) * u;
        by = b0.by + (gCur.by - b0.by) * u;
        bw = b0.bw + (gCur.bw - b0.bw) * u;
        bh = b0.bh + (gCur.bh - b0.bh) * u;
        hx = b0.rx + (gCur.rx - b0.rx) * u;
        hy = b0.ry + (gCur.ry - b0.ry) * u;
        hw = b0.rw + (gCur.rw - b0.rw) * u;
        hh = b0.rh + (gCur.rh - b0.rh) * u;
      } else {
        const r0 = prev ? prev.rect : cur.rect;
        const r1 = cur.rect;
        bx = (r0[0] + (r1[0] - r0[0]) * u) * stageBox.w;
        by = (r0[1] + (r1[1] - r0[1]) * u) * stageBox.h;
        bw = (r0[2] + (r1[2] - r0[2]) * u) * stageBox.w;
        bh = (r0[3] + (r1[3] - r0[3]) * u) * stageBox.h;
        hx = bx + 9;
        hy = by + 9;
        hw = Math.max(24, bw - 18);
        hh = Math.max(24, bh - 18);
      }

      const cutout = document.getElementById('uif-cutout');
      cutout.setAttribute('x', bx.toFixed(1));
      cutout.setAttribute('y', by.toFixed(1));
      cutout.setAttribute('width', bw.toFixed(1));
      cutout.setAttribute('height', bh.toFixed(1));

      const fbox = document.getElementById('uif-focus-box');
      fbox.style.left = `${bx.toFixed(1)}px`;
      fbox.style.top = `${by.toFixed(1)}px`;
      fbox.style.width = `${bw.toFixed(1)}px`;
      fbox.style.height = `${bh.toFixed(1)}px`;
      fbox.style.opacity = cur.style === 'highlight_bar' ? '0.92' : '1';

      const hbar = document.getElementById('uif-highlight-bar');
      const sweep = expoOut(prog(t, cur.t_start + 0.06, 0.36));
      hbar.style.left = `${hx.toFixed(1)}px`;
      hbar.style.top = `${hy.toFixed(1)}px`;
      hbar.style.width = `${(hw * sweep).toFixed(1)}px`;
      hbar.style.height = `${hh.toFixed(1)}px`;
      hbar.style.opacity = cur.style === 'highlight_bar' ? '1' : '0.45';

      // 3. 2.5 倍黑白反相锐利指针平滑贝塞尔移动（停靠在文字右侧空白区）
      const pStart = prev ? regionCenter(prev, activeIdx - 1) : { x: stageBox.w * 0.88, y: stageBox.h * 0.78 };
      const pEnd = regionCenter(cur, activeIdx);
      const ctrl = {
        x: (pStart.x + pEnd.x) * 0.5 + (activeIdx % 2 === 0 ? -36 : 36),
        y: Math.min(pStart.y, pEnd.y) - 42,
      };
      const pos = evalBezier(pStart, ctrl, pEnd, u);
      const curSvg = document.getElementById('uif-cursor');
      curSvg.style.transform = `translate3d(${pos.x.toFixed(1)}px, ${pos.y.toFixed(1)}px, 0)`;
      const cPath = document.getElementById('uif-cursor-path');
      const cp = cur.cursor || { fill: '#111111', stroke: '#FFFFFF' };
      cPath.setAttribute('fill', cp.fill);
      cPath.setAttribute('stroke', cp.stroke);

      // 4. 更新焦点标签与缩放倍率
      document.getElementById('uif-label-text').textContent = cur.label || title;
      document.getElementById('uif-luma-tag').textContent = `${zoom.toFixed(2)}x`;

      return { sx: 0, sy: 0 };
    },
  };
});
