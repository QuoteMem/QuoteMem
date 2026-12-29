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
    const { version, date, url } = await response.json();
    if (typeof version !== "string" || !/^v[0-9]+\.[0-9]+\.[0-9]+$/.test(version) ||
        typeof date !== "string" || !/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(date) ||
        typeof url !== "string" || url.toLowerCase() !== `https://github.com/quotemem/quotemem/releases/tag/${version}`) return;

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
    block.hidden = false;
  } catch {
    // The static homepage works without release metadata.
  }
}

const releaseBlock = document.querySelector("[data-release]");
if (releaseBlock && location.protocol !== "file:") showRelease(releaseBlock);

// Start each muted preview once. Leave playback to the visitor after that.
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
const previews = document.querySelectorAll(".film video");
const { play, pause } = document.getElementById("main").dataset;

// One small button in place of the browser's control bar, which covers the picture.
for (const video of previews) {
  const button = document.createElement("button");
  const show = () => {
    button.toggleAttribute("data-on", !video.paused);
    button.setAttribute("aria-label", video.paused ? play : pause);
  };
  const toggle = () => {
    if (video.paused) video.play().catch(() => {});
    else video.pause();
  };
  button.type = "button";
  button.className = "play";
  button.addEventListener("click", toggle);
  video.addEventListener("click", toggle);
  video.addEventListener("play", show);
  video.addEventListener("pause", show);
  video.controls = false;
  video.after(button);
  show();
}
if ("IntersectionObserver" in window) {
  const observer = new IntersectionObserver(entries => {
    for (const { target, intersectionRatio } of entries) {
      if (intersectionRatio < 0.25 || reducedMotion.matches) continue;
      observer.unobserve(target);
      if (target.muted && !target.currentTime && target.canPlayType("video/mp4")) {
        target.play().catch(() => {}); // The button still works if autoplay is blocked.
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
