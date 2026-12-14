// "Select all shown" ticks every row checkbox that can be approved.
(function () {
  var all = document.getElementById("select-all");
  if (!all) return;
  all.addEventListener("change", function () {
    document.querySelectorAll("input[name=points]:not(:disabled)").forEach(function (box) {
      box.checked = all.checked;
    });
  });
})();
