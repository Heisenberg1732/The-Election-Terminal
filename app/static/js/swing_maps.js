/* Recorded 2024 presidential -> 2026 general-election margin changes. */
(function () {
  "use strict";
  const panel = document.getElementById("swing-controls");
  const status = document.getElementById("swing-status");
  const key = document.getElementById("swing-key");
  const layer = zoomLayer.append("g").attr("class", "swing-map-layer").style("display", "none");
  const cache = new Map();
  let active = false, generation = 0, timer = null, controller = null, state = null, view = "GEOGRAPHIC", refreshing = false;
  const escape = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const count = value => Number(value).toLocaleString();
  const points = value => Math.abs(value) > 0 && Math.abs(value) < .01 ? "<0.01" : Math.abs(value).toFixed(2);

  async function json(url, signal) {
    const response = await fetch(url, {signal});
    if (!response.ok) throw new Error("Could not load Swing Map data.");
    return response.json();
  }
  function prefetch(fips) {
    if (cache.has(fips)) return cache.get(fips);
    const promise = json(`/api/swing/${fips}/geography`);
    cache.set(fips, promise);
    promise.catch(() => { if (cache.get(fips) === promise) cache.delete(fips); });
    while (cache.size > 2) cache.delete(cache.keys().next().value);
    return promise;
  }
  function fill(row) {
    if (row?.swing_pp == null) return NO_RESULT_COLOR;
    if (Math.abs(row.swing_pp) < 1e-6) return "#f1f1f4";
    const target = row.swing_pp > 0 ? PARTY_COLORS.REP : PARTY_COLORS.DEM;
    return d3.interpolateRgb("#fff", target)(.08 + .5 * Math.min(Math.abs(row.swing_pp)/10, 1));
  }
  function tooltipHtml(row) {
    const baseline = row?.baseline, current = row?.current;
    const values = (data, label) => `<div class="swing-tooltip-section"><strong>${label}</strong><br>Democratic: ${count(data.dem)} (${(100*data.dem/data.total).toFixed(2)}%)<br>Republican: ${count(data.rep)} (${(100*data.rep/data.total).toFixed(2)}%)</div>`;
    let html = `<strong>${escape(row?.name || "")}</strong><br><span>Two-party votes</span>`;
    if (baseline) html += values(baseline,"2024 President");
    if (current) {
      const proxy=current.basis === "house_district_proxy", partial=current.basis === "house_partial";
      const note=proxy?`House-based regional indicator from ${count(current.district_count)} overlapping districts. Exact local votes are unavailable.`:partial?"House-based indicator using available county-part votes. Local geographic coverage is incomplete.":`Across ${count(current.contest_count)} available contests`;
      const totals=proxy?"":`<br><br>Democratic vote selections: ${count(current.dem)}<br>Republican vote selections: ${count(current.rep)}<br><small>Selections across ${partial?"reported House county parts":"contests"}; not unique voters.</small>`;
      html += `<div class="swing-tooltip-section"><strong>2026 general trend${proxy||partial?" — House indicator":""}</strong><br>Democratic average: ${Number(current.dem_share).toFixed(2)}%<br>Republican average: ${Number(current.rep_share).toFixed(2)}%<br><small>${note}</small>${totals}</div>`;
    }
    if (row?.swing_pp != null) {
      const direction = Math.abs(row.swing_pp) < 1e-6 ? "No change in margin" : `${points(row.swing_pp)} pp toward ${row.swing_pp > 0 ? "Republicans" : "Democrats"}`;
      html += `<div class="swing-tooltip-section"><strong>${direction}</strong><br>${current.basis === "house_district_proxy" || current.basis === "house_partial" ? "Regional trend indicator; not an exact local election result" : current.final ? "Included local source records are final" : "Reported trend — provisional"}</div>`;
      if (current.updated_at) html += `<br>Recorded ${escape(current.updated_at)}`;
    } else html += `<div class="swing-tooltip-section">${escape(row?.reason || "No comparable data")}</div>`;
    return html;
  }
  function updateKey() {
    if (!state) return;
    const data = state.data;
    key.hidden = false;
    key.innerHTML = `<strong>Swing Map Key</strong><div class="swing-key-scale">${[-10,-5,-1,0,1,5,10].map(value => `<span><i style="background:${fill({swing_pp:value})}"></i>${value===0?"0":`${value<0?"D":"R"} ${Math.abs(value)}${Math.abs(value)===10?"+":""}`}</span>`).join("")}</div><div>Change in two-party margin · percentage points</div><div>↙ Democratic shift &nbsp; ↗ Republican shift</div><div class="swing-key-note">Available 2026 partisan contests vs. 2024 President. House district indicators fill local gaps and are marked on hover.</div><div class="swing-key-note">${data ? `${data.comparable_count} of ${data.unit_count} ${escape(data.unit_label.toLowerCase())} trends mapped${data.house_indicator_count?`; ${data.house_indicator_count} House-based indicators`:""}. Gray: missing data.` : "Loading the 2026 general trend."}${view === "TREE" ? " Tiles sized by recorded 2024 two-party votes; units without a baseline are omitted." : ""}</div>`;
  }
  function render() {
    if (!active || !state || mode !== "state" || currentNationalOfficeType !== "SWING_MAP") return;
    const {width, height} = dims();
    if (width < 80 || height < 160) return;
    svg.attr("width", width).attr("height", height).attr("viewBox", `0 0 ${width} ${height}`);
    const records = new Map((state.data?.units || []).map(row => [row.id,row]));
    const features = state.geo.features || [];
    const pad = 22, top = 78, bottom = Math.max(top+30, height-140);
    let nodes;
    if (view === "TREE") {
      const children = features.map(feature => ({feature, row:records.get(feature.id)})).filter(item => item.row?.baseline?.total > 0);
      const root = d3.hierarchy({children}).sum(item => item.row?.baseline?.total || 0).sort((a,b) => b.value-a.value || d3.ascending(a.data.feature?.id,b.data.feature?.id));
      d3.treemap().size([Math.max(1,width-2*pad),Math.max(1,bottom-top)]).paddingInner(2)(root);
      nodes = root.leaves().filter(node => node.data.feature).map(node => ({...node.data,x:node.x0+pad,y:node.y0+top,w:node.x1-node.x0,h:node.y1-node.y0}));
    } else {
      const projection = fitStateProjection(state.geo, [[pad,top],[width-pad,bottom]]);
      const path = d3.geoPath(projection);
      nodes = features.map(feature => {
        const bounds=path.bounds(feature), point=projection(feature.properties.label_point) || path.centroid(feature);
        return {feature,row:records.get(feature.id),path:path(feature),cx:point[0],cy:point[1],w:bounds[1][0]-bounds[0][0],h:bounds[1][1]-bounds[0][1]};
      });
    }
    layer.style("display", null);
    const groups = layer.selectAll("g.swing-unit").data(nodes, node => node.feature.id).join("g").attr("class","swing-unit");
    groups.each(function (node) {
      const group=d3.select(this), isTree=view === "TREE";
      if (this.dataset.view !== view) { group.selectAll("*").remove(); this.dataset.view=view; }
      const id="swing-clip-"+node.feature.id.replace(/[^a-zA-Z0-9_-]/g,"_");
      const clip=group.selectAll("clipPath").data([node]).join("clipPath").attr("id",id);
      const tag=isTree?"rect":"path";
      const shape=group.selectAll(".swing-shape").data([node]).join(tag).attr("class","swing-shape");
      const clipping=clip.selectAll(tag).data([node]).join(tag);
      if (isTree) {
        for (const selection of [shape,clipping]) selection.attr("x",node.x).attr("y",node.y).attr("width",node.w).attr("height",node.h);
      } else for (const selection of [shape,clipping]) selection.attr("d",node.path);
      shape.attr("fill",fill(node.row)).attr("stroke","#aeb5c0").attr("stroke-width",.55).attr("vector-effect","non-scaling-stroke")
        .attr("data-swing-info",JSON.stringify(node.row || {name:node.feature.properties.name}));
      const delta=node.row?.swing_pp;
      const cx=isTree?node.x+node.w/2:node.cx, cy=isTree?node.y+node.h/2:node.cy;
      const length=Math.max(3,Math.min(28,Math.min(node.w,node.h)*.65,5+Math.abs(delta || 0)*1.5));
      group.selectAll("path.swing-arrow").data(delta != null && Math.abs(delta)>1e-6?[node]:[]).join("path")
        .attr("class","swing-arrow").attr("d",`M${-length/2},0H${length/2}M${length/2-3},-3L${length/2},0L${length/2-3},3`)
        .attr("transform",`translate(${cx},${cy}) rotate(${delta>0?-45:135})`).attr("stroke",delta>0?PARTY_COLORS.REP:PARTY_COLORS.DEM)
        .attr("stroke-width",1.6).attr("fill","none").attr("stroke-linecap","round").attr("pointer-events","none");
      // Clip the complete arrow in state coordinates, not its rotated local frame.
      group.attr("clip-path",`url(#${id})`);
      const label=isTree && node.w>65 && node.h>30 && node.feature.properties.name.length*5.2<node.w-6?node.feature.properties.name:"";
      group.selectAll("text.swing-label").data(label?[node]:[]).join("text").attr("class","swing-label").attr("x",node.x+node.w/2).attr("y",node.y+12).attr("text-anchor","middle").attr("pointer-events","none").text(label);
    });
    updateKey();
  }
  function recordPath(push=false) {
    if (!state) return;
    const query=new URLSearchParams({office:"SWING_MAP",year:"2026"});
    if (view === "TREE") query.set("swingView","TREE");
    const path=`/state/${state.fips}?${query}`;
    if (location.pathname+location.search !== path) {
      if (push && location.pathname !== `/state/${state.fips}`) history.pushState({},"",path);
      else history.replaceState(history.state,"",path);
    }
    if (window.broadcastRemoteSyncPath) window.broadcastRemoteSyncPath();
  }
  async function refresh(initial=false) {
    if (!active || !state || refreshing) return;
    const current=state, token=generation;
    refreshing=true; controller=new AbortController();
    const request=controller;
    let timedOut=false;
    const timeout=setTimeout(()=>{timedOut=true;request.abort();},20000);
    try {
      const data=await json(`/api/swing/${current.fips}/trend`,request.signal);
      if (!active || generation !== token || state !== current) return;
      const changed=data.version !== current.data?.version;
      current.data=data;
      status.textContent=`2024 President → ${data.comparison_label} · ${data.comparable_count}/${data.unit_count} mapped${data.house_indicator_count?` · ${data.house_indicator_count} House indicators`:""}`;
      if (changed || initial) render();
    } catch (error) {
      if (active && generation === token && (timedOut || error.name !== "AbortError")) status.textContent=current.data?"Could not refresh; showing the last reported comparison.":timedOut?"The trend is taking longer to load. Retrying shortly…":error.message;
    } finally { clearTimeout(timeout); if (generation === token) refreshing=false; }
  }
  async function enter(fips,name,{push=true,params=null}={}) {
    leave();
    active=true; ++generation;
    const token=generation;
    resetZoom(); resetCountySelectMode(fips); hideCountryResultsPanel(); hideBanner();
    mode="state"; showingWorld=false; currentStateFips=fips; selectedRaceId=null; currentOfficeType="SWING_MAP"; currentNationalOfficeType="SWING_MAP";
    state={fips,name,geo:{type:"FeatureCollection",features:[]},data:null};
    appLayout.classList.add("state-mode","swing-map-mode");
    appLayout.classList.remove("margin-map-mode","voter-registration-mode","early-vote-mode","demographic-map-mode");
    nationalLayer.style("display","none"); countyLayer.style("display","none"); citiesLayer.style("display","none");
    populationTileLayer.style("display","none"); populationGroupLayer.style("display","none");
    worldLayer.style("display","none"); worldLakesLayer.style("display","none"); worldBordersLayer.style("display","none");
    setTopbarState(fips,`${name} — Swing Maps (2024 → 2026)`); setBackButtonLabel("US Map"); updateBackToWorldBtnVisibility();
    if (topbarKeyRaceBadge) topbarKeyRaceBadge.style.display="none";
    if (topbarDistrictPvi) topbarDistrictPvi.style.display="none";
    document.title=`${name} — Swing Maps`;
    if (nationalOfficeToggleEl) nationalOfficeToggleEl.classList.remove("hidden");
    if (zoomControlEl) zoomControlEl.classList.remove("hidden");
    panel.hidden=false; status.textContent="Loading the 2024 → 2026 general trend…";
    const query=params || new URLSearchParams(location.search);
    view=query.get("swingView")==="TREE"?"TREE":"GEOGRAPHIC";
    document.querySelectorAll("[data-swing-view]").forEach(button=>button.classList.toggle("active",button.dataset.swingView===view));
    try {
      const geo=await prefetch(fips);
      if (!active || generation !== token) return;
      state.geo=geo;
      recordPath(push); render();
      await refresh(true);
      if (active && generation === token) timer=setInterval(()=>{if(!document.hidden)refresh();},30000);
    } catch (error) { if (active && generation === token) status.textContent=error.message; }
  }
  function leave() {
    ++generation; clearInterval(timer); timer=null; controller?.abort(); controller=null; refreshing=false;
    active=false; state=null; layer.interrupt().style("display","none"); layer.selectAll("*").remove();
    appLayout.classList.remove("swing-map-mode"); panel.hidden=true; key.hidden=true; tooltip.style.display="none";
  }
  function leaveForOfficeSwitch() {
    if (!active) return;
    leave(); resetZoom(); mode="national"; currentStateFips=null; selectedRaceId=null;
    appLayout.classList.remove("state-mode"); setTopbarState(null,"");
  }
  function setView(value) {
    if (!["GEOGRAPHIC","TREE"].includes(value) || !active) return false;
    view=value; resetZoom();
    document.querySelectorAll("[data-swing-view]").forEach(button=>button.classList.toggle("active",button.dataset.swingView===view));
    recordPath(); render(); return true;
  }
  function handleHistory() {
    const params=new URLSearchParams(location.search);
    if (params.get("office") !== "SWING_MAP") {
      const wasSwing=active || currentNationalOfficeType === "SWING_MAP";
      if (active) leaveForOfficeSwitch();
      if (wasSwing) {
        currentNationalOfficeType=params.get("office") || "SENATE";
        if (location.pathname === "/" && !params.has("state") && !params.has("country")) {
          if (!params.has("office")) backToWorldMap();
          else fetchNationalGeojson(currentNationalOfficeType).then(()=>renderNational());
          return true;
        }
      }
      return false;
    }
    leaveForOfficeSwitch();
    currentNationalOfficeType="SWING_MAP"; setUsElectionYear(2026);
    mode="national"; enterUnitedStatesFromWorld();
    const fips=/^\/state\/(\d{2})$/.exec(location.pathname)?.[1] || new URLSearchParams(location.search).get("state");
    if (fips) fetchNationalGeojson("SWING_MAP").then(()=>{
      if (new URLSearchParams(location.search).get("office") !== "SWING_MAP") return;
      const feature=nationalGeojson.features.find(f=>f.properties.fips===fips);
      if (feature) enter(fips,feature.properties.name,{push:false});
    });
    return true;
  }
  async function runAction(action, local) {
    try {
      if (window.forwardMetternichAction && await window.forwardMetternichAction(action)) return;
      local();
    } catch (error) {
      const message=document.getElementById("swing-status");
      if (message) message.textContent=error.message;
    }
  }
  // Delegated handlers also work on the passive SVG/controls mirrored to a
  // broadcast display. Navigation is sent to its existing controller.
  document.addEventListener("click", event=>{
    const button=event.target.closest("[data-swing-view],#swing-back");
    if (!button) return;
    if (button.id === "swing-back") runAction({kind:"navigate",path:"/?office=SWING_MAP&year=2026"},()=>zoomOutToNational());
    else runAction({kind:"control",control:"map_type",value:button.dataset.swingView},()=>setView(button.dataset.swingView));
  });
  document.addEventListener("pointermove", event=>{
    const shape=event.target.closest(".swing-shape");
    if (!shape) return;
    try {
      // Parse data, then escape each textual value. Never render received HTML.
      const row=JSON.parse(shape.getAttribute("data-swing-info"));
      tooltip.innerHTML=tooltipHtml(row); tooltip.style.display="block";
      tooltip.style.left=`${event.pageX+12}px`; tooltip.style.top=`${event.pageY+12}px`;
    } catch (_) { tooltip.style.display="none"; }
  });
  document.addEventListener("pointerout",event=>{
    if (event.target.closest(".swing-shape")) tooltip.style.display="none";
  });
  window.SwingMaps={enter,leave,prefetch,render,setView,leaveForOfficeSwitch,handleHistory,get active(){return active;}};
})();
function enterSwingMapView(fips,name,options) { return window.SwingMaps.enter(fips,name,options); }
