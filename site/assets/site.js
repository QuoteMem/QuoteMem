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

async function showRelease(block) {
  try {
    const response = await fetch(block.dataset.release, {
      mode: "same-origin",
      redirect: "error",
      cache: "no-cache",
    });
    if (!response.ok) return;
    const { version, date, url, summary } = await response.json();
    if (typeof version !== "string" || !/^v[0-9]+\.[0-9]+\.[0-9]+$/.test(version) ||
        typeof date !== "string" || !/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(date) ||
        typeof url !== "string" || url.toLowerCase() !== `https://github.com/quotemem/quotemem/releases/tag/${version}` ||
        typeof summary !== "string" || [...summary].length > 280) return;

    const published = new Date(`${date}T00:00:00Z`);
    if (published.toISOString().slice(0, 10) !== date) return;

    block.querySelector("strong").textContent = version;
    const time = block.querySelector("time");
    time.dateTime = date;
    time.textContent = new Intl.DateTimeFormat(document.documentElement.lang, {
      dateStyle: "medium",
      timeZone: "UTC",
    }).format(published);
    block.querySelector("a").href = url;
    const excerpt = block.querySelector(".release-summary");
    // Release notes are in English: the Chinese page links to them instead.
    excerpt.textContent = summary;
    excerpt.hidden = !summary || document.documentElement.lang !== "en";
    block.hidden = false;
  } catch {
    // The static homepage works without release metadata.
  }
}

const releaseBlock = document.querySelector("[data-release]");
if (releaseBlock && location.protocol !== "file:") showRelease(releaseBlock);

// Start each muted preview once. Leave playback to the visitor after that.
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
const previews = document.querySelectorAll(".demo video");
if ("IntersectionObserver" in window) {
  const observer = new IntersectionObserver(entries => {
    for (const { target, intersectionRatio } of entries) {
      if (intersectionRatio < 0.25 || reducedMotion.matches) continue;
      observer.unobserve(target);
      if (target.muted && !target.currentTime && target.canPlayType("video/mp4")) {
        target.play().catch(() => {}); // The native controls still work if autoplay is blocked.
      }
    }
  }, { threshold: 0.25 });
  for (const preview of previews) observer.observe(preview);
}

reducedMotion.addEventListener("change", () => {
  if (reducedMotion.matches) {
    for (const preview of previews) preview.pause();
  }
});
