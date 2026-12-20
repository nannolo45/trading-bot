// Trading bot: reload the page by itself when it stays blank.
// Added to Streamlit's index.html when the Docker image is built (docker/add_watchdog.py).
// Every page of the app shows a title (or the password box) within a few seconds. If nothing has
// appeared after WAIT_MS, the connection to the app got stuck (phone woke up, network switched,
// the NAS restarted) and a reload fixes it, so do that reload for the user. At most a few
// times in a row, so a real outage shows Streamlit's own error instead of reloading forever.
(function () {
  var WAIT_MS = 20000, MAX_TRIES = 3, KEY = "tb-watchdog";
  function painted() {
    return !!document.querySelector(
      '[data-testid="stMain"] h1, [data-testid="stMain"] input, [data-testid="stException"]');
  }
  function tries() {
    try {
      var s = JSON.parse(sessionStorage.getItem(KEY) || "{}");
      return Date.now() - (s.t || 0) < 5 * 60000 ? s.n || 0 : 0;
    } catch (e) { return 0; }
  }
  function check() {
    if (painted()) { try { sessionStorage.removeItem(KEY); } catch (e) {} return; }
    if (document.visibilityState !== "visible") return;     // try again when the tab is shown
    var n = tries();
    if (n >= MAX_TRIES) return;
    try { sessionStorage.setItem(KEY, JSON.stringify({ n: n + 1, t: Date.now() })); } catch (e) {}
    location.reload();
  }
  var timer = null;
  function arm() { clearTimeout(timer); timer = setTimeout(check, WAIT_MS); }
  window.addEventListener("load", arm);
  // Coming back to a tab that was in the background (phone locked, other app): check again.
  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "visible" && !painted()) arm();
  });
})();
