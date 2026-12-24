// Mount the static BoardUI components before app.js binds its controls.
document.getElementById("date-stats").outerHTML = uiParts.stats;
document.getElementById("stock-stats").outerHTML = uiParts.stockStats;
document.getElementById("stock-query-form").insertAdjacentHTML("beforebegin", uiParts.queryHeading);
for (const part of [...uiParts.buttons, ...uiParts.stockEditorHeadings, ...uiParts.dateStatusChips]) document.getElementById(part.id).outerHTML = part.html;
document.getElementById("loading-placeholder").innerHTML = uiParts.loading;

globalThis.stockCardEditButton = uiParts.stockCardEditButton;

for (const {id, html} of uiParts.scrollFades) {
  const scroller = document.getElementById(id);
  scroller.insertAdjacentHTML("afterend", html);
  const layers = scroller.nextElementSibling.children;
  scroller.addEventListener("scroll", () => {
    const progress = Math.min(1, Math.max(0, scroller.scrollTop) / uiParts.scrollFadeDistance);
    for (const layer of layers) layer.style.opacity = progress;
  }, {passive: true});
}
