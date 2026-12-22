// The pages where the patient tells the arrival: the CPF and the date are shaped while typed, the
// kiosk's keypad works on its field, and a step left unfinished goes back to the start, so what one
// person typed never waits on the screen for the next one. Without this script the plain fields work.
const SHAPES = {
  cpf: (digits) =>
    digits
      .slice(0, 11)
      .replace(/^(\d{3})(\d)/, "$1.$2")
      .replace(/^(\d{3}\.\d{3})(\d)/, "$1.$2")
      .replace(/^(\d{3}\.\d{3}\.\d{3})(\d)/, "$1-$2"),
  date: (digits) =>
    digits
      .slice(0, 8)
      .replace(/^(\d{2})(\d)/, "$1/$2")
      .replace(/^(\d{2}\/\d{2})(\d)/, "$1/$2"),
};

const digitsOf = (text) => text.replace(/\D/g, "");

function shape(field, digits) {
  field.value = SHAPES[field.dataset.shape](digits);
}

for (const field of document.querySelectorAll("input[data-shape]")) {
  if (field.value) shape(field, digitsOf(field.value));
  field.addEventListener("input", (event) => {
    // Correcting in the middle of the text keeps the caret: only what is typed at the end is shaped.
    const atEnd = field.selectionStart === field.value.length;
    const erasing = (event.inputType || "").startsWith("delete");
    if (atEnd && !erasing) shape(field, digitsOf(field.value));
  });
}

for (const keypad of document.querySelectorAll("[data-keypad]")) {
  const field = document.getElementById(keypad.dataset.keypad);
  if (!field) continue;
  keypad.hidden = false;
  field.setAttribute("inputmode", "none"); // The keys are on the page: the tablet's own keyboard stays closed.
  keypad.addEventListener("click", (event) => {
    const key = event.target.closest("button[data-key]");
    if (!key) return;
    const digits = digitsOf(field.value);
    if (key.dataset.key === "clear") field.value = "";
    else if (key.dataset.key === "erase") shape(field, digits.slice(0, -1));
    else shape(field, digits + key.dataset.key);
  });
}

const page = document.querySelector("[data-idle-seconds]");
if (page) {
  const start = () => window.location.replace(window.location.pathname);
  let timer = window.setTimeout(start, Number(page.dataset.idleSeconds) * 1000);
  const again = () => {
    window.clearTimeout(timer);
    timer = window.setTimeout(start, Number(page.dataset.idleSeconds) * 1000);
  };
  for (const name of ["pointerdown", "keydown", "input"]) document.addEventListener(name, again);
}
