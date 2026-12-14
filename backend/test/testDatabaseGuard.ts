import assert from "node:assert/strict";

/** Refuse DB-backed tests unless pointed at a local disposable test database. */
export function assertDisposableTestDatabase(): void {
  const rawUrl = process.env.DATABASE_URL;
  assert.ok(rawUrl, "DATABASE_URL must point to a disposable local test database");

  let parsed: URL;
  try {
    parsed = new URL(rawUrl);
  } catch {
    throw new Error("Refusing DB test: DATABASE_URL is not a valid URL");
  }

  const localHosts = new Set(["localhost", "127.0.0.1", "::1"]);
  const databaseName = decodeURIComponent(parsed.pathname.replace(/^\//, ""));
  if (!localHosts.has(parsed.hostname.toLowerCase()) || !/(test|disposable|m6)/i.test(databaseName)) {
    throw new Error(
      "Refusing DB test: use a local disposable PostgreSQL database whose name contains test, disposable, or m6"
    );
  }
}
