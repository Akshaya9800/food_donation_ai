// Confirmation prompts for forms marked with data-confirm.
document.addEventListener("submit", function (e) {
  var msg = e.target.getAttribute("data-confirm");
  if (msg && !window.confirm(msg)) { e.preventDefault(); }
});

// Prevent choosing a collection deadline in the past.
(function () {
  var el = document.getElementById("available_until");
  if (!el) { return; }
  var d = new Date(Date.now() - new Date().getTimezoneOffset() * 60000);
  el.min = d.toISOString().slice(0, 16);
})();
