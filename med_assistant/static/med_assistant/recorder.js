// The recorder of the assistant's page (#52): the browser's MediaRecorder records the consultation
// and, on stop, the audio is put in the form's file field and sent. Without MediaRecorder, the
// form stays as it is: the physician sends a file recorded elsewhere. Nothing is kept by the page.
(function () {
  "use strict";

  var TYPES = [
    ["audio/webm;codecs=opus", "webm"],
    ["audio/ogg;codecs=opus", "ogg"],
    ["audio/mp4", "m4a"],
  ];
  // About 50 minutes at 24 kbit/s stays under the app's limit of the attachment.
  var BITS_PER_SECOND = 24000;
  var MAX_SECONDS = 50 * 60;

  function supported() {
    if (!window.MediaRecorder || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      return null;
    }
    for (var index = 0; index < TYPES.length; index += 1) {
      if (MediaRecorder.isTypeSupported(TYPES[index][0])) {
        return TYPES[index];
      }
    }
    return null;
  }

  function clock(seconds) {
    var minutes = Math.floor(seconds / 60);
    var rest = seconds % 60;
    return minutes + ":" + (rest < 10 ? "0" : "") + rest;
  }

  function setUp(form) {
    var kind = supported();
    var controls = form.querySelector("[data-recorder-controls]");
    var start = form.querySelector("[data-recorder-start]");
    var stop = form.querySelector("[data-recorder-stop]");
    var status = form.querySelector("[data-recorder-status]");
    var input = form.querySelector("input[type=file][name=audio]");
    if (!kind || !controls || !start || !stop || !status || !input || typeof DataTransfer === "undefined") {
      return;
    }
    controls.hidden = false;
    var recorder = null;
    var chunks = [];
    var timer = null;
    var seconds = 0;

    function finish() {
      if (recorder && recorder.state !== "inactive") {
        recorder.stop();
      }
    }

    start.addEventListener("click", function () {
      navigator.mediaDevices.getUserMedia({ audio: true }).then(function (stream) {
        chunks = [];
        seconds = 0;
        recorder = new MediaRecorder(stream, { mimeType: kind[0], audioBitsPerSecond: BITS_PER_SECOND });
        recorder.addEventListener("dataavailable", function (event) {
          if (event.data && event.data.size) {
            chunks.push(event.data);
          }
        });
        recorder.addEventListener("stop", function () {
          window.clearInterval(timer);
          stream.getTracks().forEach(function (track) {
            track.stop();
          });
          var file = new File(chunks, "consulta." + kind[1], { type: kind[0].split(";")[0] });
          chunks = [];
          var transfer = new DataTransfer();
          transfer.items.add(file);
          input.files = transfer.files;
          stop.disabled = true;
          status.textContent = form.dataset.sendingText || "";
          form.submit();
        });
        recorder.start(10000);
        start.disabled = true;
        stop.disabled = false;
        status.textContent = (form.dataset.recordingText || "") + " 0:00";
        timer = window.setInterval(function () {
          seconds += 1;
          status.textContent = (form.dataset.recordingText || "") + " " + clock(seconds);
          if (seconds >= MAX_SECONDS) {
            finish();
          }
        }, 1000);
      }, function () {
        status.textContent = form.dataset.deniedText || "";
      });
    });
    stop.addEventListener("click", finish);
  }

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("form[data-recorder]").forEach(setUp);
  });
})();
