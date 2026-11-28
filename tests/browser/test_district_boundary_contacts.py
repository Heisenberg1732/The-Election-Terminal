# ruff: noqa: F811
"""Mixed clipped geometry must never create circular county boundaries."""
from tests.browser.test_map_control_transitions import readonly_server  # noqa: F401
from tests.browser.test_metternich import browser  # noqa: F401


def test_house_drilldown_filters_border_contacts_including_cached_geometry(browser, readonly_server):
    context = browser.new_context(viewport={"width": 1440, "height": 1000})
    try:
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        intercepted = []

        def mixed_clip(route):
            response = route.fetch()
            data = response.json()
            # Emulate old cached clips even when the server cleanup is fixed.
            feature = data["features"][0]
            feature["geometry"] = {"type": "GeometryCollection", "geometries": [
                feature["geometry"], {"type": "Point", "coordinates": [-77, 35]},
                {"type": "LineString", "coordinates": [[-77, 35], [-77.01, 35]]},
            ]}
            intercepted.append(True)
            route.fulfill(response=response, json=data)

        page.route("**/district/3703/counties.geojson*", mixed_clip)
        page.goto(readonly_server + "/?office=HOUSE", wait_until="domcontentloaded")
        page.wait_for_function('nationalLayer.selectAll("path.state-path").size()>40')
        page.evaluate("enterHouseView('37', 'North Carolina', '3703')")
        page.wait_for_function('houseView==="district-counties" && countyLayer.selectAll("path.county-path").size()>5')
        assert intercepted
        report = page.evaluate('''() => {
          const areasOnly=g=>g.type==='Polygon' || g.type==='MultiPolygon'
            || (g.type==='GeometryCollection' && g.geometries.every(areasOnly));
          const features=countyLayer.selectAll('path.county-path').data();
          const cached=Object.values(districtCountiesCache).find(g=>g.features?.length);
          const containsPoint=g=>g.type==='Point' || (g.geometries || []).some(containsPoint);
          return {areasOnly:features.every(f=>areasOnly(f.geometry)),
            named:features.every(f=>f.properties.fips && f.properties.name),
            sourceStillMixed:cached.features.some(f=>containsPoint(f.geometry)),
            pureContact:districtAreaGeometry({type:'Point',coordinates:[-77,35]})};
        }''')
        assert report == {"areasOnly": True, "named": True, "sourceStillMixed": True, "pureContact": None}
        page.wait_for_function('!document.querySelector(".map-view-ghost,.map-navigation-mask")')
        page.evaluate('''() => {
          const county=countyLayer.selectAll('path.county-path').filter(d=>d.properties.name==='Craven').node();
          const bounds=county.getBoundingClientRect();
          county.dispatchEvent(new MouseEvent('mousemove',{bubbles:true,
            clientX:bounds.left+bounds.width/2,clientY:bounds.top+bounds.height/2}));
        }''')
        tooltip = page.locator('body > .map-tooltip:not(#remote-hover-tooltip)').first
        tooltip.wait_for(state="visible")
        assert "Craven" in tooltip.inner_text()
        assert not errors
    finally:
        context.close()
