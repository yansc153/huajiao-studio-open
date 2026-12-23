window.registerLayout2D('ED_L05_DiagonalClash', ({ P, CUES, DUR, CFG, content, helpers }) => {
  const {
    clamp, expoOut, prog, slamWithAnticipation, impulseRecoil, stampShake,
    stampBurstHtml, animateStampBurst, shutterHtml, animateShutter, esc, illusImg,
  } = helpers;
  const oldLabel = esc(P.old_label || 'BEFORE');
  const oldText = esc(P.old_text || P.line1 || '');
  const newLabel = esc(P.new_label || 'AFTER');
  const newText = esc(P.new_text || P.line2 || '');
  const badge = esc(P.badge || P.stamp || '');
  content.innerHTML = `
    <div data-depth="0.96" style="position:absolute;left:-60px;right:-60px;top:116px;height:420px;background:#222220;transform:rotate(-3deg);border-bottom:10px solid #CF623B;box-shadow:0 16px 32px rgba(0,0,0,0.32);z-index:10;">
      <div style="transform:rotate(3deg);padding:44px 118px 0 118px;">
        <div style="font-family:'EdMono',sans-serif;font-size:28px;color:#A99F8C;letter-spacing:0.12em;">✕ ${oldLabel}</div>
        <div id="l5-old" style="position:relative;display:inline-block;margin-top:14px;">
          ${shutterHtml('l5-old-txt', oldText, 'font-size:94px;line-height:1.1;color:#EAE2D1;')}
          <svg viewBox="0 0 600 110" style="position:absolute;inset:-6px -12px;width:calc(100% + 24px);height:calc(100% + 12px);overflow:visible;">
            <path id="l5-x1" d="M 10 64 L 590 46" stroke="#CF623B" stroke-width="14" stroke-linecap="round" stroke-dasharray="620" stroke-dashoffset="620"/>
          </svg>
        </div>
      </div>
    </div>
    <div data-depth="1.02" class="benday-paper" style="position:absolute;left:-60px;right:-60px;top:528px;height:620px;background-color:#DDD4C0;transform:rotate(-3deg);z-index:8;">
      <div style="transform:rotate(3deg);padding:76px 136px 0 388px;text-align:right;">
        <div style="font-family:'EdMono',sans-serif;font-size:28px;color:#2B4D8A;letter-spacing:0.12em;">✓ ${newLabel}</div>
        <div id="l5-new" style="margin-top:14px;">
          ${shutterHtml('l5-new-txt', newText, 'font-size:78px;line-height:1.10;color:#1B1A18;')}
        </div>
        ${badge ? `<div style="position:relative;display:inline-block;margin-top:26px;">
          ${stampBurstHtml('l5-burst')}
          <div id="l5-badge" data-depth="1.26" class="stamp-solid" style="opacity:0;">${badge}</div>
        </div>` : ''}
      </div>
    </div>
    <div id="l5-illus" data-depth="1.18" style="position:absolute;left:42px;top:418px;width:306px;height:306px;z-index:22;display:flex;align-items:center;justify-content:center;">
      ${illusImg(CFG.illus, 'l5-img', 'illus-drop', 'max-width:100%;max-height:100%;object-fit:contain;')}
    </div>
  `;
  return {
    camOpts: { entrySlam: true, zoomEnd: 1.025, panAmpX: 2.5, panAmpY: -2.5, persp3D: false },
    seek: (t) => {
      animateShutter('l5-old-txt', t, 0.0, 1);
      const strikeT = (CUES[1] || 0.72) - 0.12;
      const pStrike = expoOut(prog(t, strikeT, 0.30));
      document.getElementById('l5-x1').setAttribute('stroke-dashoffset', String(620 * (1 - pStrike)));
      const newT = CUES[1] || 0.78;
      animateShutter('l5-new-txt', t, newT - 0.10, -1);
      document.getElementById('l5-new').style.opacity = String(clamp(prog(t, newT - 0.14, 0.16), 0.20, 1));
      const amp = t > 1.3 ? Math.max(0.15, 1.0 - (t - 1.3) * 1.2) : 1.0;
      const bob = Math.sin(t * 2.8) * 12 * amp;
      const recoilI = impulseRecoil(t, strikeT + 0.16, 18.0);
      document.getElementById('l5-illus').style.transform = `translateY(${(bob + recoilI).toFixed(1)}px) rotate(${(-5 + Math.sin(t * 2.2) * 3.8 * amp).toFixed(2)}deg)`;
      const bg = document.getElementById('l5-badge');
      if (!bg) return { sx: 0, sy: 0 };
      const stT = CUES[2] || Math.min(DUR * 0.62, 1.35);
      const sl = slamWithAnticipation(t - stT);
      bg.style.opacity = String(sl.opacity);
      bg.style.transform = `scale(${sl.scale.toFixed(3)}) rotate(${-2 + Math.sin(t * 2.7) * 0.6 * amp}deg)`;
      animateStampBurst('l5-burst', sl.shakeDt);
      return stampShake(sl.shakeDt, 10.5);
    },
  };
});
