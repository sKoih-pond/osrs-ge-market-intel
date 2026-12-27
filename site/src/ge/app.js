// GE screener, v1 data contract. No build step and no dependencies (M1).
"use strict";

const DATA = "/ge/data/v1/";
const gp = new Intl.NumberFormat("en-AU");
const LIMITED_BY = { volume: "market volume", buy_limit: "buy limit", capital: "capital" };
const GRADE_LABEL = { A: "sound", B: "usable with care", C: "withheld" };
const EXEC_LABEL = { A: "held up on paper", B: "held up in part on paper", C: "lost money on paper" };

function utc(iso, withDate = true) {
  if (!iso) return "unknown";
  const d = new Date(iso);
  const opts = { timeZone: "UTC", hour: "2-digit", minute: "2-digit", hour12: false };
  if (withDate) Object.assign(opts, { day: "numeric", month: "short", year: "numeric" });
  return `${d.toLocaleString("en-AU", opts)} UTC`;
}

function ago(minutes) {
  if (minutes < 90) return `${Math.round(minutes)} minutes`;
  const hours = minutes / 60;
  return hours < 48 ? `${hours.toFixed(1)} hours` : `${Math.round(hours / 24)} days`;
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "text") node.textContent = v;
    else node.setAttribute(k, v);
  }
  for (const c of children) node.append(c);
  return node;
}

async function load(name) {
  const resp = await fetch(`${DATA}${name}.json`, { cache: "no-cache" });
  if (!resp.ok) throw new Error(`${name}.json: HTTP ${resp.status}`);
  return resp.json();
}

// AT3: every page says so at the top once the newest data is over the stale limit.
function staleness(status) {
  const banner = document.getElementById("stale");
  const ageMin = (Date.now() - Date.parse(status.data_as_of)) / 60000;
  if (ageMin > status.stale_after_minutes) {
    banner.textContent =
      `Stale data: the newest prices are ${ago(ageMin)} old (data to ${utc(status.data_as_of)}). ` +
      "The hourly pipeline has not published since, so ideas below may no longer hold.";
    banner.hidden = false;
  }
}

function fail(err) {
  const banner = document.getElementById("stale");
  banner.textContent = `The data could not be loaded (${err.message}). Try again in a few minutes.`;
  banner.hidden = false;
  document.getElementById("asof").textContent = "No data loaded.";
}

// A grouped amount as one unit (`.amount`, inline-block): it moves to the next line whole,
// and only when it is wider than the whole line (large text on a narrow phone) does it wrap,
// after a thousands separator, never inside a group.
function amount(n, suffix = "") {
  const num = el("span", { class: "amount" });
  gp.format(n).split(",").forEach((group, i) => {
    if (i) num.append(",", document.createElement("wbr"));
    num.append(group);
  });
  const frag = document.createDocumentFragment();
  frag.append(num, suffix);
  return frag;
}

function fact(dl, term, value, defId) {
  const dt = defId ? el("dt", {}, el("a", { href: `#def-${defId}`, text: term })) : el("dt", { text: term });
  dl.append(dt, el("dd", {}, value));
}

// AT1: the Execution grade, read from the item's own paper record (docs/methodology/paper_record.md).
function execution(idea, meta) {
  if (!meta) return null; // a snapshot from before contract 1.1.0
  const link = (text, label, cls) =>
    el("a", { href: "#def-execution_grade", class: `badge exec ${cls}`, "aria-label": label }, text);
  if (!meta.available) {
    return el("p", { class: "grade" }, link("Execution ?", "Execution grade unavailable", "grade-none"), " Unavailable this hour.");
  }
  const rec = idea.execution_record;
  if (!rec) {
    return el("p", { class: "grade" }, link("Execution –", "Execution grade: no record", "grade-none"),
      ` No scored ideas for this item in the ${meta.window_days} days to ${utc(meta.graded_at)}.`);
  }
  const g = idea.execution_grade;
  const n = (count, word) => `${gp.format(count)} ${word}${count === 1 ? "" : "s"}`;
  const kept = rec.share_kept_percent === null ? "nothing was promised" : `${rec.share_kept_percent}% of the promised net GP kept`;
  const record =
    `${n(rec.ideas_scored, "idea")} scored in the ${meta.window_days} days to ${utc(meta.graded_at)}: ` +
    `${gp.format(rec.ideas_filled)} bought something, ${gp.format(rec.wins)} won, ${gp.format(rec.losses)} lost; ${kept}.`;
  if (!g) {
    return el("p", { class: "grade" }, link("Execution –", "Execution grade: not rated yet", "grade-none"),
      ` Not rated yet (needs ${meta.min_filled_ideas} filled ideas). ${record}`);
  }
  return el("p", { class: "grade" }, link(`Execution ${g}`, `Execution grade ${g}, ${EXEC_LABEL[g]}`, `grade-${g}`),
    ` ${EXEC_LABEL[g][0].toUpperCase()}${EXEC_LABEL[g].slice(1)}: ${record}`);
}

// ADR-0009's Prediction dimension (contract 1.2.0, docs/methodology/prediction.md): the chance
// of profit, always beside its band's own evidence, never alone.
const whole = (x) => `${Math.round(x * 100)}%`;

function tenth(x) {
  if (x > 0) return `9 in 10 kept at least ${whole(x)} of what they promised`;
  if (x === 0) return "at least 1 in 10 made nothing or lost money";
  const loss = x <= -1 ? `${(-x).toFixed(1)} times what` : `${whole(-x)} of what`;
  return `1 in 10 lost ${loss} they promised, or more`;
}

function chance(idea, meta) {
  if (!meta) return null; // a snapshot from before contract 1.2.0
  const p = el("p", { class: "grade chance" }, el("a", { href: "/ge/methodology/#chance" }, "Chance of profit:"));
  const c = idea.prediction;
  if (!meta.available) p.append(" unavailable this hour.");
  else if (!c || !c.available) p.append(" not enough history yet.");
  else {
    const [lo, hi] = c.band.split("-").map(Number);
    const to = new Date(meta.fitted_through).toLocaleDateString("en-AU", { timeZone: "UTC", day: "numeric", month: "short", year: "numeric" });
    p.append(" ", el("strong", { text: whole(c.p_profit) }),
      `. Of ${gp.format(c.band_n)} published ideas it put at ${whole(lo)} to ${whole(hi)} in the ${meta.calibration_days} days to ${to}, ` +
      `${whole(c.band_hit_rate)} made money; ${tenth(c.band_p10_kept)}.`);
  }
  return p;
}

function card(idea, meta, prediction) {
  const facts = el("dl", { class: "facts" });
  fact(facts, "Buy at", amount(idea.buy_price, " GP"), "buy_price");
  fact(facts, "Sell at", amount(idea.sell_price, " GP"), "sell_price");
  fact(facts, "Tax", idea.tax_exempt ? "0 GP (exempt)" : amount(idea.tax_per_item, " GP"), "tax_per_item");
  fact(facts, "Net margin", amount(idea.net_margin, " GP each"), "net_margin");
  fact(
    facts,
    "Quantity",
    amount(idea.feasible_quantity, `, set by ${LIMITED_BY[idea.quantity_limited_by]}`),
    "feasible_quantity",
  );
  fact(
    facts,
    "Price window",
    `${utc(idea.price_window_start)} to ${utc(idea.price_window_end, false)}`,
    "price_window",
  );
  const grade = el(
    "p",
    { class: "grade" },
    el("a", { href: "#def-data_grade", class: `badge grade-${idea.data_grade}`, "aria-label": `Data grade ${idea.data_grade}, ${GRADE_LABEL[idea.data_grade]}` },
      `Data ${idea.data_grade}`),
    ` ${GRADE_LABEL[idea.data_grade]}: ${idea.data_grade_reason}`,
  );
  return el(
    "li",
    { class: "idea" },
    el("h3", {}, `${idea.rank}. ${idea.name}`),
    el("p", { class: "net" }, el("a", { href: "#def-net_gp", text: "Net" }), " ", amount(idea.net_gp, " GP")),
    grade,
    ...[execution(idea, meta), chance(idea, prediction)].filter(Boolean),
    facts,
  );
}

async function screener() {
  try {
    const [snapshot, status] = await Promise.all([load("snapshot"), load("status")]);
    staleness(status);
    document.getElementById("asof").textContent =
      `Prices from the hour ending ${utc(snapshot.data_as_of)}. Published ${utc(snapshot.generated_at)}.`;
    const c = snapshot.counts;
    document.getElementById("summary").textContent =
      `${gp.format(c.ideas)} items clear the tax with grade A or B data and can be re-sold as bought; the top ${c.ideas_published} are listed. ` +
      `${gp.format(c.withheld_grade_c_with_margin)} more show a margin but are withheld because their data is grade C.`;
    const list = document.getElementById("ideas");
    list.replaceChildren(...snapshot.ideas.map((idea) => card(idea, snapshot.execution_grade, snapshot.prediction)));
    if (!snapshot.ideas.length) list.replaceChildren(el("li", { text: "No item that can be re-sold as bought clears the tax with sound data this hour. Check back after the next update." }));
  } catch (err) {
    fail(err);
  }
}

function share(x) {
  return x === null ? "not yet measured" : `${(x * 100).toFixed(1)}%`;
}

async function statusPage() {
  try {
    const status = await load("status");
    staleness(status);
    document.getElementById("asof").textContent =
      `Data to ${utc(status.data_as_of)}, published ${utc(status.generated_at)}.`;
    const last = document.getElementById("last");
    const run = status.last_successful_run;
    fact(last, "Last successful run", run ? `${utc(run.finished_at)} (hour ending ${utc(run.interval_end, false)})` : "none recorded yet");
    fact(last, "Newest data", utc(status.data_as_of));
    const f = status.freshness_30d;
    const k = status.completeness_30d;
    const o = status.objective; // required in the status contract: the label follows the published objective
    const totals = document.getElementById("totals");
    fact(totals, `Hours published within ${o.on_time_minutes} minutes`, `${share(f.share_on_time)} (${gp.format(f.hours_on_time)} of ${gp.format(f.hours_expected)} hours; target ${whole(o.on_time_share_target)})`);
    fact(totals, "Buckets recorded", `${share(k.share_present)} (${gp.format(k.buckets_present)} of ${gp.format(k.buckets_expected)})`);
    fact(totals, "Outage buckets", gp.format(k.outage_buckets));
    const body = document.querySelector("#days tbody");
    body.replaceChildren(
      ...status.days.slice().reverse().map((d) =>
        el(
          "tr",
          {},
          el("th", { scope: "row", text: d.date }),
          el("td", { text: d.hours_expected ? `${d.hours_on_time} of ${d.hours_expected}` : "none due" }),
          el("td", { text: `${gp.format(d.buckets_present)} of ${gp.format(d.buckets_expected)}` }),
          el("td", { text: gp.format(d.outage_buckets) }),
        ),
      ),
    );
  } catch (err) {
    fail(err);
  }
}

// AT7: the paper record, from paper.json and one file per day (docs/methodology/paper_record.md).
function kept(x) {
  return x === null ? "nothing promised" : `${x}%`;
}

function weekOf(iso) {
  return utc(iso).replace(/, 00:00 UTC$/, "");
}

// The accuracy figures (contract 1.1.0, `accuracy-v1`): one row for all weeks, then each week.
function pct(x, none) {
  return x === null ? none : `${x.toFixed(1)}%`;
}

// Plain text, not amount(): each cell stays on one line and the table scrolls inside its region.
function accuracyRow(label, a) {
  const cells = [
    gp.format(a.ideas),
    `${pct(a.fill_rate_percent)} (${gp.format(a.filled)})`,
    `${pct(a.profit_rate_percent)} (${pct(a.win_rate_of_filled_percent, "none")} of filled)`,
    a.top10_ideas ? `${pct(a.top10_profit_rate_percent)} of ${gp.format(a.top10_ideas)}` : "none in the top 10",
    pct(a.median_kept_percent, "nothing promised"),
    gp.format(a.promise_mae_gp),
  ];
  return el("tr", {}, el("th", { scope: "row", text: label }), ...cells.map((text) => el("td", { text })));
}

const OUTCOME = { win: "won", loss: "lost", flat: "broke even", no_fill: "bought nothing" };

function traceRow(i) {
  const forced = i.forced_qty
    ? el("td", {}, amount(i.forced_qty), " at ", amount(i.forced_price ?? 0, " GP"),
        i.forced_price_source === "last_trade" ? " (last trade before the 24 hours)" : "")
    : el("td", { text: "none" });
  return el(
    "tr",
    {},
    el("td", { text: String(i.rank) }),
    el("th", { scope: "row", text: i.name ?? `Item ${i.item_id}` }),
    el("td", {}, amount(i.buy_price, " GP")),
    el("td", {}, amount(i.sell_price, " GP")),
    el("td", { text: i.tax_exempt ? "exempt" : "2%" }),
    el("td", {}, amount(i.feasible_quantity)),
    el("td", {}, amount(i.bought_qty)),
    el("td", {}, amount(i.sold_qty)),
    forced,
    el("td", {}, amount(i.realised_gp, ` GP, ${OUTCOME[i.outcome]}`)),
    el("td", {}, amount(i.promised_gp, " GP")),
  );
}

function messageRow(tbody, text) {
  const cols = tbody.closest("table").querySelectorAll("thead th").length;
  tbody.replaceChildren(el("tr", {}, el("td", { colspan: String(cols), text })));
}

async function methodologyPage() {
  const daySel = document.getElementById("day");
  const hourSel = document.getElementById("hour");
  const body = document.querySelector("#trace tbody");
  try {
    const [record, status] = await Promise.all([load("paper"), load("status")]);
    staleness(status);
    const asof = document.getElementById("asof");
    if (!record.available || !record.totals) {
      const why = record.available
        ? "No published idea has been scored yet: an idea is scored once its 24 hours are over."
        : "The record could not be read this hour. It will be back with the next update.";
      asof.textContent = why;
      for (const id of ["all-h", "weeks-h", "accuracy-h", "trace-h"]) document.getElementById(id).closest("section").hidden = true;
      return;
    }
    asof.textContent =
      `Ideas published from the hour ending ${utc(record.first_hour)} to the hour ending ${utc(record.last_hour)}, ` +
      `scored under policy ${record.policy} (scorer ${record.scorer_version}). Updated ${utc(record.generated_at)}.`;
    const t = record.totals;
    const totals = document.getElementById("totals");
    fact(totals, "Ideas scored", amount(t.ideas), "f-ideas");
    fact(totals, "Bought anything", amount(t.filled, ` (${gp.format(t.no_fill)} bought nothing)`), "f-bought");
    fact(totals, "Won", amount(t.wins), "f-won");
    fact(totals, "Lost", amount(t.losses, t.flat ? ` (${gp.format(t.flat)} broke even)` : ""), "f-won");
    fact(totals, "Median result of an idea that bought",
      t.median_filled_gp === null ? "none bought" : amount(t.median_filled_gp, " GP"), "f-realised");
    fact(totals, "Realised in all", amount(t.realised_gp, " GP"), "f-realised");
    fact(totals, "Promised in all", amount(t.promised_gp, " GP"), "f-promised");
    fact(totals, "Share of the promise kept", kept(t.share_kept_percent), "f-kept");
    document.querySelector("#weeks tbody").replaceChildren(
      ...record.weeks.slice().reverse().map((w) =>
        el(
          "tr",
          {},
          el("th", { scope: "row", text: weekOf(w.week_start) }),
          el("td", {}, amount(w.ideas)),
          el("td", {}, amount(w.filled)),
          el("td", {}, amount(w.wins)),
          el("td", {}, amount(w.losses)),
          el("td", {}, amount(w.realised_gp, " GP")),
          el("td", {}, amount(w.promised_gp, " GP")),
          el("td", { text: kept(w.share_kept_percent) }),
        ),
      ),
    );
    const acc = record.accuracy; // absent before contract 1.1.0, or when it could not be computed
    if (acc) {
      document.querySelector("#accuracy tbody").replaceChildren(
        accuracyRow("All weeks", acc.overall),
        ...acc.weeks.slice().reverse().map((w) => accuracyRow(weekOf(w.week_start), w)),
      );
    } else {
      document.getElementById("accuracy").closest(".scroll").hidden = true;
      document.getElementById("accuracy-key").hidden = true;
      document.getElementById("accuracy-none").hidden = false;
    }
    let day = null;
    let wanted = null; // the day the latest request is for: an older response is dropped
    const showHour = () => {
      body.replaceChildren(...day.ideas.filter((i) => i.snapshot_at === hourSel.value).map(traceRow));
    };
    const showDay = async () => {
      const date = daySel.value;
      wanted = date;
      hourSel.disabled = true;
      messageRow(body, `Loading ${date}…`);
      try {
        const resp = await fetch(`${DATA}paper/${date}.json`, { cache: "no-cache" });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const doc = await resp.json();
        if (wanted !== date) return;
        day = doc;
        const hours = [...new Set(day.ideas.map((i) => i.snapshot_at))];
        hourSel.replaceChildren(...hours.reverse().map((h) => el("option", { value: h, text: utc(h, false) })));
        hourSel.disabled = false;
        showHour();
      } catch (err) {
        if (wanted !== date) return;
        day = null;
        hourSel.replaceChildren();
        messageRow(body, `The ideas of ${date} could not be loaded (${err.message}). Try again, or pick another day.`);
      }
    };
    daySel.replaceChildren(...record.days.slice().reverse().map((d) => el("option", { value: d, text: d })));
    daySel.addEventListener("change", showDay);
    hourSel.addEventListener("change", showHour);
    if (record.days.length) await showDay();
    else {
      daySel.disabled = true;
      messageRow(body, "No scored ideas to show yet.");
    }
  } catch (err) {
    fail(err);
  }
}

// AT6: unusual price moves, one entry per episode (docs/evidence/anomaly_v1.md).
const REASON_LABEL = {
  outage: "Outage in the feed",
  grade_c: "Data grade C",
  single_trade: "One trade on a side",
  stale_side: "A side stopped trading",
  one_bucket_spike: "One 5-minute spike",
  one_sided: "Only one side moved",
  no_history: "Too little history",
};
const UNAVAILABLE = {
  switched_off: "it is switched off for now",
  out_of_time: "the hourly run was short of time",
  timed_out: "it took too long this hour",
  failed: "it could not be worked out this hour",
};

function hours(n) {
  return `${gp.format(n)} hour${n === 1 ? "" : "s"}`;
}

// Counts across items: one item in one hour is one item-hour.
function itemHours(n) {
  return `${gp.format(n)} item-hour${n === 1 ? "" : "s"}`;
}

function moveCard(e) {
  const up = e.direction === "up";
  const word = up ? "Up" : "Down";
  // A tiny share of a dear item's price still rounds to 0.0: say so in words.
  const size = Math.abs(e.move_percent);
  const pct = size < 0.05 ? "under 0.1%" : `${size.toFixed(1)}%`;
  const facts = el("dl", { class: "facts" });
  fact(facts, "Robust z", `${e.z > 0 ? "+" : ""}${e.z.toFixed(1)}`, "a-z");
  fact(facts, "Moving for", `${hours(e.persistence_hours)}, since ${utc(e.moving_since)}`, "a-persistence");
  // From the first alert hour's start to the latest one's end; the end's date only if it differs.
  const from = new Date(e.first_alert_hour);
  const to = new Date(Date.parse(e.last_alert_hour) + 3600e3);
  const sameDay = from.toISOString().slice(0, 10) === to.toISOString().slice(0, 10);
  const span = `${utc(from.toISOString())} to ${utc(to.toISOString(), !sameDay)} (${hours(e.alert_hours)})`;
  fact(facts, "Alert hours", span, "a-alerts");
  fact(facts, "Volume", el("span", {}, amount(e.high_volume, " bought, "), amount(e.low_volume, " sold")), "a-volume");
  const evidence = el("ul", { class: "evidence" }, ...e.evidence.map((t) => el("li", { text: t })));
  return el(
    "li",
    { class: "idea" },
    el("h3", { text: e.name }),
    el(
      "p",
      { class: "net" },
      el("span", { "aria-hidden": "true" }, up ? "\u25B2 " : "\u25BC "),
      `${word} ${pct} `,
      el("a", { href: "#def-a-move", text: "on its 7-day median" }),
    ),
    el(
      "p",
      { class: "grade" },
      el("a", { href: "#def-a-grade", class: `badge grade-${e.data_grade}`, "aria-label": `Data grade ${e.data_grade}` }, `Data ${e.data_grade}`),
      ` ${GRADE_LABEL[e.data_grade][0].toUpperCase()}${GRADE_LABEL[e.data_grade].slice(1)}.`,
    ),
    facts,
    el("details", {}, el("summary", { text: "Evidence" }), evidence),
  );
}

async function anomaliesPage() {
  const now = document.getElementById("now");
  const earlier = document.getElementById("earlier");
  const held = document.getElementById("held");
  try {
    const status = await load("status");
    staleness(status);
  } catch (err) {
    fail(err);
    return;
  }
  const off = (text) => {
    const box = document.getElementById("unavailable");
    box.textContent = text;
    box.hidden = false;
    document.getElementById("asof").textContent = "No moves to show this hour.";
    now.replaceChildren(el("li", { text: "Nothing to show. Check back after the next hourly update." }));
    earlier.replaceChildren(el("li", { text: "Nothing to show." }));
    document.getElementById("held-note").textContent = "No counts this hour.";
  };
  let feed;
  try {
    feed = await load("anomalies");
  } catch (err) {
    off(`The moves could not be loaded (${err.message}). The trade ideas are not affected. Try again in a few minutes.`);
    return;
  }
  if (!feed.available) {
    off(`The moves are not published for the hour ending ${utc(feed.data_as_of)}: ${UNAVAILABLE[feed.unavailable_reason] || "unavailable"}. The trade ideas are not affected.`);
    return;
  }
  const c = feed.counts;
  document.getElementById("asof").textContent =
    `Hours from ${utc(feed.window.start)} to ${utc(feed.window.end)}. Published ${utc(feed.generated_at)}.`;
  const ongoing = feed.episodes.filter((e) => e.ongoing);
  const ended = feed.episodes.filter((e) => !e.ongoing);
  const cut = c.episodes_listed < c.episodes;
  const listed = cut ? ` Only ${gp.format(c.episodes_listed)} are listed: moving now first, then the newest.` : "";
  document.getElementById("now-note").textContent =
    `${gp.format(c.episodes_ongoing)} moving in the newest hour, strongest first. ${gp.format(c.episodes)} in the last 24 hours (${itemHours(c.alert_hours)} of alerts).${listed}`;
  now.replaceChildren(...ongoing.map(moveCard));
  if (!ongoing.length) now.replaceChildren(el("li", { text: "No item is moving unusually in the newest hour. Check back after the next update." }));
  earlier.replaceChildren(...ended.map(moveCard));
  if (!ended.length) {
    const why = cut ? `None listed: the list stops at ${gp.format(c.episodes_listed)} moves, and the moves still going fill it.` : "None in the last 24 hours.";
    earlier.replaceChildren(el("li", { text: why }));
  } else if (cut) {
    earlier.append(el("li", { text: `${gp.format(c.episodes - c.episodes_listed)} older moves are not listed.` }));
  }
  fact(held, "Held back in all", itemHours(c.held_back_hours));
  for (const code of feed.detector.reasons) {
    fact(held, REASON_LABEL[code] || code, itemHours(c.held_back_by_reason[code]), `r-${code}`);
  }
  fact(held, "No Data grade", itemHours(c.grade_unknown_hours), "a-grade");
}

const PAGE = document.body.dataset.page;
if (PAGE === "status") statusPage();
else if (PAGE === "methodology") methodologyPage();
else if (PAGE === "anomalies") anomaliesPage();
else screener();
