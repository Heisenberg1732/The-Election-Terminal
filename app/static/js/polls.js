// Filters the /polls page's own real race cards (see routes_map.py's
// own polls_page) by state, election type, and office -- purely client
// side, since every real card is already rendered on the page (this
// page has no map/live-updating content of its own to keep in sync
// with, unlike map_app.js's own much larger job). A card's own real
// data-state/data-election-type/data-office attributes (set directly
// from the same real `entries` the page itself was built from) are
// what's matched against, never a second, separately-fetched dataset
// that could drift from what's actually on screen.
(function () {
  const stateSelect = document.getElementById("polls-filter-state");
  const electionTypeSelect = document.getElementById("polls-filter-election-type");
  const officeSelect = document.getElementById("polls-filter-office");
  const resetBtn = document.getElementById("polls-filter-reset");
  const emptyHint = document.getElementById("polls-filter-empty-hint");
  if (!stateSelect || !electionTypeSelect || !officeSelect) return;

  function applyFilters() {
    const state = stateSelect.value;
    const electionType = electionTypeSelect.value;
    const office = officeSelect.value;
    const anyFilterActive = Boolean(state || electionType || office);
    if (resetBtn) resetBtn.classList.toggle("hidden", !anyFilterActive);

    let anyCardVisible = false;
    document.querySelectorAll(".polls-office-group").forEach((group) => {
      let groupHasVisibleCard = false;
      group.querySelectorAll(".polls-card").forEach((card) => {
        const isMisc = card.dataset.misc === "true";
        // A Misc. card (Generic Ballot, a TopicPoll series) has no real
        // state/office/election-type of its own to match against --
        // shown only in the real, unfiltered "show everything" default
        // view, hidden the instant any one filter narrows the page down
        // to something it genuinely isn't part of.
        const matches = isMisc
          ? !anyFilterActive
          : (!state || card.dataset.state === state) &&
            (!electionType || card.dataset.electionType === electionType) &&
            (!office || card.dataset.office === office);
        card.classList.toggle("polls-card-filtered-out", !matches);
        if (matches) groupHasVisibleCard = true;
      });
      group.classList.toggle("polls-group-filtered-out", !groupHasVisibleCard);
      if (groupHasVisibleCard) anyCardVisible = true;
    });

    document.querySelectorAll(".polls-section").forEach((section) => {
      const sectionHasVisibleGroup = section.querySelector(".polls-office-group:not(.polls-group-filtered-out)") != null;
      section.classList.toggle("polls-section-filtered-out", !sectionHasVisibleGroup);
    });

    if (emptyHint) emptyHint.classList.toggle("hidden", anyCardVisible);
  }

  [stateSelect, electionTypeSelect, officeSelect].forEach((el) => {
    el.addEventListener("change", applyFilters);
  });
  if (resetBtn) {
    resetBtn.addEventListener("click", () => {
      stateSelect.value = "";
      electionTypeSelect.value = "";
      officeSelect.value = "";
      applyFilters();
    });
  }

  // New polls while this page is open: swap the cards for the server's current ones, keeping the chosen filters (no reload, no scroll jump).
  let refreshing = false;
  window.addEventListener("polling:changed", () => {
    if (refreshing) return;
    refreshing = true;
    fetch(window.location.href, { cache: "no-cache", headers: { "X-Requested-With": "polling-refresh" } })
      .then((r) => (r.ok ? r.text() : Promise.reject(new Error("HTTP " + r.status))))
      .then((html) => {
        const fresh = Array.from(new DOMParser().parseFromString(html, "text/html").querySelectorAll(".polls-section"));
        const old = Array.from(document.querySelectorAll(".polls-section"));
        if (!fresh.length) return;                                     // keep the last good cards over an empty answer
        const anchor = old.length ? old[0].previousElementSibling : emptyHint;
        old.forEach((node) => node.remove());
        let after = anchor;
        fresh.forEach((node) => { after.insertAdjacentElement("afterend", node); after = node; });
        applyFilters();
      })
      .catch(() => {})
      .finally(() => { refreshing = false; });
  });
})();
