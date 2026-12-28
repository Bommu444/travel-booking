// Loads a real photo of each place from Wikipedia (needs internet in the browser)
document.querySelectorAll("img[data-wiki]").forEach(async img => {
  try {
    const r = await fetch("https://en.wikipedia.org/api/rest_v1/page/summary/" + encodeURIComponent(img.dataset.wiki));
    const d = await r.json();
    if (d.thumbnail) img.src = d.thumbnail.source;
  } catch (e) { console.warn("Photo not loaded", e); }
});
