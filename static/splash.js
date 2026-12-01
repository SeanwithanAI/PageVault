// Plays the logo intro once per browser session. Loaded before the page draws, so a repeat visit never flashes it.
(function () {
  var seen = false;
  try { seen = sessionStorage.getItem("pv-splash") === "1"; sessionStorage.setItem("pv-splash", "1"); } catch (e) {}
  if (seen) document.documentElement.classList.add("nosplash");
  window.__pvSplashStart = Date.now();
})();
