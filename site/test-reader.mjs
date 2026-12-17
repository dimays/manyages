// The reader's ways in (site/template.html, between "// <reader>" and "// </reader>"): which days a date text names
// ("On this day"), the starting points picked from the content, "Surprise me", how a selection becomes browser history
// (Back and Forward walk the entries opened; a held arrow key is one entry), and the links an entry is shared by.
// Run by tests/test_site_reader.py: `node site/test-reader.mjs` prints "ok N" and exits 0, or names each failure.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const tpl = readFileSync(join(here, "template.html"), "utf8");
const a = tpl.indexOf("// <reader>"), b = tpl.indexOf("// </reader>");
if (a < 0 || b < a) { console.error("template.html has no // <reader> … // </reader> section"); process.exit(1); }
const R = new Function(tpl.slice(a, b) + "\nreturn { daysNamed, onThisDay, startingPoints, START_BANDS, surprise, historyWrite, STEP_SETTLE_MS, entryLink, permaPath };")();

let n = 0;
const fails = [];
const ok = (cond, what) => { n++; if (!cond) fails.push(what); };
const same = (got, want, what) => ok(JSON.stringify(got) === JSON.stringify(want), `${what}: got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`);

// ---------- the days a date text names ----------
same(R.daysNamed("March 15, 44 BCE"), ["3-15"], "a BCE date names its day");
same(R.daysNamed("15 March 44 BCE"), ["3-15"], "day-first dates count too");
same(R.daysNamed("December 16–19, 1998"), ["12-16", "12-19"], "a range within a month names its first and last day");
same(R.daysNamed("March 26 – December 16, 1971"), ["3-26", "12-16"], "a range across months names both ends");
same(R.daysNamed("July 17, 1936 – April 1, 1939"), ["7-17", "4-1"], "a range across years names both ends");
same(R.daysNamed("September 5–12, 1914 (sources differ: September 6–12)"), ["9-5", "9-12"], "an aside in parentheses is not the entry's date");
same(R.daysNamed("November 7, 1917 [O.S. October 25]"), ["11-7"], "an Old Style aside in brackets is left out");
same(R.daysNamed("November 2010 (IMF approval December 16, 2010)"), [], "a month alone names no day");
same(R.daysNamed("c. March 15, 44 BCE"), [], "an approximate day (c.) is not marked");
same(R.daysNamed("before May 3, 1936"), [], "nor a day it happened before");
same(R.daysNamed("c. 1955 – April 30, 1975"), ["4-30"], "an approximate year does not hide an exact end day");
same(R.daysNamed("c. 6th century BCE"), [], "a century names no day");
same(R.daysNamed("December 1642"), [], "a four-digit year is not a day");
same(R.daysNamed("May 1274 BCE; treaty 1258 BCE"), [], "nor is a three- or four-digit BCE year");
same(R.daysNamed("December 190 or January 189 BCE"), [], "a month and a three-digit year names no day");
same(R.daysNamed("February 30, 1712"), [], "an impossible day is ignored");
same(R.daysNamed("February 29, 2024"), ["2-29"], "a leap day is a day");
same(R.daysNamed("66.043 ± 0.043 million years ago"), [], "deep time names no day");
same(R.daysNamed(undefined), [], "no date text, no days");

// ---------- On this day ----------
const ev = (id, when, imp, y, extra = {}) => ({ id, when, imp, y, cites: [], ...extra });
const days = [
  ev("caesar", "March 15, 44 BCE", 1, -44), ev("ides-detail", "March 15, 1493", 3, 1493), ev("cholera", "c. March 15, 1854", 1, 1854),
  ev("ww2", "March 15, 1939", 2, 1939), ev("leap", "February 29, 1504", 2, 1504), ev("feb28", "February 28, 1922", 2, 1922),
  ev("range", "March 1–15, 1990", 2, 1990),
];
same(R.onThisDay(days, 3, 15).map((e) => e.id), ["caesar", "ww2", "range", "ides-detail"], "landmarks first, then by year; a c. day is left out");
same(R.onThisDay(days, 3, 16).map((e) => e.id), [], "a day with nothing is empty (the page then hides the list)");
same(R.onThisDay(days, 2, 28, false).map((e) => e.id), ["leap", "feb28"], "February 28 of a common year brings February 29's events");
same(R.onThisDay(days, 2, 28, true).map((e) => e.id), ["feb28"], "in a leap year they keep their own day");
same(R.onThisDay(days, 2, 29, true).map((e) => e.id), ["leap"], "and show on February 29");

// ---------- Start here ----------
const pool = [
  ev("big-bang", "13.8 billion years ago", 1, -13.8e9, { connections: [{ id: "x" }] }),
  ev("chicxulub", "66 million years ago", 1, -66e6, { connections: [{ id: "big-bang" }, { id: "y" }], images: [{}], why: "w" }),
  ev("writing", "c. 3200 BCE", 2, -3200),
  ev("hammurabi", "c. 1754 BCE", 1, -1754, { cites: [1, 2, 3] }),
  ev("phoenician", "c. 1050 BCE", 1, -1050, { cites: [1] }),
  ev("aa-tie", "c. 1000 BCE", 1, -1000, { cites: [1, 2, 3] }),
  ev("hastings", "October 14, 1066", 2, 1066),
  ev("hastings-detail", "October 14, 1066", 3, 1066),
];
const sp = R.startingPoints(pool);
same(sp.map((x) => [x.band, x.ev.id]), [["Deep time", "chicxulub"], ["Prehistory", "writing"], ["Ancient", "aa-tie"], ["Medieval", "hastings"]],
  "one per stretch: the most connected landmark, else a notable event; ties go to the most cited, then the id; empty stretches are skipped");
ok(sp.find((x) => x.band === "Deep time").ev.id === "chicxulub", "connections in both directions, a picture and a 'why' all count");
same(R.startingPoints(pool.filter((e) => e.id !== "chicxulub")).map((x) => x.ev.id)[0], "big-bang", "when a starting point leaves the content, the next one takes its place");
same(R.startingPoints([]), [], "no content, no starting points");
same(R.startingPoints(pool).map((x) => x.ev.id), sp.map((x) => x.ev.id), "the same content gives the same starting points");
ok(R.START_BANDS.every((band, i) => i === 0 || band.a === R.START_BANDS[i - 1].b), "the stretches of time are contiguous");

// ---------- Surprise me ----------
const seq = (...xs) => { let i = 0; return () => xs[i++ % xs.length]; };
ok(R.surprise(pool, seq(0)).id === "big-bang" && R.surprise(pool, seq(0.99)).id === "hastings-detail", "the random number picks the event");
ok(R.surprise(pool, seq(0), ["big-bang", "chicxulub"]).id === "writing", "it skips the ones it showed recently");
ok(R.surprise(pool, seq(0), pool.map((e) => e.id)).id === "big-bang", "when everything was shown recently it still picks one");
ok(R.surprise([], seq(0)) === null, "an empty pool gives nothing");

// ---------- history ----------
const S = R.STEP_SETTLE_MS;
ok(R.historyWrite({ id: "", stepT: -1e9 }, "caesar", "pick", 0) === "push", "opening an entry on purpose adds a history entry");
ok(R.historyWrite({ id: "caesar", stepT: -1e9 }, "caesar", "pick", 0) === "none", "opening the entry already shown adds nothing");
ok(R.historyWrite({ id: "caesar", stepT: -1e9 }, "", "pick", 0) === "push", "closing the panel is a step Back can undo");
ok(R.historyWrite({ id: "caesar", stepT: -1e9 }, "augustus", "history", 0) === "none", "Back and Forward write nothing");
ok(R.historyWrite({ id: "caesar", stepT: 1000 }, "augustus", "step", 1000 + S) === "push", "a step after a pause adds an entry");
ok(R.historyWrite({ id: "caesar", stepT: 1000 }, "augustus", "step", 1000 + S - 1) === "replace", "a step right after another updates it");
// A held arrow key: 40 steps 33 ms apart, then a pause, then two more quick ones. The caller records each step's time.
const h = { id: "start", stepT: -1e9 };
const acts = [];
const run = (id, how, t) => { const act = R.historyWrite(h, id, how, t); if (how === "step") h.stepT = t; if (act !== "none") h.id = id; acts.push(act); };
for (let i = 0; i < 40; i++) run(`e${i}`, "step", 10000 + i * 33);
run("e40", "step", 10000 + 39 * 33 + S + 500);
run("e41", "step", 10000 + 39 * 33 + S + 700);
same([acts.filter((x) => x === "push").length, acts.filter((x) => x === "replace").length], [2, 40], "a held key is one entry; a burst after a pause is one more");
ok(acts[0] === "push" && acts[40] === "push", "each burst starts with its own entry, so Back returns to where it began");
run("e9", "pick", 99999);
ok(acts[acts.length - 1] === "push", "a click straight after stepping is its own entry");

// ---------- links ----------
const http = { protocol: "https:", origin: "https://example.org", pathname: "/", search: "" };
same(R.entryLink(http, "https://canonical.example/", "an-caesar"), "https://example.org/#an-caesar", "served over http(s), the page's own address");
same(R.entryLink({ ...http, protocol: "http:", origin: "http://127.0.0.1:8000", pathname: "/timeline.html", search: "?x=1" }, "", "a b"),
  "http://127.0.0.1:8000/timeline.html?x=1#a%20b", "the path and query stay; the id is encoded");
same(R.entryLink({ protocol: "file:", origin: "null", pathname: "/Users/me/timeline.html", search: "" }, "https://canonical.example/", "an-caesar"),
  "https://canonical.example/#an-caesar", "from a file, the canonical site's address");
same(R.entryLink({ protocol: "file:", origin: "null", pathname: "/x", search: "" }, "https://canonical.example/#old", "y"), "https://canonical.example/#y", "an old hash is replaced");
same([R.permaPath("event", "an-caesar"), R.permaPath("branch", "roman-republic"), R.permaPath("event", "a/b")],
  ["/e/an-caesar", "/b/roman-republic", "/e/a%2Fb"], "permanent pages: /e/<event>, /b/<branch>");

if (fails.length) { for (const f of fails) console.error("FAIL", f); process.exit(1); }
console.log(`ok ${n}`);
