// Poll Grading directory: as-you-type organization search and the sort drop-down.
// The page works without this script (the form submits normally); this only adds the suggestion list and applies a new sort at once.
(function () {
  "use strict";
  const form = document.getElementById("poll-grading-filters");
  const input = document.getElementById("pg-q");
  const list = document.getElementById("pg-suggest");
  const sort = document.getElementById("pg-sort");
  if (!form || !input || !list) return;

  if (sort) sort.addEventListener("change", () => form.submit());

  let timer = null;
  let requestId = 0;
  let active = -1;
  let items = [];
  let controller = null;

  function close() {
    ++requestId;
    clearTimeout(timer);
    controller?.abort();
    controller = null;
    list.hidden = true;
    list.textContent = "";
    input.setAttribute("aria-expanded", "false");
    active = -1;
    items = [];
  }

  function highlight(index) {
    active = index;
    Array.from(list.children).forEach((li, i) => li.classList.toggle("active", i === index));
  }

  function render(matches, query) {
    list.textContent = "";
    items = matches;
    if (!matches.length) {
      close();
      return;
    }
    const lower = query.toLowerCase();
    matches.forEach((m, i) => {
      const li = document.createElement("li");
      li.setAttribute("role", "option");
      const at = m.name.toLowerCase().indexOf(lower);
      if (at >= 0) {
        li.append(m.name.slice(0, at));
        const strong = document.createElement("strong");
        strong.textContent = m.name.slice(at, at + query.length);
        li.append(strong, m.name.slice(at + query.length));
      } else {
        li.textContent = m.name;
      }
      li.addEventListener("mousedown", (event) => {
        event.preventDefault();
        window.location.href = "/polls/grading/" + encodeURIComponent(m.id);
      });
      li.addEventListener("mouseenter", () => highlight(i));
      list.appendChild(li);
    });
    list.hidden = false;
    input.setAttribute("aria-expanded", "true");
    active = -1;
  }

  async function lookup() {
    const query = input.value.trim();
    if (!query) {
      close();
      return;
    }
    const mine = ++requestId;
    controller?.abort();
    controller = new AbortController();
    try {
      const response = await fetch("/api/poll-grading-suggest?q=" + encodeURIComponent(query), { signal: controller.signal });
      if (!response.ok || mine !== requestId) return;
      const data = await response.json();
      if (mine !== requestId || input.value.trim() !== query || document.activeElement !== input) return;
      render(data.matches || [], query);
    } catch (error) {
      if (mine === requestId && error.name !== "AbortError") close(); // an old failure must not dismiss newer suggestions
    }
  }

  input.addEventListener("input", () => {
    close(); // invalidate immediately, including the debounce and JSON-body window
    timer = setTimeout(lookup, 120);
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown" && items.length) {
      event.preventDefault();
      highlight((active + 1) % items.length);
    } else if (event.key === "ArrowUp" && items.length) {
      event.preventDefault();
      highlight((active - 1 + items.length) % items.length);
    } else if (event.key === "Enter" && active >= 0) {
      event.preventDefault();
      window.location.href = "/polls/grading/" + encodeURIComponent(items[active].id);
    } else if (event.key === "Escape") {
      close();
    }
  });
  input.addEventListener("blur", () => setTimeout(close, 100));
  input.addEventListener("focus", () => { if (input.value.trim()) lookup(); });
})();
