// Optional script of the room's page (#230): the page works without it.
//
// The form that enters the call opens the video in another window (target="_blank"). With the script, this
// page then goes on to the encounter: it submits the form named by data-then-submit, which writes the
// teleconsultation in the draft and opens it. "follow" tells the entry that the record comes from here,
// so the draft is written once and never under who is already typing in it.
(function () {
  "use strict";

  document.querySelectorAll("form[data-then-submit]").forEach(function (form) {
    var next = document.getElementById(form.dataset.thenSubmit);
    if (!next) {
      return;
    }
    form.addEventListener("submit", function () {
      if (!form.elements.follow) {
        var follow = document.createElement("input");
        follow.type = "hidden";
        follow.name = "follow";
        follow.value = "1";
        form.appendChild(follow);
      }
      // After the entry was recorded by the other window's request, which locks the room first.
      window.setTimeout(function () {
        next.requestSubmit();
      }, 1200);
    });
  });
})();
