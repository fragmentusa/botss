// Медленный мягкий снег. Отключить: в index.html убрать <script src="snow.js">.
(function () {
  if (window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  var c = document.createElement("canvas");
  c.style.cssText = "position:fixed;inset:0;width:100%;height:100%;pointer-events:none;z-index:60";
  document.body.appendChild(c);
  var x = c.getContext("2d"), W = 0, H = 0, dpr = Math.min(window.devicePixelRatio || 1, 2), flakes = [];
  function size() {
    W = innerWidth; H = innerHeight;
    c.width = W * dpr; c.height = H * dpr; x.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  function make(top) {
    var r = Math.random() * 2.2 + 0.8;               // размер 0.8–3 px
    return { x: Math.random() * W, y: top ? -10 : Math.random() * H, r: r,
      vy: 8 + r * 5 + Math.random() * 6,             // px/сек, медленно
      amp: 8 + Math.random() * 18, ph: Math.random() * 6.28, fr: 0.25 + Math.random() * 0.35,
      a: 0.35 + Math.random() * 0.5 };
  }
  size(); addEventListener("resize", size);
  var n = Math.round(Math.min(70, Math.max(30, W / 7)));
  for (var i = 0; i < n; i++) flakes.push(make(false));
  var last = performance.now(), t = 0;
  function frame(now) {
    var dt = Math.min(0.05, (now - last) / 1000); last = now; t += dt;
    var light = document.documentElement.getAttribute("data-theme") === "light";
    var rgb = light ? "120,150,200" : "255,255,255";
    x.clearRect(0, 0, W, H);
    for (var i = 0; i < flakes.length; i++) {
      var f = flakes[i];
      f.y += f.vy * dt;
      var px = f.x + Math.sin(t * f.fr + f.ph) * f.amp;
      if (f.y > H + 10) { flakes[i] = make(true); continue; }
      x.beginPath(); x.arc(px, f.y, f.r, 0, 6.283);
      x.fillStyle = "rgba(" + rgb + "," + f.a + ")"; x.fill();
    }
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);
})();
