// "Salvar ou imprimir" on the receipt: the browser's print dialog, shown only when this script runs.
for (const button of document.querySelectorAll("button[data-portal-print]")) {
  button.hidden = false;
  button.addEventListener("click", () => window.print());
}
