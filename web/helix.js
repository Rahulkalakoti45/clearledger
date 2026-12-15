// "Memory helix": a rotating 3D double helix of glowing particles.
// Each strand is the ledger of decisions; rungs are precedents linking them; bright
// pulses travelling along the strands are new decisions being learned.
// Plain canvas 2D with a hand-rolled perspective projection: no libraries.
(function () {
  const TAU = Math.PI * 2;

  function sprite(rgb, size = 64) {
    const c = document.createElement("canvas");
    c.width = c.height = size;
    const g = c.getContext("2d");
    const grad = g.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
    grad.addColorStop(0, `rgba(${rgb},1)`);
    grad.addColorStop(0.18, `rgba(${rgb},0.85)`);
    grad.addColorStop(0.45, `rgba(${rgb},0.18)`);
    grad.addColorStop(1, `rgba(${rgb},0)`);
    g.fillStyle = grad;
    g.fillRect(0, 0, size, size);
    return c;
  }

  function gauss() {
    return (Math.random() + Math.random() + Math.random() - 1.5) / 1.5;
  }

  window.MemoryHelix = function (canvas, opts = {}) {
    const o = Object.assign({
      centerX: 0.68, centerY: 0.5, scale: 1, particles: 2200, turns: 3.2, interactive: true,
    }, opts);
    const ctx = canvas.getContext("2d");
    const dpr = Math.min(devicePixelRatio || 1, 2);
    // Glowing particles on dark (added together); deeper, solid ones on light (drawn over).
    const palettes = {
      dark: {
        teal: sprite("94,234,212"), green: sprite("52,211,153"), mint: sprite("190,250,225"),
        amber: sprite("251,191,36"), white: sprite("240,255,250"), line: "94,234,212", lineA: 0.07,
        blend: "lighter", alpha: 1,
      },
      light: {
        teal: sprite("13,148,136"), green: sprite("5,150,105"), mint: sprite("45,212,191"),
        amber: sprite("217,119,6"), white: sprite("15,118,110"), line: "13,148,136", lineA: 0.16,
        blend: "source-over", alpha: 0.62,
      },
    };
    let palette = palettes.dark;
    let W = 0, H = 0, R = 0, len = 0, t0 = performance.now();
    let mx = 0, my = 0, tx = 0, ty = 0;

    // Particles: positions in helix space (u along the axis 0..1, strand, jitter)
    const pts = [];
    for (let i = 0; i < o.particles; i++) {
      const kind = Math.random();
      if (kind < 0.72) {
        // strand cloud
        pts.push({ u: Math.random(), s: Math.random() < 0.5 ? 0 : 1, jr: gauss() * 0.09, jy: gauss() * 0.012,
          jz: gauss() * 0.09, size: 0.5 + Math.random() * 1.3,
          img: Math.random() < 0.035 ? "amber" : Math.random() < 0.5 ? "teal" : "green" });
      } else if (kind < 0.9) {
        // rungs: particles between the strands
        const u = Math.floor(Math.random() * 46) / 46;
        pts.push({ u, rung: Math.random(), jr: gauss() * 0.02, jy: gauss() * 0.004, jz: gauss() * 0.02,
          size: 0.35 + Math.random() * 0.7, img: "mint" });
      } else {
        // halo dust
        pts.push({ u: Math.random(), halo: true, a: Math.random() * TAU, rr: 1.4 + Math.random() * 1.8,
          size: 0.3 + Math.random() * 0.8, img: Math.random() < 0.5 ? "teal" : "mint" });
      }
    }
    const pulses = Array.from({ length: 7 }, (_, i) => ({ u: i / 7, s: i % 2, v: 0.035 + Math.random() * 0.04 }));

    function resize() {
      W = canvas.width = canvas.offsetWidth * dpr;
      H = canvas.height = canvas.offsetHeight * dpr;
      R = Math.min(W, H) * 0.17 * o.scale;
      len = H * 1.15 * o.scale;
    }

    function point(u, strand, phase) {
      const a = u * o.turns * TAU + phase + strand * Math.PI;
      return [Math.cos(a) * R, (u - 0.5) * len, Math.sin(a) * R];
    }

    function project(x, y, z, rotY, tilt) {
      // rotate around Y, then tilt around X, then perspective
      const cy = Math.cos(rotY), sy = Math.sin(rotY);
      let x1 = x * cy + z * sy, z1 = -x * sy + z * cy;
      const ct = Math.cos(tilt), st = Math.sin(tilt);
      const y1 = y * ct - z1 * st;
      z1 = y * st + z1 * ct;
      const f = (H * 1.1) / (H * 1.1 + z1);
      const cx = typeof o.centerX === "function" ? o.centerX() : o.centerX;
      return [W * cx + x1 * f, H * o.centerY + y1 * f, f, z1];
    }

    if (o.interactive) {
      addEventListener("pointermove", (e) => {
        tx = (e.clientX / innerWidth - 0.5) * 0.5;
        ty = (e.clientY / innerHeight - 0.5) * 0.3;
      });
    }

    const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
    function frame(now) {
      if (!canvas.isConnected) return; // stop when the view is replaced
      const t = (now - t0) / 1000;
      mx += (tx - mx) * 0.04; my += (ty - my) * 0.04;
      const rotY = t * 0.22 + mx, tilt = 0.32 + my, phase = 0;
      ctx.clearRect(0, 0, W, H);
      palette = document.documentElement.dataset.theme === "light" ? palettes.light : palettes.dark;
      ctx.globalCompositeOperation = palette.blend;

      for (const p of pts) {
        let x, y, z;
        if (p.halo) {
          const a = p.a + t * 0.05;
          x = Math.cos(a) * R * p.rr; z = Math.sin(a) * R * p.rr; y = (p.u - 0.5) * len * 1.05;
        } else if (p.rung !== undefined) {
          const A = point(p.u, 0, phase), B = point(p.u, 1, phase);
          x = A[0] + (B[0] - A[0]) * p.rung + p.jr * R; y = A[1] + p.jy * len; z = A[2] + (B[2] - A[2]) * p.rung + p.jz * R;
        } else {
          const P = point(p.u, p.s, phase);
          x = P[0] + p.jr * R; y = P[1] + p.jy * len; z = P[2] + p.jz * R;
        }
        const [sx, sy, f, z1] = project(x, y, z, rotY, tilt);
        const depth = Math.max(0.15, Math.min(1, 0.65 - z1 / (R * 3)));
        const edge = 1 - Math.pow(Math.abs(p.u - 0.5) * 2, 6); // fade the helix ends
        const s = p.size * f * 9 * dpr * (p.halo ? 0.8 : 1);
        ctx.globalAlpha = depth * edge * (p.halo ? 0.35 : 0.9) * palette.alpha;
        ctx.drawImage(palette[p.img], sx - s / 2, sy - s / 2, s, s);
      }

      // rung lines (precedent links)
      ctx.globalAlpha = 1;
      for (let k = 0; k < 46; k++) {
        const u = k / 46;
        const A = project(...point(u, 0, phase), rotY, tilt), B = project(...point(u, 1, phase), rotY, tilt);
        const edge = 1 - Math.pow(Math.abs(u - 0.5) * 2, 6);
        ctx.strokeStyle = `rgba(${palette.line},${palette.lineA * edge})`;
        ctx.lineWidth = dpr;
        ctx.beginPath(); ctx.moveTo(A[0], A[1]); ctx.lineTo(B[0], B[1]); ctx.stroke();
      }

      // pulses: new decisions travelling the strand, with a trail
      for (const pl of pulses) {
        pl.u += pl.v / 60;
        if (pl.u > 1) { pl.u = 0; pl.s = Math.random() < 0.5 ? 0 : 1; }
        for (let k = 0; k < 14; k++) {
          const u = pl.u - k * 0.006;
          if (u < 0) break;
          const [sx, sy, f] = project(...point(u, pl.s, phase), rotY, tilt);
          const edge = 1 - Math.pow(Math.abs(u - 0.5) * 2, 6);
          const s = (k === 0 ? 34 : 18 - k) * f * dpr;
          ctx.globalAlpha = edge * (k === 0 ? 1 : 0.5 * (1 - k / 14));
          ctx.drawImage(k === 0 ? palette.white : palette.green, sx - s / 2, sy - s / 2, s, s);
        }
      }
      ctx.globalAlpha = 1;
      ctx.globalCompositeOperation = "source-over";
      if (!reduce) requestAnimationFrame(frame);
    }

    addEventListener("resize", resize);
    resize();
    requestAnimationFrame(frame);
  };
})();
