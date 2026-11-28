// Keep the established person icon and party backing when a portrait cannot
// load. This changes presentation only; source records remain available for
// later research or a successful refresh.
(function () {
  "use strict";
  const placeholder = "/static/images/portraits/placeholder.svg";
  const placeholderURL = new URL(placeholder, document.baseURI).href;
  function replaceUnavailable(image) {
    if (!image || image.tagName !== "IMG" ||
        !(image.classList.contains("candidate-photo") || image.classList.contains("poll-bar-photo")) ||
        image.naturalWidth > 0 || image.getAttribute("src") === placeholder || image.src === placeholderURL) return;
    image.removeAttribute("srcset");
    image.src = placeholder;
  }
  document.addEventListener("error", event => replaceUnavailable(event.target), true);
  document.querySelectorAll("img.candidate-photo, img.poll-bar-photo").forEach(image => {
    if (image.getAttribute("src") && image.complete && image.naturalWidth === 0) replaceUnavailable(image);
  });
})();
