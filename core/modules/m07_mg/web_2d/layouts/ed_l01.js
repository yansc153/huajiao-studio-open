window.registerLayout2D('ED_L01_DepthHero', ({ P, PAL, CUES, MOT, content, helpers }) => {
  const { expoOut, prog, slamWithAnticipation, stampShake, stampBurstHtml, animateStampBurst, esc } = helpers;
  document.getElementById('footer-rail').style.display = 'none';
  const rawLine1 = String(P.headline_top || P.title || '');
  const rawLine2 = String(P.headline_bottom || P.highlight || '');
  const line1 = esc(rawLine1);
  const line2 = esc(rawLine2);
  const sub = esc(P.kicker || P.subtitle || '');
  const stamp = esc(P.stamp || '');
  const visualUnits = (s) => {
    let u = 0;
    for (const ch of String(s || '')) u += (ch.charCodeAt(0) <= 127 ? 0.58 : 1.0);
    return Math.max(1.0, u);
  };
  const sz1 = Math.round(Math.min(176, Math.max(116, Math.floor(860 / Math.max(4.0, visualUnits(rawLine1))))));
  const sz2 = Math.round(Math.min(188, Math.max(120, Math.floor(860 / Math.max(4.0, visualUnits(rawLine2))))));
  content.innerHTML = `
    <div id="hero-kicker" data-depth="0.85" style="position:absolute;top:102px;left:72px;right:72px;text-align:center;font-family:'EdSemi',sans-serif;font-size:34px;letter-spacing:0.16em;color:${PAL.ink_soft};">${sub}</div>
    <div data-depth="1.0" style="position:absolute;top:156px;left:48px;right:48px;text-align:center;line-height:1.02;">
      <div class="mask-clip" style="display:block;overflow:visible;">
        <div id="h-l1" style="display:inline-block;white-space:nowrap;font-size:${sz1}px;font-weight:900;color:#EAE2D1;letter-spacing:-0.02em;text-shadow:0 12px 0 rgba(24,24,22,0.38);">${line1}</div>
      </div>
      <div class="mask-clip" style="display:block;margin-top:14px;overflow:visible;">
        <div id="h-l2" style="display:inline-block;white-space:nowrap;font-size:${sz2}px;font-weight:900;color:#E5B633;letter-spacing:-0.02em;text-shadow:0 14px 0 rgba(24,24,22,0.44);">${line2}</div>
      </div>
    </div>
    <svg id="brush-svg" data-depth="1.08" viewBox="0 0 920 44" style="position:absolute;top:568px;left:80px;width:920px;height:44px;overflow:visible;">
      <path id="brush-path" d="M 16 26 Q 290 6 580 22 T 904 16" fill="none" stroke="#CF623B" stroke-width="18" stroke-linecap="round" stroke-dasharray="960" stroke-dashoffset="960"/>
    </svg>
    ${stamp ? `<div id="h-stamp-wrap" data-depth="1.26" style="position:absolute;top:128px;right:78px;z-index:28;">
      ${stampBurstHtml('h-burst')}
      <div id="h-stamp" class="stamp-solid" style="transform:rotate(8deg);opacity:0;">${stamp}</div>
    </div>` : ''}
  `;
  return {
    camOpts: { entrySlam: false, zoomEnd: 1.06, panAmpX: 8, panAmpY: -8, persp3D: false },
    seek: (t) => {
      const p1 = 0.86 + 0.14 * expoOut(prog(t, 0.0, 0.30));
      const p2 = 0.82 + 0.18 * expoOut(prog(t, 0.04, 0.34));
      const pb = 0.35 + 0.65 * expoOut(prog(t, 0.0, 0.42));
      const drift = MOT.has('M06') ? Math.sin(t * 2.4) * 7 : 0;
      document.getElementById('h-l1').style.transform = `translateY(${(1 - p1) * 90}px) translateX(${drift * 0.5}px)`;
      document.getElementById('h-l2').style.transform = `translateY(${(1 - p2) * 100}px) translateX(${-drift * 0.6}px)`;
      document.getElementById('brush-path').setAttribute('stroke-dashoffset', String(960 * (1 - pb)));
      const stEl = document.getElementById('h-stamp');
      if (!stEl) return { sx: 0, sy: 0 };
      const stT = CUES[1] || 0.72;
      const sl = slamWithAnticipation(t - stT);
      stEl.style.opacity = String(sl.opacity);
      stEl.style.transform = `rotate(${8 + Math.sin(t * 2.8) * 1.4}deg) scale(${sl.scale.toFixed(3)})`;
      animateStampBurst('h-burst', sl.shakeDt);
      return stampShake(sl.shakeDt, 10.0);
    },
  };
});
