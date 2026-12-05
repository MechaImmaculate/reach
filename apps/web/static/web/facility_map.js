/* Facility map. Reads JSON embedded by Django, builds markers with textContent only (no innerHTML).
   The list under the map holds the same information: the map is a convenience, never the only way in. */
(function () {
  var el = document.getElementById("facility-data");
  if (!el || !window.L) { return; }
  var rows = JSON.parse(el.textContent);
  var map = L.map("map", { scrollWheelZoom: false });
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 18, attribution: "© OpenStreetMap contributors" }).addTo(map);
  var sel = document.getElementById("svc");
  var items = Array.prototype.slice.call(document.querySelectorAll("[data-facility]"));
  var marks = [];

  function offers(r, code) {
    return r.services.some(function (s) { return s.code === code && (s.status === "available" || s.status === "limited"); });
  }
  function style(r, code) {
    if (r.origin) { return { radius: 10, color: "#8f3223", fillColor: "#b3402d", fillOpacity: 0.95, weight: 2 }; }
    if (!code) { return { radius: 7, color: "#0f3d3e", fillColor: "#1d5556", fillOpacity: 0.85, weight: 2 }; }
    return offers(r, code) ? { radius: 9, color: "#1d6b4a", fillColor: "#1d6b4a", fillOpacity: 0.9, weight: 2 }
                           : { radius: 5, color: "#8a8a8a", fillColor: "#cfcfcf", fillOpacity: 0.7, weight: 1 };
  }
  function popup(r) {
    var box = document.createElement("div");
    var h = document.createElement("strong"); h.textContent = r.name; box.appendChild(h);
    var p = document.createElement("div");
    p.textContent = r.type + (r.level ? " · level " + r.level : "") + (r.km !== null ? " · about " + r.km + " km away (straight line)" : "");
    box.appendChild(p);
    r.services.forEach(function (s) {
      var d = document.createElement("div");
      d.textContent = s.name + ": " + s.status + (s.days === null ? " (never verified)" : " (verified " + s.days + " days ago)");
      box.appendChild(d);
    });
    return box;
  }

  rows.forEach(function (r) {
    var m = L.circleMarker([r.lat, r.lng], style(r, "")).addTo(map);
    m.bindPopup(popup(r));
    marks.push([r, m]);
  });
  if (marks.length > 1) { map.fitBounds(marks.map(function (x) { return x[1].getLatLng(); }), { padding: [30, 30] }); }
  else if (marks.length === 1) { map.setView(marks[0][1].getLatLng(), 14); }
  else { map.setView([-1.286, 36.82], 11); }

  if (sel) {
    sel.addEventListener("change", function () {
      var code = sel.value;
      marks.forEach(function (x) { x[1].setStyle(style(x[0], code)); });
      items.forEach(function (li) {
        var has = !code || li.getAttribute("data-services").split(" ").indexOf(code) !== -1 || li.getAttribute("data-origin") === "1";
        li.hidden = !has;
      });
    });
  }
})();
