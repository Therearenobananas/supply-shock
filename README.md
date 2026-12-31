# supply-shock

A Monte Carlo supply chain shock simulator for small importers.

Describe a company's supply chain in a JSON file: which factories make what,
which lanes the goods move on, how much stock is held, how demand behaves.
Then describe the bad thing that happens. `supply-shock` runs the year three
hundred times and tells you what breaks, what the damage costs, how bad the bad
years are, and which of your options actually pays for itself.

Python 3.8+, standard library only. Nothing to install.

There is a hosted demo of the same engine, with the demo company and all five
scenarios, at <https://therearenobananas.github.io/supply-shock/>. It runs in the
browser, so you can click a shock and read the report without installing anything.

```bash
git clone https://github.com/Therearenobananas/supply-shock.git
cd supply-shock
python3 -m supply_shock demo
```

```
==========================================================================
 EVERY SCENARIO AT ONCE  |  Northwind Home Goods
 300 simulated years per scenario, 52 weeks each
==========================================================================
scenario                                extra cost  service   change     best plan
----------------------------------------------------------------------------------
Tariff plus port strike                USD 152,098    93.8%    -4.7%    USD 12,065
West Coast port closure                 USD 41,121    92.0%    -6.5%    USD 19,100
Red Sea route cut                       USD 67,005    94.7%    -3.8%    USD 37,735
Supplier goes down                      USD 53,122    88.4%   -10.1%    USD 30,443
Tariff regime change                   USD 137,719    98.4%     0.0%    USD 12,546
```

## Why it exists

The tools that answer this question properly, anyLogistix, AnyLogic, the
consultancies' supply chain suites, cost six figures a year and assume you have
a supply chain department to drive them. The companies that need the answer
most are small and mid-size importers running the whole thing out of a
spreadsheet, finding out what a port strike costs them after the port strike.

`supply-shock` is the cheap, readable version. One command, one report, no
licence, no consultant. The engine is deliberately plain: a weekly inventory
simulation with capacity, lead times and costs, run many times so you get a
distribution instead of a guess.

## What it answers

- **What breaks.** Which products, suppliers and lanes the shock actually hits, and how much of your volume runs through them.
- **What it costs.** Extra landed cost per year, plus the margin lost on sales you cannot fill, with a good year and a bad year either side of the average.
- **Whether you still meet your service level.** Fill rate against your own target, per product.
- **Which response is worth paying for.** Every option in the scenario file is simulated against the same simulated years and ranked by net benefit after its own setup cost.
- **What to do together.** The engine greedily combines the winners into one plan and reports that plan's numbers.

## Example report

This is `python3 -m supply_shock run supplier_failure`, trimmed:

```
 SUPPLY SHOCK REPORT  |  Northwind Home Goods
 Scenario: Supplier goes down
 300 simulated years, 52 weeks each
==========================================================================

The Jiangsu ceramics factory loses its main kiln line: output drops to
near zero for twelve weeks from week 14. That factory makes two of your
four products.

WHAT HAPPENS IF YOU DO NOTHING
--------------------------------------------------------------------------
  Extra cost:        USD 53,122 a year on average (5.2% more)
  Range:            USD 49,218 in a good year, USD 53,692 in a bad one
  Service level:    88.4% of demand shipped (was 98.4%, target 95.0%)
  Lost sales:       7,409 units a year, about USD 224,855 of margin
  Verdict:          misses your 95.0% service target by 6.6 points

WHERE IT BREAKS
--------------------------------------------------------------------------
50.0% of your product lines depend on something this shock hits:
  - Ceramic Mug Set (4-pack): Kiln line failure
  - Stoneware Planter (8 inch): Kiln line failure

product                               fill   no shock   units short     landed cost
--------------------------------------------------------------------------
Ceramic Mug Set (4-pack)             84.1%      97.4%         3,582     USD 249,196
Stoneware Planter (8 inch)           73.8%      99.0%         3,556     USD 104,219
Bamboo Cutting Board                 99.9%      99.9%            10     USD 243,897
Linen Throw Blanket                  97.8%      97.7%           262     USD 294,940

WHAT YOU CAN DO, CHEAPEST FIRST
--------------------------------------------------------------------------
#  response                                        net benefit  cost to run   fill
--------------------------------------------------------------------------
1  Build six extra weeks of mugs                    USD 30,443        USD 0  94.8%
2  Nearshore planters to Guadalajara                 USD 7,606   USD 18,000  93.4%
3  Air-freight planters through the outage          -USD 6,292    USD 4,000  88.5%
4  Qualify a Vietnamese second source for mugs      -USD 9,437   USD 22,000  92.9%

RECOMMENDED PLAN
--------------------------------------------------------------------------
Do these together: Build six extra weeks of mugs.
  Net benefit:      USD 30,443 a year
  Service level:    94.8% (vs 88.4% doing nothing)
  Bad year:         USD 23,434 extra cost, down from USD 53,692
```

Note what the ranking does with an expensive idea. Qualifying a second factory
sounds like the responsible answer, and here it loses money: the buffer beats
it, because the outage is twelve weeks and a factory qualification costs
$22,000. The report says so instead of flattering the obvious move.

## The demo company

`examples/demo_company.json` is Northwind Home Goods, a made-up importer with
four products, seven factories and ten lanes, about $2.5M of sales a year.

| product | price | cost | units a week | made in | lane |
|---|---|---|---|---|---|
| Ceramic Mug Set (4-pack) | $34 | $11.50 | 420 | Jiangsu, CN | Ningbo to Los Angeles |
| Stoneware Planter (8 inch) | $28 | $8.90 | 260 | Jiangsu, CN | Ningbo to Los Angeles |
| Bamboo Cutting Board | $42 | $13.40 | 310 | Da Nang, VN | Haiphong to Los Angeles |
| Linen Throw Blanket | $76 | $24.80 | 220 | Jaipur, IN | Nhava Sheva to Los Angeles |

Mugs and throws carry a 52-week seasonality curve, so the year has a Q4 peak
and a winter peak. Every supplier has a lead time, a weekly capacity and an
on-time rate. Every lane has a transit time, a freight rate, a weekly capacity
and a reliability.

## The five demo scenarios

| scenario | what happens | the question it asks |
|---|---|---|
| `tariff_regime_change` | 35-55% duty on Chinese goods from week 10, permanent | move production, buy early, or eat it |
| `port_closure` | Los Angeles and Long Beach shut for six weeks, three-week queue after | reroute, buffer, or fly |
| `supplier_failure` | the Jiangsu factory loses its kiln line for twelve weeks | second source or safety stock |
| `route_conflict` | the Suez route is cut, four weeks slower and freight doubles | pay the detour or change route |
| `compound_crisis` | the tariff and a port strike in the same year | what two shocks together do |

Each one ships with the responses a real importer would consider, with the
assumptions written down in the file.

## How a simulated year works

Each trial is one year, one week at a time, for every product:

1. **Open orders ship.** Anything the supplier or lane could not take last week gets another try this week, at whatever capacity is available.
2. **Interventions fire.** A buffer lands in the warehouse, a pre-buy goes out, a second source or a reroute starts on its activation week.
3. **Stock arrives.** Orders placed weeks ago land, if their lead time and transit are up.
4. **You sell what you have.** Demand is drawn from the forecast, the seasonality curve and a shock multiplier. Anything you cannot fill is a lost sale.
5. **You pay to hold it.** Holding cost per unit per week, plus the cost of the cash tied up in stock at your capital cost rate.
6. **You reorder.** If the inventory position, on hand plus on the water plus on order, falls to the reorder point, an order goes out. Supplier capacity and lane capacity decide how much of it actually ships.

A shock is a start week, a duration, a target and a severity. A tariff
multiplies unit cost on the targeted country, a port closure zeroes lane
capacity and adds queue delay, a supplier failure zeroes factory output, a
route cut takes capacity, adds a detour and raises freight. Two shocks on the
same supplier compound.

### What the cost number includes

| line | what it is |
|---|---|
| purchase | units received times the unit cost at the time you ordered, including any duty |
| freight | units times the lane rate at the time you booked |
| holding | units in stock at the end of each week times the weekly holding rate |
| capital | the same stock valued at unit cost, times your cost of capital |
| stockout | lost units times the margin you set as the penalty |
| setup | one-time cost of each response you turn on |

### Why the comparison is fair

Demand and shock severity are drawn once per trial and then reused by every
intervention. So when the report says a buffer saves $30,443, that is the same
three hundred years with and without the buffer, not a different roll of the
dice. Percentiles are reported as well as averages, because a shock that is
fine on average and ruinous one year in ten is a different problem.

## Your own company

The smallest useful file, also in `examples/minimal/company.json`:

```json
{
  "name": "Cedar and Clay",
  "currency": "USD",
  "horizon_weeks": 26,
  "service_target": 0.95,
  "capital_cost_rate": 0.08,
  "suppliers": {
    "kiln": { "country": "CN", "unit_cost": 9.00, "lead_time_weeks": 4,
              "weekly_capacity": 300, "on_time_rate": 0.92 }
  },
  "lanes": {
    "sea": { "origin_country": "CN", "transit_weeks": 4, "freight_per_unit": 1.60,
             "weekly_capacity": 600, "reliability": 0.9 }
  },
  "products": [
    { "id": "mug", "name": "Stoneware Mug", "unit_price": 26.00, "unit_cost": 9.00,
      "weekly_demand": 200, "demand_cv": 0.2, "supplier": "kiln", "lane": "sea",
      "inventory": { "on_hand": 1800, "reorder_point": 1600, "order_quantity": 1200,
                     "holding_cost_per_unit_week": 0.035,
                     "stockout_penalty_per_unit": 17.00 } }
  ]
}
```

```bash
python3 -m supply_shock run tariff \
  --company examples/minimal/company.json \
  --scenarios-dir examples/minimal/scenarios
```

### Fields

**Supplier**

| field | meaning |
|---|---|
| `country` | used by country-wide shocks such as a tariff |
| `unit_cost` | what you pay per unit, before duty |
| `lead_time_weeks` | production time before the goods leave |
| `weekly_capacity` | the most units the factory can make in a week |
| `on_time_rate` | chance a shipment leaves on time; a late one adds a week |
| `min_order_qty` | smallest order the factory will accept (default 1) |

**Lane**

| field | meaning |
|---|---|
| `mode` | `ocean`, `ocean+rail`, `truck`, anything you like; it is a label |
| `origin_country` | lets a country-wide shock find the lanes that start there |
| `transit_weeks` | time on the water and on the rail |
| `freight_per_unit` | rate you pay per unit |
| `weekly_capacity` | the most units the lane can move in a week |
| `reliability` | chance the lane runs on time; a late one adds a week |

**Product**

| field | meaning |
|---|---|
| `unit_price` | what you sell it for |
| `unit_cost` | what you pay your primary supplier, if it differs from the supplier's standard price |
| `weekly_demand` | average units sold in a week |
| `demand_cv` | how noisy demand is, as a fraction of the average (0.2 is normal for consumer goods) |
| `seasonality` | optional 52-week list of multipliers, wrapping if the horizon is longer |
| `inventory` | `on_hand`, `reorder_point`, `order_quantity`, `holding_cost_per_unit_week`, `stockout_penalty_per_unit` |

`stockout_penalty_per_unit` should be the margin you lose when a sale walks,
so roughly `unit_price - unit_cost`. Set it low and the simulator will tell you
that running out of stock is cheap, because you told it so.

## Shocks

A scenario file holds a list of shocks and a list of responses.

```json
{
  "id": "suez-diversion",
  "kind": "route_cut",
  "name": "Suez diversion",
  "description": "Cape of Good Hope routing adds four weeks and doubles freight.",
  "target": { "lane": "nhava-la" },
  "start_week": 8,
  "duration_weeks": 30,
  "severity": [0.7, 1.0],
  "delay_weeks": 4,
  "freight_increase": 1.2,
  "jitter_weeks": 2
}
```

| kind | what it does | severity means |
|---|---|---|
| `tariff` | raises unit cost on the target | duty as a fraction of cost (0.4 is 40%) |
| `port_closure` | cuts lane capacity, adds `delay_weeks` | share of capacity lost (1.0 is closed) |
| `supplier_failure` | cuts factory output | share of output lost |
| `route_cut` | cuts capacity, adds delay, multiplies freight by `1 + freight_increase` | share of capacity lost |
| `freight_spike` | raises the lane rate | rate increase as a fraction |
| `demand_surge` | raises demand on everything | demand increase as a fraction |

`target` takes `{"country": "CN"}`, `{"supplier": "id"}`, `{"lane": "id"}`, or
the plural `{"suppliers": [...]}` and `{"lanes": [...]}`. A country target hits
every supplier in that country and every lane that starts there.

`duration_weeks` left out means the shock lasts the rest of the year.
`jitter_weeks` moves the start week by that much either way, so the report
covers an early shock and a late one. `severity` is a fixed number or a
`[low, high]` range drawn per trial.

## Responses

| kind | what it changes | key params |
|---|---|---|
| `dual_source` | splits orders between the primary supplier and a second one | `supplier`, `lane`, `share`, `activation_week` |
| `reroute` | sends a share of volume over another lane | `from_lane`, `to_lane`, `share`, `activation_week` |
| `buffer_stock` | adds units to stock on the activation week, at that week's prices | `units`, `activation_week` |
| `prebuy` | places an extra order early, at the old price | `units`, `activation_week` |
| `air_freight` | flies a share of volume while cover is below a threshold | `share`, `cost_multiplier`, `lead_time_weeks`, `max_units_per_week`, `trigger_cover_weeks` |

Every response also takes `setup_cost`, `ongoing_cost_per_week`,
`deactivate_week` (for a temporary fix such as a booking that reverts) and
`assumptions`, which is free text that travels with the result so the person
reading the report knows what the number rests on.

## Command line

```bash
python3 -m supply_shock list                     # the scenarios in a directory
python3 -m supply_shock run tariff_regime_change # one scenario, full report
python3 -m supply_shock run all                  # every scenario, one after another
python3 -m supply_shock all                      # every scenario, with a summary table
python3 -m supply_shock demo                     # same as all
```

| flag | meaning |
|---|---|
| `--company PATH` | the company file (default `examples/demo_company.json`) |
| `--scenarios-dir PATH` | where the scenario files live |
| `--trials N` | simulated years per scenario (default 300) |
| `--seed N` | random seed (default 7) |
| `--json` | machine-readable output instead of the report |
| `--no-products` | leave the per-product table out of the report |

Run these from the repository root, or pass `--company` and `--scenarios-dir`
so it knows where your files are. `pip install .` gives you the same commands
as `supply-shock`.

## Using it as a library

```python
from supply_shock import load_company, load_scenario, evaluate, analysis_to_dict

company = load_company("examples/demo_company.json")
scenario = load_scenario("examples/scenarios/port_closure.json", company)
analysis = evaluate(company, scenario, trials=500, seed=7)

print(analysis.shocked.mean_cost, analysis.shocked.p90_cost)
for result in analysis.responses:
    print(result.response.name, round(result.net_benefit))
```

## Tests

```bash
python3 -m unittest discover -s tests -t .
```

85 tests, no fixtures beyond a built-in one-product company: config validation,
shock targeting and compounding, inventory and cost arithmetic, capacity and
backlogs, every response kind, determinism, percentiles, the report, the JSON
export and the command line.

## Limitations

- **One echelon.** Your suppliers' own suppliers are not modelled. If a factory's input runs short, that has to be entered as a capacity cut.
- **Lost sales, not backorders.** An unfilled order walks. For products customers wait for, the penalty should be set low.
- **Weekly buckets.** Useful for ocean freight, too coarse for a same-day truck problem.
- **Independent demand.** Products do not cannibalise each other; a demand surge moves them together.
- **Static freight.** A lane rate is a number, not a market. A freight spike is a shock, not a curve.
- **Buffer stock lands instantly** on its activation week, at that week's prices, and is charged purchase plus freight. Real buffers need the lead time, so set the activation week early.
- **One currency.** No FX.
- **The numbers are only as good as the file.** This is a decision aid for people who know their supply chain, not an oracle.

## Roadmap

- Import a company from a spreadsheet, so nobody has to hand-write JSON.
- A scenario builder that writes the JSON for you.
- Live freight indices and tariff feeds as shock inputs.
- A hosted version with saved companies, so an importer can run this every quarter.

## License

Source available under the [Business Source License 1.1](LICENSE), with Joshua
Budd as licensor. In plain words:

- Read it, run it, copy it, change it, share it, and use it for evaluation, research or teaching. No permission needed, no fee.
- Production use, or any commercial use, needs a written license from the licensor. That includes running it inside a company to make decisions, or building a product on top of it.
- Each version converts to the Apache License 2.0 four years after it is published, so everything here becomes open source on a timer.

For a commercial license, get in touch through the repository.
