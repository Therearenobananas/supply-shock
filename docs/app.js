/* The demo page: pick a shock, run the year 400 times, read the report. */
(function () {
  "use strict";

  const TRIALS = 400;
  const data = window.SUPPLY_SHOCK_DATA;
  const engine = window.SupplyShock;
  const company = data.company;
  const scenarios = data.scenarios;

  const money = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
  const number = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });

  function fmtMoney(value, currency) {
    const sign = value < 0 ? "-" : "";
    return sign + "$" + money.format(Math.abs(value));
  }

  function fmtPct(value) {
    return (value * 100).toFixed(1) + "%";
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function supplierOf(product) {
    return company.suppliers[product.supplier];
  }

  // ------------------------------------------------------------- the company

  function annualSales() {
    return company.products.reduce(function (total, product) {
      return total + product.unit_price * product.weekly_demand * 52;
    }, 0);
  }

  function renderCompany() {
    document.getElementById("company-name").textContent = company.name;
    document.getElementById("company-blurb").textContent = company.description;

    const facts = [
      ["Sales a year", "$" + money.format(annualSales())],
      ["Products", String(company.products.length)],
      ["Factories", String(Object.keys(company.suppliers).length)],
      ["Shipping lanes", String(Object.keys(company.lanes).length)],
      ["Service target", fmtPct(company.service_target)],
      ["Planning horizon", company.horizon_weeks + " weeks"],
    ];
    const list = document.getElementById("company-facts");
    facts.forEach(function (pair) {
      const box = el("div");
      box.appendChild(el("dt", null, pair[0]));
      box.appendChild(el("dd", null, pair[1]));
      list.appendChild(box);
    });

    const body = document.querySelector("#product-table tbody");
    company.products.forEach(function (product) {
      const supplier = supplierOf(product);
      const cost = product.unit_cost === undefined || product.unit_cost === null
        ? supplier.unit_cost
        : product.unit_cost;
      const row = el("tr");
      row.appendChild(el("td", null, product.name));
      row.appendChild(el("td", null, supplier.country));
      const units = el("td", "num", number.format(product.weekly_demand));
      row.appendChild(units);
      row.appendChild(el("td", "num", "$" + money.format(product.unit_price - cost)));
      body.appendChild(row);
    });
  }

  // ----------------------------------------------------------- the scenarios

  function scenarioTag(scenario) {
    const names = scenario.shocks.map(function (shock) {
      return {
        tariff: "tariff",
        port_closure: "port closure",
        supplier_failure: "supplier failure",
        route_cut: "route cut",
        freight_spike: "freight spike",
        demand_surge: "demand surge",
      }[shock.kind] || shock.kind;
    });
    return names.join(" + ");
  }

  function renderScenarios() {
    const holder = document.getElementById("scenarios");
    scenarios.forEach(function (scenario) {
      const button = el("button", "scenario");
      button.type = "button";
      button.setAttribute("role", "listitem");
      button.setAttribute("aria-pressed", "false");
      button.dataset.scenario = scenario.id;
      button.appendChild(el("span", "tag", scenarioTag(scenario)));
      button.appendChild(el("h3", null, scenario.name));
      button.appendChild(el("p", null, shortDescription(scenario)));
      button.addEventListener("click", function () {
        run(scenario.id);
      });
      holder.appendChild(button);
    });
  }

  function shortDescription(scenario) {
    const text = scenario.description || "";
    const cut = text.indexOf(". ");
    return cut > 0 ? text.slice(0, cut + 1) : text;
  }

  // --------------------------------------------------------------- the run

  let current = null;
  let running = false;

  function run(scenarioId, seed, options) {
    if (running) return;
    const scenario = scenarios.find(function (item) { return item.id === scenarioId; });
    if (!scenario) return;
    running = true;
    current = { id: scenarioId, seed: seed === undefined ? 7 : seed };

    document.querySelectorAll(".scenario").forEach(function (button) {
      button.setAttribute("aria-pressed", button.dataset.scenario === scenarioId ? "true" : "false");
    });

    const results = document.getElementById("results");
    results.hidden = false;
    document.getElementById("result-title").textContent = scenario.name;
    document.getElementById("result-lede").textContent = scenario.description;
    document.getElementById("stats").innerHTML = "";
    document.getElementById("products").innerHTML = "";
    document.getElementById("responses").innerHTML = "";
    document.getElementById("plan").innerHTML = "";
    document.getElementById("exposure").innerHTML = "";
    document.getElementById("stats").appendChild(el("p", "loading", "Simulating " + TRIALS + " years..."));

    if (!options || options.scroll !== false) {
      results.scrollIntoView({ behavior: "smooth", block: "start" });
    }

    window.setTimeout(function () {
      const analysis = engine.evaluate(company, scenario, { trials: TRIALS, seed: current.seed });
      renderAnalysis(analysis, scenario);
      running = false;
    }, 40);
  }

  // ------------------------------------------------------------- the report

  function renderAnalysis(analysis, scenario) {
    const shocked = analysis.shocked;
    const calm = analysis.calm;
    const stats = document.getElementById("stats");
    stats.innerHTML = "";

    const marginPerUnit = averageMargin();
    const stat = function (label, value, note, tone) {
      const box = el("div", "stat" + (tone ? " " + tone : ""));
      box.appendChild(el("div", "label", label));
      box.appendChild(el("div", "value", value));
      if (note) box.appendChild(el("div", "note", note));
      return box;
    };

    stats.appendChild(stat(
      "Extra cost a year",
      fmtMoney(analysis.costDelta),
      "against a normal year at " + fmtMoney(calm.meanCost),
      "bad"
    ));
    stats.appendChild(stat(
      "Service level",
      fmtPct(shocked.meanFill),
      "was " + fmtPct(calm.meanFill) + ", target " + fmtPct(company.service_target),
      shocked.meanFill < company.service_target ? "bad" : "good"
    ));
    stats.appendChild(stat(
      "Bad year in ten",
      fmtMoney(analysis.worstCost),
      "extra cost when it goes wrong"
    ));
    stats.appendChild(stat(
      "Sales you cannot fill",
      number.format(Math.round(shocked.meanLost)) + " units",
      "about " + fmtMoney(shocked.meanLost * marginPerUnit) + " of margin"
    ));

    renderExposure(analysis);
    renderMap(analysis, scenario);
    renderProducts(analysis);
    renderResponses(analysis);
    renderPlan(analysis);

    document.getElementById("fineprint").textContent =
      TRIALS + " simulated years, run " + new Date().toLocaleDateString() +
      ". Each run redraws demand and the severity of the shock, so the numbers move a little between runs. " +
      "Costs cover purchase, freight, holding, the cash tied up in stock and the margin lost on unfilled sales.";
  }

  function averageMargin() {
    const margins = company.products.map(function (product) {
      const supplier = supplierOf(product);
      const cost = product.unit_cost === undefined || product.unit_cost === null
        ? supplier.unit_cost
        : product.unit_cost;
      return Math.max(0, product.unit_price - cost);
    });
    return margins.reduce(function (a, b) { return a + b; }, 0) / margins.length;
  }

  function renderExposure(analysis) {
    const holder = document.getElementById("exposure");
    const hit = analysis.exposure.filter(function (entry) { return entry.exposed; });
    if (!hit.length) {
      holder.appendChild(el("p", null, "Nothing you buy runs through what this shock hits. The damage is indirect."));
      return;
    }
    const sentence = el("p");
    sentence.innerHTML = "<strong>" + hit.length + " of " + analysis.exposure.length +
      " product lines</strong> depend on something this shock hits: " +
      hit.map(function (entry) { return entry.productName; }).join(", ") + ".";
    holder.appendChild(sentence);
  }

  function renderProducts(analysis) {
    const holder = document.getElementById("products");
    company.products.forEach(function (product) {
      const row = analysis.shocked.products[product.id];
      const before = analysis.calm.products[product.id];
      if (!row) return;
      const wrap = el("div", "product-row");
      const top = el("div", "top");
      top.appendChild(el("span", null, product.name));
      top.appendChild(el("span", "fill", fmtPct(row.fillRate)));
      wrap.appendChild(top);
      const bar = el("div", "bar" + (row.fillRate < company.service_target ? " low" : ""));
      const inner = el("span");
      inner.style.width = Math.max(2, Math.min(100, row.fillRate * 100)) + "%";
      bar.appendChild(inner);
      wrap.appendChild(bar);
      wrap.appendChild(el(
        "div",
        "sub",
        number.format(Math.round(row.lostUnits)) + " units short (was " +
        number.format(Math.round(before.lostUnits)) + ") · landed cost " +
        fmtMoney(row.landedCost)
      ));
      holder.appendChild(wrap);
    });
  }

  function renderResponses(analysis) {
    const holder = document.getElementById("responses");
    if (!analysis.responses.length) {
      holder.appendChild(el("p", "hint", "No responses were configured for this scenario."));
      return;
    }
    analysis.responses.forEach(function (result, index) {
      const response = result.response;
      const box = el("div", "response" + (index === 0 && result.netBenefit > 0 ? " best" : ""));
      const row = el("div", "row");
      row.appendChild(el("span", "rname", response.name));
      const benefit = el(
        "span",
        "benefit" + (result.netBenefit < 0 ? " neg" : ""),
        (result.netBenefit >= 0 ? "+" : "-") + fmtMoney(Math.abs(result.netBenefit))
      );
      row.appendChild(benefit);
      box.appendChild(row);
      const meta = [];
      meta.push(response.setup_cost ? fmtMoney(response.setup_cost) + " to set up" : "no setup cost");
      meta.push("service " + fmtPct(result.outcome.meanFill));
      if (result.fillDelta > 0.0005) meta.push("+" + (result.fillDelta * 100).toFixed(1) + " pts");
      box.appendChild(el("div", "meta", meta.join(" · ")));
      holder.appendChild(box);
    });
  }

  function renderPlan(analysis) {
    const holder = document.getElementById("plan");
    holder.innerHTML = "";
    if (analysis.portfolio) {
      holder.appendChild(el("h4", null, "Recommended plan"));
      const names = analysis.portfolio.chosen.map(function (response) { return response.name; });
      holder.appendChild(el("p", null, "Do these together: " + names.join("; ") + "."));
      const line = el(
        "p",
        "meta",
        "+" + fmtMoney(analysis.portfolio.netBenefit) + " a year against doing nothing, service at " +
        fmtPct(analysis.portfolio.outcome.meanFill) + "."
      );
      holder.appendChild(line);
      return;
    }
    if (!analysis.responses.length) return;
    const best = analysis.responses[0];
    holder.appendChild(el("h4", null, "The honest answer"));
    holder.appendChild(el(
      "p",
      null,
      "None of these options pays for itself under this shock. The cheapest is " +
      best.response.name + ", at " + fmtMoney(-best.netBenefit) + " a year of extra cost."
    ));
  }


  // ------------------------------------------------------------- route map
  //
  // Risk per lane comes straight out of the run: the share of the volume a
  // shock touches that sails on this lane, times the run's cost. No lane is
  // coloured by hand.

  const LANE_WAYPOINTS = {
    "ningbo-la": [[29.87, 121.55], [27.0, 125.0], [30.0, 140.0], [36.0, 170.0], [38.0, -165.0], [33.74, -118.27]],
    "yantian-la": [[22.56, 114.24], [20.5, 121.5], [28.0, 140.0], [35.0, 170.0], [36.0, -160.0], [33.74, -118.27]],
    "haiphong-la": [[20.84, 106.69], [17.0, 112.0], [20.5, 121.5], [30.0, 145.0], [36.0, 175.0], [35.0, -155.0], [33.74, -118.27]],
    "nhava-la": [[18.95, 72.95], [8.0, 77.0], [5.5, 95.0], [10.0, 115.0], [22.0, 130.0], [33.0, 165.0], [36.0, -170.0], [33.74, -118.27]],
    "ningbo-vancouver": [[29.87, 121.55], [30.0, 140.0], [40.0, 175.0], [47.0, -140.0], [49.28, -123.12]],
    "yantian-houston": [[22.56, 114.24], [10.0, 110.0], [2.0, 103.0], [-6.0, 96.0], [-30.0, 60.0], [-34.5, 20.0], [-20.0, -25.0], [10.0, -60.0], [22.0, -85.0], [29.76, -95.37]],
    "haiphong-vancouver": [[20.84, 106.69], [20.5, 121.5], [36.0, 175.0], [46.0, -140.0], [49.28, -123.12]],
    "nhava-vancouver": [[18.95, 72.95], [5.5, 95.0], [15.0, 120.0], [30.0, 155.0], [40.0, -170.0], [49.28, -123.12]],
    "lisbon-la": [[38.71, -9.14], [34.0, -25.0], [20.0, -45.0], [9.0, -79.6], [15.0, -100.0], [25.0, -114.0], [33.74, -118.27]],
    "guadalajara-la": [[20.67, -103.35], [25.0, -106.0], [29.0, -111.0], [33.74, -118.27]]
  };

  const PORT_NAMES = {
    "ningbo-la": ["Ningbo", "Los Angeles"], "yantian-la": ["Yantian", "Los Angeles"],
    "haiphong-la": ["Hai Phong", "Los Angeles"], "nhava-la": ["Nhava Sheva", "Los Angeles"],
    "ningbo-vancouver": ["Ningbo", "Vancouver"], "yantian-houston": ["Yantian", "Houston"],
    "haiphong-vancouver": ["Hai Phong", "Vancouver"], "nhava-vancouver": ["Nhava Sheva", "Vancouver"],
    "lisbon-la": ["Lisbon", "Los Angeles"], "guadalajara-la": ["Guadalajara", "Los Angeles"]
  };

  const BAND_ORDER = [["High", "High risk"], ["Elevated", "Elevated"], ["Moderate", "Moderate"],
                      ["Low", "Low"], ["Idle", "Not exposed"], ["Fallback", "Fallback, no volume"]];

  let routeMap = null;
  let lastLanes = [];

  function laneUnits(laneId, products) {
    return products.filter(function (p) { return p.lane === laneId; })
      .reduce(function (total, p) { return total + p.weekly_demand; }, 0);
  }

  function buildLanes(analysis, scenario) {
    const exposed = {};
    (analysis ? analysis.exposure : []).forEach(function (entry) { if (entry.exposed) exposed[entry.productId] = entry; });
    const affectedUnits = company.products.reduce(function (total, p) {
      return total + (exposed[p.id] ? p.weekly_demand : 0);
    }, 0);
    const totalCost = analysis ? Math.max(0, analysis.costDelta) : 0;

    return Object.keys(company.lanes).map(function (laneId) {
      const lane = company.lanes[laneId];
      const products = company.products.filter(function (p) { return p.lane === laneId; });
      const units = laneUnits(laneId, products);
      const affected = products.filter(function (p) { return exposed[p.id]; });
      const affectedOnLane = affected.reduce(function (t, p) { return t + p.weekly_demand; }, 0);
      const share = affectedUnits > 0 ? affectedOnLane / affectedUnits : 0;
      const dollars = totalCost * share;

      let band = "Idle";
      if (units <= 0) band = "Fallback";
      else if (!analysis || affectedUnits === 0 || affectedOnLane === 0) band = "Idle";
      else if (share >= 0.5) band = "High";
      else if (share >= 0.25) band = "Elevated";
      else if (share >= 0.1) band = "Moderate";
      else band = "Low";

      const reasons = affected.length
        ? Array.from(new Set([].concat.apply([], affected.map(function (p) { return exposed[p.id].reasons; }))))
        : [];
      const driver = affected.length
        ? reasons.join(", ") + " hits " + affected.length + (affected.length === 1 ? " product" : " products") +
          " on this lane: " + Math.round(share * 100) + "% of the volume the shock touches, about " +
          fmtMoney(dollars, company.currency) + " of the year's added cost."
        : (units > 0 ? "Nothing on this lane is hit by this shock." : "No volume booked on this lane today. It is kept as a fallback.");

      const best = analysis && analysis.responses && analysis.responses[0];
      const fix = best && affected.length
        ? "Best fix in the model: " + best.response.name + " (about " + fmtMoney(Math.max(0, best.netBenefit), company.currency) + " a year better than doing nothing)."
        : "";

      const names = PORT_NAMES[laneId] || ["Origin", "Destination"];
      const waypoints = LANE_WAYPOINTS[laneId] || [];
      const last = waypoints[waypoints.length - 1] || [0, 0];

      return {
        id: laneId,
        name: lane.name,
        band: band,
        units: units,
        share: share,
        dollars: dollars,
        waypoints: waypoints,
        status: units <= 0 ? "fallback" : "active",
        ports: [
          { name: names[0], lat: waypoints[0][0], lng: waypoints[0][1], hub: false },
          { name: names[1], lat: last[0], lng: last[1], hub: true }
        ],
        popup: '<div class="pop-band" style="color:' + SSMap.colors[band] + '">' + band + " risk</div>" +
               '<div class="pop-title">' + lane.name + "</div>" +
               '<p class="pop-note">' + driver + "</p>" +
               (fix ? '<p class="pop-fix">' + fix + "</p>" : "")
      };
    });
  }

  function laneLegend(lanes) {
    const holder = document.getElementById("riskmap-legend");
    holder.innerHTML = "";
    const counts = {};
    lanes.forEach(function (lane) { counts[lane.band] = (counts[lane.band] || 0) + 1; });
    BAND_ORDER.forEach(function (pair) {
      if (!counts[pair[0]]) return;
      const span = el("span");
      const swatch = el("i");
      swatch.style.background = SSMap.colors[pair[0]];
      span.appendChild(swatch);
      span.appendChild(document.createTextNode(pair[1] + " (" + counts[pair[0]] + ")"));
      holder.appendChild(span);
    });
  }

  function laneList(lanes) {
    const holder = document.getElementById("lane-list");
    holder.innerHTML = "";
    lanes.slice().sort(function (a, b) { return b.dollars - a.dollars || b.units - a.units; })
      .forEach(function (lane) {
        const item = el("li", "lane-item");
        item.tabIndex = 0;
        const dot = el("span", "lane-dot");
        dot.style.background = SSMap.colors[lane.band];
        const body = el("div");
        body.appendChild(el("div", "lane-name", lane.name));
        body.appendChild(el("div", "lane-meta",
          lane.band === "Fallback" ? "Fallback route"
            : lane.band === "Idle" ? "Not exposed"
            : lane.band + " · " + fmtMoney(lane.dollars, company.currency)));
        item.appendChild(dot);
        item.appendChild(body);
        const focus = function () { if (routeMap) routeMap.focus(lane.id); };
        item.addEventListener("click", focus);
        item.addEventListener("keydown", function (event) { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); focus(); } });
        holder.appendChild(item);
      });
  }

  function renderMap(analysis, scenario) {
    if (!window.SSMap) return;
    if (!routeMap) {
      routeMap = SSMap.create(document.getElementById("riskmap"), { theme: "dark" });
    }
    const lanes = buildLanes(analysis, scenario);
    lastLanes = lanes;
    routeMap.draw(lanes);
    laneLegend(lanes);
    laneList(lanes);
    threatRows();
    if (threatData && !threatsApplied) { routeMap.setThreats(threatData.threats || []); threatsApplied = true; }
    const lede = document.getElementById("riskmap-lede");
    if (analysis && scenario) {
      lede.textContent = "Under " + scenario.name.toLowerCase() + ", " + lanes.filter(function (l) { return l.band === "High" || l.band === "Elevated"; }).length +
        " of your lanes carry most of the damage. Tap a lane for what drives it and what the model says to do about it.";
    }
  }


  // ---------------------------------------------------------- live threats
  //
  // Read from threats.json, which the refresh job rewrites from GDACS and
  // NASA FIRMS. Every record carries its source, its date and a link, so a
  // marker on this map can always be checked against the original report.

  let threatData = null;
  let threatsApplied = false;

  function threatRows() {
    const holder = document.getElementById("lane-list");
    const rows = holder.querySelectorAll(".lane-item.threat");
    for (let i = 0; i < rows.length; i++) rows[i].remove();
    if (!threatData || !threatData.threats) return;
    const list = threatData.threats.slice(0, 6);
    list.reverse().forEach(function (threat) {
      const item = el("li", "lane-item threat");
      item.tabIndex = 0;
      const dot = el("span", "lane-dot");
      dot.style.background = (SSMap.threatCategories && SSMap.threatCategories[threat.category]) || SSMap.threatColors[threat.level] || "#8a8172";
      const body = el("div");
      body.appendChild(el("div", "lane-name", threat.title));
      body.appendChild(el("div", "lane-meta",
        (threat.category ? threat.category + " · " : "") + threat.level + " · " + threat.source + " · " + threat.date));
      item.appendChild(dot);
      item.appendChild(body);
      const open = function () {
        if (!routeMap) return;
        routeMap.map.setView([threat.lat, threat.lon < -30 ? threat.lon + 360 : threat.lon], 4);
      };
      item.addEventListener("click", open);
      item.addEventListener("keydown", function (event) { if (event.key === "Enter") open(); });
      holder.insertBefore(item, holder.firstChild);
    });
  }

  function renderThreats() {
    if (!threatData) return;
    const when = document.getElementById("live-when");
    const count = document.getElementById("live-count");
    const threats = threatData.threats || [];
    const worst = threats.reduce(function (acc, t) {
      const order = { High: 4, Elevated: 3, Moderate: 2, Low: 1 };
      return (order[t.level] || 0) > (order[acc] || 0) ? t.level : acc;
    }, "none");
    const standing = threats.filter(function (t) { return t.standing; }).length;
    const liveCount = threats.length - standing;
    const stamp = new Date(threatData.fetched_at);
    when.textContent = stamp.toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
    if (!threats.length) {
      count.innerHTML = "<strong>Nothing within range of your lanes.</strong> Checked GDACS disaster alerts, NASA fire detections and news reporting on political and economic threats; the nearest event is outside the radius that matters.";
    } else {
      count.innerHTML = "<strong>" + liveCount + (liveCount === 1 ? " live event" : " live events") +
        "</strong> within range of your lanes. Highest: <strong>" + worst + "</strong>. " +
        "Modelled exposure for the run above is a separate number - the model says what a shock would cost, " +
        "these are what is actually happening near the route this week." +
        (threatData.by_category ? " By category: " + threatData.by_category.environmental + " environmental, " +
          threatData.by_category.political + " political, " + threatData.by_category.economic + " economic." : "") +
        (standing ? " A further " + standing + " standing conditions are dashed: they hold between news cycles and are left out of those counts." : "");
    }
    const legend = document.getElementById("live-legend");
    if (legend) {
      const cats = threatData.by_category || {};
      legend.innerHTML = ["environmental", "political", "economic"].map(function (cat) {
        const colour = (SSMap.threatCategories && SSMap.threatCategories[cat]) || "#8a8172";
        return '<span class="legend-item"><span class="legend-dot" style="background:' + colour + '"></span>' +
          cat + (cats[cat] !== undefined ? " " + cats[cat] : "") + "</span>";
      }).join("");
    }
    if (routeMap) { routeMap.setThreats(threats); threatsApplied = true; }
    threatRows();
  }

  function loadThreats() {
    if (!window.fetch) return;
    fetch("threats.json", { cache: "no-store" })
      .then(function (response) { return response.ok ? response.json() : null; })
      .then(function (payload) {
        if (!payload) return;
        threatData = payload;
        renderThreats();
      })
      .catch(function () {
        const count = document.getElementById("live-count");
        if (count) count.textContent = "The live threat feed could not be loaded. The lane risk below is unaffected.";
      });
  }

  // --------------------------------------------------------------- controls

  document.getElementById("rerun").addEventListener("click", function () {
    if (!current) return;
    run(current.id, Math.floor(Math.random() * 1000000));
  });

  renderCompany();
  renderScenarios();
  loadThreats();
  run(scenarios[0].id, 7, { scroll: false });
})();
