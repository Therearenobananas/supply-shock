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

  // --------------------------------------------------------------- controls

  document.getElementById("rerun").addEventListener("click", function () {
    if (!current) return;
    run(current.id, Math.floor(Math.random() * 1000000));
  });

  renderCompany();
  renderScenarios();
  run(scenarios[0].id, 7, { scroll: false });
})();
