(function () {
  "use strict";

  var year = document.getElementById("year");
  if (year) {
    year.textContent = String(new Date().getFullYear());
  }

  var button = document.getElementById("hello");
  var out = document.getElementById("out");
  var messages = [
    "Namaste! Ye page chal raha hai.",
    "Achha kaam, ab text badlo.",
    "Sab theek hai. Phone par bhi kholo."
  ];
  var index = 0;

  if (button && out) {
    button.addEventListener("click", function () {
      out.textContent = messages[index % messages.length];
      index += 1;
    });
  }
})();
