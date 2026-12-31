/*
 * supply-shock engine, browser edition.
 *
 * A line-for-line port of supply_shock/engine.py so the demo page runs the
 * same model as the command line tool: weekly inventory, capacity limited
 * ordering, open orders that ship when capacity frees up, holding, capital,
 * stockout and duty costs, and responses priced against the same simulated
 * years. Only the random number generator differs.
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    root.SupplyShock = factory();
  }
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  // ---------------------------------------------------------------- random

  function mulberry32(seed) {
    let a = seed >>> 0;
    const next = function () {
      a = (a + 0x6d2b79f5) >>> 0;
      let t = a;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
    let spare = null;
    next.gauss = function (mean, sd) {
      if (spare !== null) {
        const value = spare;
        spare = null;
        return mean + sd * value;
      }
      let u = 0;
      let v = 0;
      let s = 0;
      do {
        u = next() * 2 - 1;
        v = next() * 2 - 1;
        s = u * u + v * v;
      } while (s >= 1 || s === 0);
      const factor = Math.sqrt((-2 * Math.log(s)) / s);
      spare = v * factor;
      return mean + sd * u * factor;
    };
    next.randint = function (low, high) {
      return low + Math.floor(next() * (high - low + 1));
    };
    next.uniform = function (low, high) {
      return low + next() * (high - low);
    };
    return next;
  }

  // ----------------------------------------------------------------- model

  function unitCostFor(company, product, supplierId) {
    const supplier = company.suppliers[supplierId];
    if (product.unit_cost !== undefined && product.unit_cost !== null &&
        supplierId === product.supplier) {
      return product.unit_cost;
    }
    return supplier.unit_cost;
  }

  function suppliersIn(company, country) {
    return Object.keys(company.suppliers).filter(function (id) {
      return company.suppliers[id].country.toLowerCase() === country.toLowerCase();
    });
  }

  function resolveTargets(target, company) {
    const suppliers = [];
    const lanes = [];
    if (!target || typeof target !== "object") {
      throw new Error("shock target must name a country, a supplier or a lane");
    }
    if (target.country) {
      const found = suppliersIn(company, target.country);
      if (!found.length) {
        throw new Error("no supplier in country " + target.country);
      }
      found.forEach(function (id) { suppliers.push(id); });
      Object.keys(company.lanes).forEach(function (id) {
        const lane = company.lanes[id];
        if (lane.origin_country && lane.origin_country.toLowerCase() === target.country.toLowerCase()) {
          lanes.push(id);
        }
      });
    }
    if (target.supplier) suppliers.push(target.supplier);
    if (target.suppliers) target.suppliers.forEach(function (id) { suppliers.push(id); });
    if (target.lane) lanes.push(target.lane);
    if (target.lanes) target.lanes.forEach(function (id) { lanes.push(id); });
    return {
      suppliers: Array.from(new Set(suppliers)).sort(),
      lanes: Array.from(new Set(lanes)).sort(),
    };
  }

  // ----------------------------------------------------------------- shocks

  const DEFAULT_SEVERITY = {
    tariff: [0.15, 0.35],
    port_closure: [1.0, 1.0],
    supplier_failure: [1.0, 1.0],
    route_cut: [0.5, 0.9],
    freight_spike: [0.3, 0.8],
    demand_surge: [0.2, 0.6],
  };

  function drawShock(shock, rng) {
    const jitter = shock.jitter_weeks ? rng.randint(-shock.jitter_weeks, shock.jitter_weeks) : 0;
    const start = Math.max(0, (shock.start_week || 0) + jitter);
    let low;
    let high;
    const raw = shock.severity === undefined ? DEFAULT_SEVERITY[shock.kind] : shock.severity;
    if (Array.isArray(raw)) {
      low = raw[0];
      high = raw[1];
    } else {
      low = high = raw;
    }
    const severity = high > low ? rng.uniform(low, high) : low;
    return { shock: shock, startWeek: start, severity: severity };
  }

  function covers(instance, week) {
    if (week < instance.startWeek) return false;
    const duration = instance.shock.duration_weeks;
    if (duration === null || duration === undefined) return true;
    return week < instance.startWeek + duration;
  }

  function emptyEffects() {
    return {
      supplierCost: {},
      supplierCapacity: {},
      laneCapacity: {},
      laneDelay: {},
      freight: {},
      demandMultiplier: 1,
      active: [],
    };
  }

  function effectsForWeek(instances, week, company, cache) {
    const effects = emptyEffects();
    instances.forEach(function (instance) {
      if (!covers(instance, week)) return;
      const shock = instance.shock;
      const severity = instance.severity;
      let targets;
      const key = shock.id;
      if (cache && cache[key]) {
        targets = cache[key];
      } else {
        targets = resolveTargets(shock.target, company);
        if (cache) cache[key] = targets;
      }
      effects.active.push(shock.id);
      const bump = function (store, id, factor) {
        store[id] = (store[id] === undefined ? 1 : store[id]) * factor;
      };
      if (shock.kind === "tariff") {
        targets.suppliers.forEach(function (id) { bump(effects.supplierCost, id, 1 + severity); });
      } else if (shock.kind === "supplier_failure") {
        targets.suppliers.forEach(function (id) {
          bump(effects.supplierCapacity, id, Math.max(0, 1 - severity));
        });
      } else if (shock.kind === "port_closure" || shock.kind === "route_cut") {
        targets.lanes.forEach(function (id) {
          bump(effects.laneCapacity, id, Math.max(0, 1 - severity));
          effects.laneDelay[id] = (effects.laneDelay[id] || 0) + (shock.delay_weeks || 0);
          if (shock.kind === "route_cut") {
            bump(effects.freight, id, 1 + (shock.freight_increase || 0));
          }
        });
      } else if (shock.kind === "freight_spike") {
        targets.lanes.forEach(function (id) { bump(effects.freight, id, 1 + severity); });
      } else if (shock.kind === "demand_surge") {
        effects.demandMultiplier *= 1 + severity;
      }
    });
    return effects;
  }

  // ----------------------------------------------------------------- trials

  function drawTrial(company, shocks, rng) {
    const instances = shocks.map(function (shock) { return drawShock(shock, rng); });
    const cache = {};
    const demand = {};
    company.products.forEach(function (product) {
      const series = [];
      for (let week = 0; week < company.horizon_weeks; week += 1) {
        const seasonal = product.seasonality && product.seasonality.length
          ? product.seasonality[week % product.seasonality.length]
          : 1;
        const surge = effectsForWeek(instances, week, company, cache).demandMultiplier;
        const noise = Math.max(rng.gauss(1, product.demand_cv || 0), 0.05);
        series.push(Math.max(0, Math.round(product.weekly_demand * seasonal * surge * noise)));
      }
      demand[product.id] = series;
    });
    return { seed: Math.floor(rng() * 2147483647), demand: demand, shocks: instances };
  }

  function drawTrials(company, shocks, trials, seed) {
    const rng = mulberry32(seed >>> 0);
    const out = [];
    for (let i = 0; i < trials; i += 1) out.push(drawTrial(company, shocks, rng));
    return out;
  }

  // ----------------------------------------------------------------- engine

  function resolveSources(company, product, plan, week, coverWeeks) {
    let sources = [{ supplier: product.supplier, lane: product.lane, weight: 1, air: false }];
    plan.forEach(function (response) {
      if (response.params.product !== product.id) return;
      if (week < response.activation_week) return;
      if (response.deactivate_week !== undefined && response.deactivate_week !== null &&
          week >= response.deactivate_week) return;
      const params = response.params;
      if (response.kind === "dual_source") {
        const share = params.share;
        sources = sources.map(function (source) {
          return { supplier: source.supplier, lane: source.lane, weight: source.weight * (1 - share), air: source.air };
        });
        sources.push({ supplier: params.supplier, lane: params.lane, weight: share, air: false });
      } else if (response.kind === "reroute") {
        const share = params.share;
        const rebuilt = [];
        sources.forEach(function (source) {
          if (source.lane === params.from_lane && !source.air) {
            rebuilt.push({ supplier: source.supplier, lane: params.from_lane, weight: source.weight * (1 - share), air: false });
            rebuilt.push({ supplier: source.supplier, lane: params.to_lane, weight: source.weight * share, air: false });
          } else {
            rebuilt.push(source);
          }
        });
        sources = rebuilt;
      } else if (response.kind === "air_freight") {
        if (coverWeeks < params.trigger_cover_weeks) {
          const share = params.share;
          const rebuilt = [];
          sources.forEach(function (source) {
            if (source.air) {
              rebuilt.push(source);
              return;
            }
            rebuilt.push({ supplier: source.supplier, lane: source.lane, weight: source.weight * (1 - share), air: false });
            rebuilt.push({
              supplier: source.supplier,
              lane: source.lane,
              weight: source.weight * share,
              air: true,
              airLead: params.lead_time_weeks,
              airFreight: params.cost_multiplier,
              airCapacity: params.max_units_per_week,
            });
          });
          sources = rebuilt;
        }
      }
    });
    return sources.filter(function (source) { return source.weight > 0; });
  }

  function splitOrder(quantity, sources) {
    const total = sources.reduce(function (sum, source) { return sum + source.weight; }, 0);
    if (total <= 0) return sources.map(function () { return 0; });
    const amounts = [];
    let assigned = 0;
    sources.forEach(function (source, index) {
      let amount;
      if (index === sources.length - 1) {
        amount = Math.max(0, quantity - assigned);
      } else {
        amount = Math.round((quantity * source.weight) / total);
      }
      amounts.push(amount);
      assigned += amount;
    });
    return amounts;
  }

  function placeOne(company, product, source, amount, week, effects, rng, state, outcome, used) {
    const supplierId = source.supplier;
    const laneId = source.lane;
    const supplier = company.suppliers[supplierId];
    const lane = company.lanes[laneId];
    const supplierCapacity = Math.floor(
      supplier.weekly_capacity *
        (effects.supplierCapacity[supplierId] === undefined ? 1 : effects.supplierCapacity[supplierId])
    );
    const laneCapacity = source.air
      ? source.airCapacity
      : Math.floor(
          lane.weekly_capacity *
            (effects.laneCapacity[laneId] === undefined ? 1 : effects.laneCapacity[laneId])
        );
    const supplierLeft = supplierCapacity - (used.supplier[supplierId] || 0);
    const laneLeft = laneCapacity - (used.lane[laneId] || 0);
    let take = Math.min(amount, supplierLeft, laneLeft);
    if (take <= 0) return 0;
    const moq = supplier.min_order_qty || 1;
    if (take < moq) {
      take = Math.min(moq, supplierLeft, laneLeft);
    }
    if (take <= 0) return 0;

    const duty = effects.supplierCost[supplierId] === undefined ? 1 : effects.supplierCost[supplierId];
    const unitCost = unitCostFor(company, product, supplierId) * duty;
    let freightPerUnit;
    let transit;
    if (source.air) {
      freightPerUnit = lane.freight_per_unit * source.airFreight;
      transit = supplier.lead_time_weeks + source.airLead;
    } else {
      const rate = effects.freight[laneId] === undefined ? 1 : effects.freight[laneId];
      freightPerUnit = lane.freight_per_unit * rate;
      transit = supplier.lead_time_weeks + lane.transit_weeks + (effects.laneDelay[laneId] || 0);
      if (rng() > (supplier.on_time_rate === undefined ? 1 : supplier.on_time_rate)) transit += 1;
      if (rng() > (lane.reliability === undefined ? 1 : lane.reliability)) transit += 1;
    }
    const arrival = week + Math.max(1, Math.round(transit));
    state.pipeline.push([arrival, take]);
    outcome.purchase += take * unitCost;
    outcome.freight += take * freightPerUnit;
    outcome.unitsOrdered += take;
    if (source.air) outcome.expedited += take;
    used.supplier[supplierId] = (used.supplier[supplierId] || 0) + take;
    used.lane[laneId] = (used.lane[laneId] || 0) + take;
    return take;
  }

  function submitOrder(company, product, quantity, week, effects, rng, state, outcome, used, sources) {
    if (quantity <= 0 || !sources.length) return 0;
    const amounts = splitOrder(quantity, sources);
    let placedTotal = 0;
    sources.forEach(function (source, index) {
      const amount = amounts[index];
      if (amount <= 0) return;
      const placed = placeOne(company, product, source, amount, week, effects, rng, state, outcome, used);
      placedTotal += placed;
      if (placed < amount) state.pending.push([source, amount - placed]);
    });
    return placedTotal;
  }

  function newOutcome(id) {
    return {
      productId: id,
      demand: 0,
      sold: 0,
      lost: 0,
      revenue: 0,
      purchase: 0,
      freight: 0,
      holding: 0,
      stockout: 0,
      capital: 0,
      unitsOrdered: 0,
      expedited: 0,
      stockoutWeeks: 0,
      inventoryEnd: [],
    };
  }

  function normaliseResponse(response) {
    const params = response.params || {};
    return {
      id: response.id,
      name: response.name,
      kind: response.kind,
      params: params,
      setup_cost: response.setup_cost || 0,
      ongoing_cost_per_week: response.ongoing_cost_per_week || 0,
      activation_week: params.activation_week === undefined ? 0 : params.activation_week,
      deactivate_week: response.deactivate_week === undefined ? null : response.deactivate_week,
    };
  }

  function simulate(company, trial, plan, seed) {
    plan = (plan || []).map(normaliseResponse);
    const rng = mulberry32(((seed || 0) ^ 0x5eedbeef) >>> 0);
    const cache = {};
    const planByProduct = {};
    company.products.forEach(function (product) { planByProduct[product.id] = []; });
    plan.forEach(function (response) { planByProduct[response.params.product].push(response); });

    const outcomes = {};
    const states = {};
    company.products.forEach(function (product) {
      outcomes[product.id] = newOutcome(product.id);
      states[product.id] = {
        onHand: product.inventory.on_hand,
        reorderPoint: product.inventory.reorder_point,
        orderQuantity: product.inventory.order_quantity,
        pipeline: [],
        pending: [],
      };
    });
    let oneTimeCost = 0;
    plan.forEach(function (response) { oneTimeCost += response.setup_cost || 0; });
    let ongoingCost = 0;

    for (let week = 0; week < company.horizon_weeks; week += 1) {
      const effects = effectsForWeek(trial.shocks, week, company, cache);
      const used = { supplier: {}, lane: {} };

      company.products.forEach(function (product) {
        const state = states[product.id];
        const outcome = outcomes[product.id];
        const responses = planByProduct[product.id];
        const active = responses.filter(function (response) {
          if (week < response.activation_week) return false;
          if (response.deactivate_week !== undefined && response.deactivate_week !== null &&
              week >= response.deactivate_week) return false;
          return true;
        });
        active.forEach(function (response) {
          ongoingCost += response.ongoing_cost_per_week || 0;
        });

        if (state.pending.length) {
          const waiting = [];
          state.pending.forEach(function (entry) {
            const placed = placeOne(company, product, entry[0], entry[1], week, effects, rng, state, outcome, used);
            if (placed < entry[1]) waiting.push([entry[0], entry[1] - placed]);
          });
          state.pending = waiting;
        }

        responses.forEach(function (response) {
          if (week !== response.activation_week) return;
          if (response.kind === "buffer_stock") {
            const units = response.params.units;
            const supplier = company.suppliers[product.supplier];
            const lane = company.lanes[product.lane];
            const duty = effects.supplierCost[product.supplier] === undefined
              ? 1
              : effects.supplierCost[product.supplier];
            state.onHand += units;
            outcome.purchase += units * unitCostFor(company, product, product.supplier) * duty;
            const rate = effects.freight[product.lane] === undefined
              ? 1
              : effects.freight[product.lane];
            outcome.freight += units * lane.freight_per_unit * rate;
            outcome.unitsOrdered += units;
          } else if (response.kind === "prebuy") {
            submitOrder(
              company, product, response.params.units, week, effects, rng, state, outcome, used,
              resolveSources(company, product, responses, week, 0)
            );
          }
        });

        let arriving = 0;
        state.pipeline.forEach(function (entry) {
          if (entry[0] <= week) arriving += entry[1];
        });
        if (arriving) {
          state.onHand += arriving;
          state.pipeline = state.pipeline.filter(function (entry) { return entry[0] > week; });
        }

        const demand = trial.demand[product.id][week];
        const sold = Math.min(state.onHand, demand);
        const lost = demand - sold;
        state.onHand -= sold;
        outcome.demand += demand;
        outcome.sold += sold;
        outcome.lost += lost;
        outcome.revenue += sold * product.unit_price;
        outcome.stockout += lost * product.inventory.stockout_penalty_per_unit;
        if (lost > 0) outcome.stockoutWeeks += 1;

        outcome.holding += state.onHand * product.inventory.holding_cost_per_unit_week;
        outcome.capital +=
          (state.onHand * unitCostFor(company, product, product.supplier) *
            (company.capital_cost_rate || 0)) / 52;
        outcome.inventoryEnd.push(state.onHand);

        const inTransit = state.pipeline.reduce(function (sum, entry) { return sum + entry[1]; }, 0);
        const onOrder = state.pending.reduce(function (sum, entry) { return sum + entry[1]; }, 0);
        const position = state.onHand + inTransit + onOrder;
        if (position < state.reorderPoint) {
          const cover = state.onHand / Math.max(1, product.weekly_demand);
          const sources = resolveSources(company, product, responses, week, cover);
          submitOrder(company, product, state.orderQuantity, week, effects, rng, state, outcome, used, sources);
        }
      });
    }

    Object.keys(outcomes).forEach(function (id) {
      const outcome = outcomes[id];
      outcome.fillRate = outcome.demand ? outcome.sold / outcome.demand : 1;
    });

    const totals = {
      products: outcomes,
      oneTimeCost: oneTimeCost,
      ongoingCost: ongoingCost,
      horizonWeeks: company.horizon_weeks,
      planIds: plan.map(function (response) { return response.id; }),
    };
    totals.purchase = sum(outcomes, "purchase");
    totals.freight = sum(outcomes, "freight");
    totals.holding = sum(outcomes, "holding");
    totals.stockout = sum(outcomes, "stockout");
    totals.capital = sum(outcomes, "capital");
    totals.totalCost =
      totals.purchase + totals.freight + totals.holding + totals.stockout + totals.capital +
      oneTimeCost + ongoingCost;
    totals.demand = sum(outcomes, "demand");
    totals.sold = sum(outcomes, "sold");
    totals.lost = sum(outcomes, "lost");
    totals.fillRate = totals.demand ? totals.sold / totals.demand : 1;
    return totals;
  }

  function sum(outcomes, key) {
    return Object.keys(outcomes).reduce(function (total, id) {
      return total + outcomes[id][key];
    }, 0);
  }

  // ------------------------------------------------------------ statistics

  function mean(values) {
    if (!values.length) return 0;
    return values.reduce(function (a, b) { return a + b; }, 0) / values.length;
  }

  function percentile(values, fraction) {
    if (!values.length) return 0;
    const ordered = values.slice().sort(function (a, b) { return a - b; });
    if (ordered.length === 1) return ordered[0];
    const position = fraction * (ordered.length - 1);
    const low = Math.floor(position);
    const high = Math.min(low + 1, ordered.length - 1);
    const weight = position - low;
    return ordered[low] * (1 - weight) + ordered[high] * weight;
  }

  function summarise(label, results, planIds) {
    const costs = results.map(function (result) { return result.totalCost; });
    const fills = results.map(function (result) { return result.fillRate; });
    const lost = results.map(function (result) { return result.lost; });
    const productIds = results.length ? Object.keys(results[0].products) : [];
    const products = {};
    productIds.forEach(function (id) {
      products[id] = {
        fillRate: mean(results.map(function (result) { return result.products[id].fillRate; })),
        lostUnits: mean(results.map(function (result) { return result.products[id].lost; })),
        landedCost: mean(results.map(function (result) {
          return result.products[id].purchase + result.products[id].freight;
        })),
        stockoutWeeks: mean(results.map(function (result) { return result.products[id].stockoutWeeks; })),
      };
    });
    return {
      label: label,
      trials: results.length,
      results: results,
      planIds: planIds || [],
      meanCost: mean(costs),
      p10Cost: percentile(costs, 0.1),
      p50Cost: percentile(costs, 0.5),
      p90Cost: percentile(costs, 0.9),
      meanFill: mean(fills),
      p10Fill: percentile(fills, 0.1),
      p90Fill: percentile(fills, 0.9),
      meanLost: mean(lost),
      products: products,
    };
  }

  function runTrials(company, trials, plan, label) {
    const results = trials.map(function (trial) {
      return simulate(company, trial, plan, trial.seed);
    });
    return summarise(label || "", results, (plan || []).map(function (r) { return r.id; }));
  }

  // -------------------------------------------------------------- evaluate

  function exposureReport(company, shocks) {
    const hitSuppliers = {};
    const hitLanes = {};
    shocks.forEach(function (shock) {
      const targets = resolveTargets(shock.target, company);
      targets.suppliers.forEach(function (id) {
        (hitSuppliers[id] = hitSuppliers[id] || []).push(shock.name);
      });
      targets.lanes.forEach(function (id) {
        (hitLanes[id] = hitLanes[id] || []).push(shock.name);
      });
    });
    return company.products.map(function (product) {
      const reasons = [];
      if (hitSuppliers[product.supplier]) reasons.push.apply(reasons, hitSuppliers[product.supplier]);
      if (hitLanes[product.lane]) reasons.push.apply(reasons, hitLanes[product.lane]);
      return {
        productId: product.id,
        productName: product.name,
        exposed: reasons.length > 0,
        reasons: Array.from(new Set(reasons)).sort(),
      };
    });
  }

  function evaluate(company, scenario, options) {
    options = options || {};
    const trials = options.trials || 300;
    const seed = options.seed === undefined ? 7 : options.seed;
    const drawn = drawTrials(company, scenario.shocks, trials, seed);
    const calmTrials = drawn.map(function (trial) {
      return { seed: trial.seed, demand: trial.demand, shocks: [] };
    });
    const calm = runTrials(company, calmTrials, [], "no shock");
    const shocked = runTrials(company, drawn, [], scenario.name);

    const responses = (scenario.responses || []).map(function (response) {
      const outcome = runTrials(company, drawn, [response], response.name);
      return {
        response: response,
        outcome: outcome,
        netBenefit: shocked.meanCost - outcome.meanCost,
        fillDelta: outcome.meanFill - shocked.meanFill,
        p90Delta: shocked.p90Cost - outcome.p90Cost,
      };
    });
    responses.sort(function (a, b) { return b.netBenefit - a.netBenefit; });

    let portfolio = null;
    const winners = responses.filter(function (r) { return r.netBenefit > 0; }).slice(0, 3);
    const candidates = winners.length ? winners : (responses.length ? [responses[0]] : []);
    let chosen = [];
    let bestNet = 0;
    let bestOutcome = null;
    candidates.forEach(function (candidate) {
      const trialPlan = chosen.concat([candidate.response]);
      const outcome = runTrials(company, drawn, trialPlan, "combined plan");
      const net = shocked.meanCost - outcome.meanCost;
      if (net > bestNet + 1) {
        chosen = trialPlan;
        bestNet = net;
        bestOutcome = outcome;
      }
    });
    if (chosen.length && bestOutcome) {
      portfolio = {
        response: { id: "portfolio", name: "Combined plan", kind: chosen[0].kind },
        outcome: bestOutcome,
        netBenefit: bestNet,
        fillDelta: bestOutcome.meanFill - shocked.meanFill,
        p90Delta: shocked.p90Cost - bestOutcome.p90Cost,
        chosen: chosen,
      };
    }

    return {
      company: company,
      scenario: scenario,
      calm: calm,
      shocked: shocked,
      responses: responses,
      portfolio: portfolio,
      exposure: exposureReport(company, scenario.shocks),
      costDelta: shocked.meanCost - calm.meanCost,
      fillDelta: shocked.meanFill - calm.meanFill,
      worstCost: shocked.p90Cost - calm.p90Cost,
    };
  }

  return {
    mulberry32: mulberry32,
    drawShock: drawShock,
    drawTrial: drawTrial,
    drawTrials: drawTrials,
    effectsForWeek: effectsForWeek,
    resolveTargets: resolveTargets,
    resolveSources: resolveSources,
    simulate: simulate,
    runTrials: runTrials,
    percentile: percentile,
    mean: mean,
    evaluate: evaluate,
    exposureReport: exposureReport,
    DEFAULT_SEVERITY: DEFAULT_SEVERITY,
  };
});
