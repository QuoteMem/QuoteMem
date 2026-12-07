"use strict";

for (const button of document.querySelectorAll("[data-copy]")) {
  const command = button.closest(".command");
  const code = command.querySelector("code");
  const status = command.querySelector("[role=status]");
  const label = button.textContent;
  let reset;

  button.hidden = false;
  button.addEventListener("click", async () => {
    clearTimeout(reset);
    status.textContent = "";
    try {
      await navigator.clipboard.writeText(code.textContent.trim());
      button.textContent = button.dataset.done;
      status.textContent = button.dataset.done;
      reset = setTimeout(() => { button.textContent = label; }, 2000);
    } catch {
      button.textContent = label;
      const selection = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(code);
      selection.removeAllRanges();
      selection.addRange(range);
      status.textContent = button.dataset.fallback;
    }
  });
}
