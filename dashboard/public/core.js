(function (root) {
  "use strict";

  function parseDateTime(value) {
    const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(value);
    if (!match) throw new Error("Enter a date and time.");
    const year = Number(match[1]);
    const month = Number(match[2]);
    const day = Number(match[3]);
    const hour = Number(match[4]);
    const minute = Number(match[5]);
    const date = new Date(0);
    date.setUTCFullYear(year, month - 1, day);
    date.setUTCHours(hour, minute, 0, 0);
    if (year < 1 || date.getUTCFullYear() !== year || date.getUTCMonth() !== month - 1
      || date.getUTCDate() !== day || hour > 23 || minute > 59) {
      throw new Error("Enter a valid calendar date and time.");
    }
    return String(year).padStart(4, "0") + "-" + String(month).padStart(2, "0")
      + "-" + String(day).padStart(2, "0") + "T" + String(hour).padStart(2, "0")
      + ":" + String(minute).padStart(2, "0") + ":00-04:00";
  }

  function formatTimestamp(value) {
    if (!value) return "—";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "—";
    const local = new Date(date.getTime() - 4 * 60 * 60 * 1000);
    return String(local.getUTCDate()).padStart(2, "0") + "/"
      + String(local.getUTCMonth() + 1).padStart(2, "0") + "/"
      + String(local.getUTCFullYear()).padStart(4, "0") + " "
      + String(local.getUTCHours()).padStart(2, "0") + ":"
      + String(local.getUTCMinutes()).padStart(2, "0");
  }

  function minimumEnd(value) {
    const time = Date.parse(parseDateTime(value)) - 4 * 60 * 60 * 1000 + 60 * 1000;
    const result = new Date(time).toISOString();
    if (!/^\d{4}-/.test(result)) throw new Error("End time is outside the supported range.");
    return result.slice(0, 16);
  }

  function formatBucket(value, bucket) {
    if (bucket === "hour") {
      if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}[+-]\d{2}:\d{2}$/.test(value)) {
        return formatTimestamp(value);
      }
      if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value)) {
        return formatTimestamp(value + ":00-04:00");
      }
      return "—";
    }
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return "—";
    return formatTimestamp(value + "T00:00:00-04:00");
  }

  function inventoryCheck(station) {
    const status = station && station.status;
    const capacity = station && station.capacity;
    const counts = status && [
      status.num_bikes_available,
      status.num_bikes_disabled,
      status.num_docks_available,
      status.num_docks_disabled
    ];
    if (!Number.isInteger(capacity) || capacity < 0
      || !counts || counts.some(function (value) {
        return !Number.isInteger(value) || value < 0;
      })) {
      return { state: "unknown", inventoryTotal: null };
    }
    const inventoryTotal = counts.reduce(function (total, value) { return total + value; }, 0);
    return {
      state: inventoryTotal === capacity ? "matches" : "differs",
      inventoryTotal: inventoryTotal
    };
  }

  function latestClusterSummary(profiles) {
    if (!profiles.length) return { date: null, clusters: [] };
    const date = profiles.reduce(function (latest, profile) {
      return profile.window_start > latest ? profile.window_start : latest;
    }, profiles[0].window_start);
    const groups = new Map();
    profiles.filter(function (profile) { return profile.window_start === date; })
      .forEach(function (profile) {
        if (!groups.has(profile.cluster_id)) groups.set(profile.cluster_id, []);
        groups.get(profile.cluster_id).push(profile);
      });
    const keys = ["trips_per_capacity", "net_arrivals", "mean_duration_seconds",
      "casual_share", "electric_share", "mean_occupancy", "empty_report_share",
      "full_report_share"];
    const clusters = Array.from(groups, function (entry) {
      const averages = {};
      keys.forEach(function (key) {
        const values = entry[1].map(function (profile) { return profile.features[key]; })
          .filter(function (value) { return typeof value === "number" && Number.isFinite(value); });
        averages[key] = values.length
          ? values.reduce(function (sum, value) { return sum + value; }, 0) / values.length
          : null;
      });
      return { cluster_id: entry[0], stations: entry[1].length, averages: averages };
    }).sort(function (left, right) { return left.cluster_id - right.cluster_id; });
    return { date: date, clusters: clusters };
  }

  // Read-only refresh cadence; matches the publisher's default 2-second batch rhythm.
  const POLL_INTERVALS_MS = { analytics: 2000, map: 2000, profiles: 30000 };

  function pollIntervalMs(page) {
    if (!Object.prototype.hasOwnProperty.call(POLL_INTERVALS_MS, page)) {
      throw new Error("Unknown dashboard page.");
    }
    return POLL_INTERVALS_MS[page];
  }

  const api = {
    parseDateTime: parseDateTime,
    minimumEnd: minimumEnd,
    formatTimestamp: formatTimestamp,
    formatBucket: formatBucket,
    inventoryCheck: inventoryCheck,
    latestClusterSummary: latestClusterSummary,
    pollIntervalMs: pollIntervalMs,
    // Server-resolved selector that follows the most recently created replay session.
    LATEST_SESSION: "latest"
  };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  if (root) root.BikeDashboardCore = api;
}(typeof window !== "undefined" ? window : globalThis));
