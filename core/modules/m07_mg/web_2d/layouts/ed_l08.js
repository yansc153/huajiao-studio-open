window.registerLayout2D('ED_L08_TicketTheater', ({ P, PAL, CUES, DUR, CFG, content, helpers }) => {
  const {
    clamp, expoOut, prog, springCrit, slamWithAnticipation, impulseRecoil, stampShake,
    stampBurstHtml, animateStampBurst, applyVelBlur, shutterHtml, animateShutter, esc, illusImg,
  } = helpers;
  const title = esc(P.title || '');
  const tickets = (Array.isArray(P.tickets) ? P.tickets : []).slice(0, 3);
  const stamp = esc(P.stamp || '');
  const positions = [
    { x: 64, y: 264, rot: -5.0 },
    { x: 166, y: 468, rot: 3.0 },
    { x: 260, y: 672, rot: -3.0 },
  ];
  content.innerHTML = `
    <div data-depth="1.0" style="position:absolute;top:124px;left:58px;right:126px;">
      ${shutterHtml('l8-title', title, `font-size:88px;line-height:1.05;color:${PAL.ink};`)}
    </div>
    <svg data-depth="0.92" viewBox="0 0 1080 1440" style="position:absolute;inset:0;width:1080px;height:1440px;pointer-events:none;z-index:12;">
      <path id="l8-seg0" d="M 164 388 Q 112 465 186 520" fill="none" stroke="${PAL.accent}" stroke-width="7" stroke-dasharray="14 10" stroke-dashoffset="240"/>
      <path id="l8-seg1" d="M 244 592 Q 198 672 282 724" fill="none" stroke="${PAL.accent}" stroke-width="7" stroke-dasharray="14 10" stroke-dashoffset="240"/>
    </svg>
    ${tickets.map((tk, i) => {
      const pos = positions[i];
      const lbl = typeof tk === 'object' ? esc(tk.title || tk.label || '') : esc(tk);
      const sub = typeof tk === 'object' ? esc(tk.sub || tk.tag || '') : '';
      return `<div id="l8-tk-${i}" data-depth="${(1.04 + i * 0.05).toFixed(2)}" class="benday-paper ao-card" style="position:absolute;left:${pos.x}px;top:${pos.y}px;width:640px;background-color:${PAL.card_bg};color:${PAL.card_ink};border:3px solid #1B1A18;border-left:16px solid #CF623B;border-radius:10px;padding:24px 32px;z-index:${15 + i};opacity:0;">
        <div style="font-size:52px;font-weight:900;line-height:1.15;">${lbl}</div>
        ${sub ? `<div style="margin-top:8px;font-family:'EdSemi',sans-serif;font-size:28px;opacity:0.78;">${sub}</div>` : ''}
      </div>`;
    }).join('')}
    <div id="l8-illus" data-depth="1.15" style="position:absolute;right:-28px;top:148px;width:350px;height:350px;z-index:14;display:flex;align-items:center;justify-content:center;">
      ${illusImg(CFG.illus, 'l8-img', 'illus-drop', 'max-width:100%;max-height:100%;object-fit:contain;')}
    </div>
    ${stamp ? `<div style="position:absolute;right:126px;top:886px;z-index:26;">
      ${stampBurstHtml('l8-burst')}
      <div id="l8-stamp" data-depth="1.26" class="stamp-solid" style="opacity:0;">${stamp}</div>
    </div>` : ''}
  `;
  const tkCues = tickets.map((_, i) => i === 0 ? 0.05 : (CUES[Math.min(i, CUES.length - 1)] ?? (0.18 + i * 0.58)));
  const tkFlyPos = (i) => (tt) => {
    const cueT = tkCues[i];
    const sp = springCrit(tt - cueT, 15.0, 0.52);
    return { x: (1 - sp) * 760, y: 0 };
  };
  return {
    camOpts: { entrySlam: false, zoomEnd: 1.12, panAmpX: 16, panAmpY: -14, persp3D: true },
    seek: (t) => {
      animateShutter('l8-title', t, 0.0, 1);
      document.getElementById('l8-illus').style.transform = `translateY(${Math.sin(t * 2.6) * 14}px) rotate(${Math.sin(t * 1.9) * 5.0}deg)`;

      const a0 = tkCues.length > 0 ? expoOut(prog(t, tkCues[0] + 0.18, 0.34)) : 0;
      const a1 = tkCues.length > 1 ? expoOut(prog(t, tkCues[1] + 0.18, 0.34)) : 0;
      document.getElementById('l8-seg0').setAttribute('stroke-dashoffset', String(240 * (1 - a0)));
      document.getElementById('l8-seg1').setAttribute('stroke-dashoffset', String(240 * (1 - a1)));

      tickets.forEach((_, i) => {
        const el = document.getElementById('l8-tk-' + i);
        if (!el) return;
        const cueT = tkCues[i];
        const pos = positions[i];
        const fp = tkFlyPos(i)(t);
        let recX = 0, recY = 0, recRot = 0;
        for (let j = i + 1; j < tkCues.length; j++) {
          const imp = impulseRecoil(t, tkCues[j] + 0.12, 1.0);
          recX += imp * (i % 2 === 0 ? -18.5 : 18.5);
          recY -= imp * 16.0;
          recRot += imp * (i % 2 === 0 ? -3.4 : 3.4);
        }
        el.style.opacity = String(clamp(prog(t, cueT - 0.03, 0.09), i === 0 ? 0.85 : 0.0, 1.0));
        el.style.transform = `translate(${(fp.x + recX).toFixed(1)}px, ${recY.toFixed(1)}px) rotate(${(pos.rot + recRot + Math.sin(t * 2.2 + i) * 1.1).toFixed(2)}deg)`;
        applyVelBlur(el, `vb-b${i + 1}`, tkFlyPos(i), t, 18);
      });
      const st = document.getElementById('l8-stamp');
      if (!st) return { sx: 0, sy: 0 };
      const lastCue = Math.min(DUR - 0.45, (tkCues[tkCues.length - 1] || 1.2) + 0.28);
      const sl = slamWithAnticipation(t - lastCue);
      st.style.opacity = String(sl.opacity);
      st.style.transform = `rotate(-5deg) scale(${sl.scale.toFixed(3)})`;
      animateStampBurst('l8-burst', sl.shakeDt);
      return stampShake(sl.shakeDt, 10.5);
    },
  };
});
