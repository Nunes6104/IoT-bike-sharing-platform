"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const core = require("../public/core.js");

test("strict filter parser emits an explicit UTC-04:00 timestamp", function () {
  assert.equal(core.parseDateTime("2024-03-09T06:07"), "2024-03-09T06:07:00-04:00");
  assert.equal(core.parseDateTime("2024-02-29T23:59"), "2024-02-29T23:59:00-04:00");
});

test("filter parser rejects invalid calendar dates and non-padded input", function () {
  assert.throws(function () { core.parseDateTime("2024-02-31T12:00"); });
  assert.throws(function () { core.parseDateTime("2024-03-1T12:00"); });
  assert.throws(function () { core.parseDateTime(""); });
  assert.throws(function () { core.parseDateTime("2024-03-01T24:00"); });
});

test("exclusive end minimum advances one source-local minute including day boundaries", function () {
  assert.equal(core.minimumEnd("2024-03-20T14:30"), "2024-03-20T14:31");
  assert.equal(core.minimumEnd("2024-02-29T23:59"), "2024-03-01T00:00");
  assert.equal(core.minimumEnd("2024-12-31T23:59"), "2025-01-01T00:00");
  assert.throws(function () { core.minimumEnd(""); });
  assert.throws(function () { core.minimumEnd("9999-12-31T23:59"); });
});

test("formatter uses fixed UTC-04:00 dd/mm/yyyy hh:mm regardless of host timezone", function () {
  assert.equal(core.formatTimestamp("2024-03-20T12:34:00Z"), "20/03/2024 08:34");
  assert.equal(core.formatBucket("2024-03-20", "day"), "20/03/2024 00:00");
  assert.equal(core.formatBucket("2024-03-20T08:00-04:00", "hour"), "20/03/2024 08:00");
});

test("analytics date controls cover both dataset periods but reject adjacent months", function () {
  const html = fs.readFileSync(path.join(__dirname, "..", "public", "index.html"), "utf8");
  function bounds(id) {
    const tag = html.match(new RegExp(`<input id="${id}"[^>]+>`))[0];
    return {
      min: tag.match(/\bmin="([^"]+)"/)[1],
      max: tag.match(/\bmax="([^"]+)"/)[1]
    };
  }
  function includes(range, value) { return range.min <= value && value <= range.max; }
  const start = bounds("start");
  const end = bounds("end");
  assert.ok(includes(start, "2024-03-13T00:00"));
  assert.ok(includes(start, "2024-03-20T00:00"));
  assert.ok(includes(end, "2024-03-20T00:00"));
  assert.ok(includes(end, "2024-03-23T00:00"));
  for (const range of [start, end]) {
    assert.ok(!includes(range, "2024-02-29T23:59"));
    assert.ok(!includes(range, "2024-04-01T00:00"));
  }
  assert.equal(core.minimumEnd(start.max), end.max);
});

test("inventory check compares reported counts with capacity without double-counting e-bikes", function () {
  const station = {
    capacity: 14,
    status: {
      num_bikes_available: 13,
      num_ebikes_available: 3,
      num_bikes_disabled: 1,
      num_docks_available: 0,
      num_docks_disabled: 0
    }
  };
  assert.deepEqual(core.inventoryCheck(station), { state: "matches", inventoryTotal: 14 });
  assert.deepEqual(core.inventoryCheck({
    capacity: 14,
    status: { ...station.status, num_docks_available: 1 }
  }), { state: "differs", inventoryTotal: 15 });
});

test("inventory check keeps unavailable or incomplete counts unknown", function () {
  assert.deepEqual(core.inventoryCheck({ capacity: 14, status: null }), {
    state: "unknown",
    inventoryTotal: null
  });
  assert.deepEqual(core.inventoryCheck({
    capacity: 14,
    status: { num_bikes_available: 0, num_docks_available: 14 }
  }), { state: "unknown", inventoryTotal: null });
});

test("cluster summary uses the latest selected day and excludes unknown values", function () {
  const summary = core.latestClusterSummary([
    { window_start: "2024-03-19", cluster_id: 0, features: { net_arrivals: 100 } },
    { window_start: "2024-03-20", cluster_id: 1, features: { net_arrivals: 4, casual_share: null } },
    { window_start: "2024-03-20", cluster_id: 1, features: { net_arrivals: -2, casual_share: 0.4 } },
    { window_start: "2024-03-20", cluster_id: 0, features: { net_arrivals: 0 } }
  ]);
  assert.equal(summary.date, "2024-03-20");
  assert.deepEqual(summary.clusters.map(function (cluster) { return cluster.cluster_id; }), [0, 1]);
  assert.equal(summary.clusters[1].stations, 2);
  assert.equal(summary.clusters[1].averages.net_arrivals, 1);
  assert.equal(summary.clusters[1].averages.casual_share, 0.4);
  assert.equal(summary.clusters[0].averages.casual_share, null);
  assert.deepEqual(core.latestClusterSummary([]), { date: null, clusters: [] });
});

test("dashboard shell asset URLs resolve through the Node-RED allowlist", function () {
  const dashboard = path.join(__dirname, "..");
  const html = fs.readFileSync(path.join(dashboard, "public", "index.html"), "utf8");
  const flows = JSON.parse(fs.readFileSync(path.join(dashboard, "flows.json"), "utf8"));
  const route = flows.find(function (node) { return node.id === "dash-assets-in"; });
  const resolver = flows.find(function (node) { return node.id === "dash-assets-allowlist"; });
  assert.equal(route.url, "/assets/:asset");
  const resolve = new Function("msg", resolver.func);
  const urls = Array.from(html.matchAll(/(?:href|src)="(\/assets\/[^"]+)"/g), function (match) { return match[1]; });
  assert.ok(urls.length > 0);
  for (const url of urls) {
    const asset = url.slice("/assets/".length);
    assert.ok(asset && !asset.includes("/"), `${url} does not match ${route.url}`);
    const [allowed, rejected] = resolve({ req: { params: { asset } } });
    assert.ok(allowed && !rejected, `${url} is not allowlisted`);
  }
});

test("station profile page and ML API paths use the fixed authenticated HTTPS proxy", function () {
  const dashboard = path.join(__dirname, "..");
  const html = fs.readFileSync(path.join(dashboard, "public", "index.html"), "utf8");
  const flows = JSON.parse(fs.readFileSync(path.join(dashboard, "flows.json"), "utf8"));
  const page = flows.find(function (node) { return node.id === "dash-profiles-in"; });
  const proxy = flows.find(function (node) { return node.id === "bikes-api-proxy"; });
  assert.equal(page.url, "/bike-sharing/profiles");
  assert.match(html, /data-route="profiles"/);
  const forward = new Function("msg", "global", proxy.func);
  ["/api/ml/model", "/api/ml/profiles", "/api/ml/flags"].forEach(function (route) {
    const [request] = forward({
      req: { path: route, url: route + "?start=2024-03-20&end=2024-03-21" }
    }, { get: function () { return "test-token"; } });
    assert.equal(request.url, "https://processor:8443" + route + "?start=2024-03-20&end=2024-03-21");
    assert.equal(request.headers.authorization, "Bearer test-token");
  });
});

test("station map includes the Stage 2 open-trip snapshot", function () {
  const dashboard = path.join(__dirname, "..");
  const html = fs.readFileSync(path.join(dashboard, "public", "index.html"), "utf8");
  const app = fs.readFileSync(path.join(dashboard, "public", "app.js"), "utf8");
  assert.match(html, /id="active-trips"/);
  assert.match(html, /data-i18n="activeTripsNote"/);
  assert.match(app, /Array\.isArray\(payload\.active_trips\)/);
  assert.match(app, /snapshot\.active_trips/);
  assert.match(app, /Open trips reflect Stage 2 MQTT events received so far/);
  assert.match(app, /As viagens abertas refletem os eventos MQTT da Fase 2/);
});

test("analytics and map refresh every 2 seconds; profiles every 30 seconds", function () {
  assert.equal(core.pollIntervalMs("analytics"), 2000);
  assert.equal(core.pollIntervalMs("map"), 2000);
  assert.equal(core.pollIntervalMs("profiles"), 30000);
  assert.throws(function () { core.pollIntervalMs("publisher"); });
  const app = fs.readFileSync(path.join(__dirname, "..", "public", "app.js"), "utf8");
  assert.match(app, /Core\.pollIntervalMs\(state\.page\)/);
});

test("dashboard follows the latest replay session by default", function () {
  const dashboard = path.join(__dirname, "..");
  const html = fs.readFileSync(path.join(dashboard, "public", "index.html"), "utf8");
  const app = fs.readFileSync(path.join(dashboard, "public", "app.js"), "utf8");
  assert.equal(core.LATEST_SESSION, "latest");
  assert.match(html, /<select id="replay-session"><option value="latest">/);
  assert.match(app, /replaySession: Core\.LATEST_SESSION/);
  assert.match(app, /state\.resolvedSession = result\.data\.replay_session_id/);
});

test("browser and dashboard flows only read data and cannot control the publisher", function () {
  const dashboard = path.join(__dirname, "..");
  const app = fs.readFileSync(path.join(dashboard, "public", "app.js"), "utf8");
  const flows = JSON.parse(fs.readFileSync(path.join(dashboard, "flows.json"), "utf8"));
  const fetchCalls = Array.from(app.matchAll(/\bfetch\(/g));
  assert.equal(fetchCalls.length, 1);
  assert.doesNotMatch(app, /\bmethod\s*:/);
  assert.doesNotMatch(app, /new WebSocket|new EventSource|mqtts?:\/\/|wss?:\/\//);
  const endpoints = flows.filter(function (node) { return node.type === "http in"; });
  assert.ok(endpoints.length > 0);
  endpoints.forEach(function (node) {
    assert.equal(node.method, "get", node.url);
    assert.doesNotMatch(node.url, /publish|replay/i);
  });
  assert.ok(!flows.some(function (node) { return /^mqtt/.test(node.type); }));
  const proxy = flows.find(function (node) { return node.id === "bikes-api-proxy"; });
  const forward = new Function("msg", "global", proxy.func);
  const [request, , notFound] = forward(
    { req: { path: "/api/analytics", url: "/api/analytics?start=a&end=b" } },
    { get: function () { return "test-token"; } }
  );
  assert.equal(request.method, "GET");
  const [, , rejected] = forward(
    { req: { path: "/api/replay/start", url: "/api/replay/start" } },
    { get: function () { return "test-token"; } }
  );
  assert.equal(notFound, null);
  assert.equal(rejected.statusCode, 404);
});

test("station map exposes rendered freshness and inventory diagnostics", function () {
  const dashboard = path.join(__dirname, "..");
  const html = fs.readFileSync(path.join(dashboard, "public", "index.html"), "utf8");
  const app = fs.readFileSync(path.join(dashboard, "public", "app.js"), "utf8");
  assert.match(html, /id="station-diagnostics-summary"/);
  assert.match(html, /id="station-diagnostics"/);
  assert.match(html, /data-i18n="freshnessColumn"/);
  assert.match(html, /data-i18n="inventoryCheckColumn"/);
  assert.match(app, /renderStationDiagnostics\(snapshot\.stations\)/);
  assert.match(app, /status\.stale_policy_seconds/);
  assert.match(app, /Core\.inventoryCheck\(station\)/);
});
