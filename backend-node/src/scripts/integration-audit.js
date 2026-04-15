#!/usr/bin/env node
import "dotenv/config";
import { spawn } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const backendRoot = path.resolve(__dirname, "../..");

const args = process.argv.slice(2);
const argMap = Object.fromEntries(
  args
    .filter((arg) => arg.startsWith("--") && arg.includes("="))
    .map((arg) => {
      const [k, v] = arg.split("=", 2);
      return [k, v];
    })
);

const defaultBaseUrl = `http://127.0.0.1:${process.env.PORT || 5001}`;
const baseUrl = (argMap["--base-url"] || process.env.AURA_AUDIT_BASE_URL || defaultBaseUrl).replace(/\/$/, "");
const timeoutMs = Number(argMap["--timeout-ms"] || process.env.AURA_AUDIT_TIMEOUT_MS || 15000);
const autoStart = !args.includes("--no-autostart") && String(process.env.AURA_AUDIT_AUTO_START || "1") !== "0";
const verbose = args.includes("--verbose");

const results = [];
const recentServerLogs = [];
let backendProc = null;

const rememberLog = (chunk) => {
  const lines = String(chunk || "")
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);

  for (const line of lines) {
    recentServerLogs.push(line);
    if (recentServerLogs.length > 30) recentServerLogs.shift();
    if (verbose) console.log(`[backend] ${line}`);
  }
};

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const parseJsonSafe = (raw) => {
  if (!raw) return null;
  try {
    return JSON.parse(raw);
  } catch {
    return null;
  }
};

const request = async (method, routePath, { body, token, timeout = timeoutMs } = {}) => {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout);
  try {
    const headers = {};
    let payload;
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
      payload = JSON.stringify(body);
    }
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }

    const response = await fetch(`${baseUrl}${routePath}`, {
      method,
      headers,
      body: payload,
      signal: controller.signal,
    });

    const text = await response.text();
    return {
      status: response.status,
      ok: response.ok,
      text,
      json: parseJsonSafe(text),
      headers: response.headers,
    };
  } finally {
    clearTimeout(timer);
  }
};

const ensure = (condition, message) => {
  if (!condition) throw new Error(message);
};

const runStep = async (name, fn, { fatal = false } = {}) => {
  const started = Date.now();
  try {
    const value = await fn();
    results.push({
      name,
      status: "PASS",
      elapsedMs: Date.now() - started,
      detail: "",
    });
    return value;
  } catch (err) {
    results.push({
      name,
      status: "FAIL",
      elapsedMs: Date.now() - started,
      detail: err?.message || String(err),
    });
    if (fatal) throw err;
    return null;
  }
};

const skipStep = (name, reason) => {
  results.push({
    name,
    status: "SKIP",
    elapsedMs: 0,
    detail: reason,
  });
};

const stopBackend = () => {
  if (backendProc && !backendProc.killed) {
    backendProc.kill();
  }
};

process.on("exit", stopBackend);
process.on("SIGINT", () => {
  stopBackend();
  process.exit(1);
});
process.on("SIGTERM", () => {
  stopBackend();
  process.exit(1);
});

const waitForHealthy = async (maxWaitMs = 30000) => {
  const deadline = Date.now() + maxWaitMs;
  while (Date.now() < deadline) {
    try {
      const res = await request("GET", "/health", { timeout: 3500 });
      if (res.status === 200 && res.json?.status === "ok") {
        return true;
      }
    } catch {
      // keep polling
    }
    await sleep(800);
  }
  return false;
};

const ensureBackendReady = async () => {
  if (await waitForHealthy(3500)) return;

  if (!autoStart) {
    throw new Error(`Backend is not reachable at ${baseUrl}. Start backend-node or remove --no-autostart.`);
  }

  try {
    backendProc = spawn(process.execPath, ["server.js"], {
      cwd: backendRoot,
      env: process.env,
      stdio: ["ignore", "pipe", "pipe"],
    });
  } catch (err) {
    throw new Error(
      `Auto-start failed (${err.message}). Start backend-node manually and rerun with --no-autostart.`
    );
  }

  backendProc.stdout.on("data", rememberLog);
  backendProc.stderr.on("data", rememberLog);

  const ready = await waitForHealthy(35000);
  if (!ready) {
    throw new Error(`Timed out waiting for backend health at ${baseUrl} after auto-start.`);
  }
};

const printSummary = () => {
  const pass = results.filter((r) => r.status === "PASS").length;
  const fail = results.filter((r) => r.status === "FAIL").length;
  const skip = results.filter((r) => r.status === "SKIP").length;

  console.log("\nIntegration Audit Results");
  for (const row of results) {
    const timing = row.status === "SKIP" ? "" : ` (${row.elapsedMs} ms)`;
    const detail = row.detail ? ` - ${row.detail}` : "";
    console.log(`[${row.status}] ${row.name}${timing}${detail}`);
  }

  console.log(`\nSummary: ${pass} passed, ${fail} failed, ${skip} skipped.`);

  if (fail > 0 && recentServerLogs.length) {
    console.log("\nRecent backend logs:");
    for (const line of recentServerLogs.slice(-12)) {
      console.log(`  ${line}`);
    }
  }

  process.exitCode = fail > 0 ? 1 : 0;
};

const main = async () => {
  await ensureBackendReady();

  const stamp = Date.now();
  const userEmail = `audit.user.${stamp}@example.com`;
  const guardianEmail = `audit.guardian.${stamp}@example.com`;
  const userPassword = `AuditPass!${Math.floor(Math.random() * 100000)}aA`;
  const guardianPassword = `GuardianPass!${Math.floor(Math.random() * 100000)}bB`;

  let userToken = "";
  let userId = "";
  let inviteToken = "";
  let worryId = "";
  let reportPath = "";

  await runStep("GET /health", async () => {
    const res = await request("GET", "/health");
    ensure(res.status === 200, `Expected 200, got ${res.status}`);
    ensure(res.json?.status === "ok", "Expected health payload status='ok'");
  }, { fatal: true });

  await runStep("POST /api/auth/register", async () => {
    const res = await request("POST", "/api/auth/register", {
      body: {
        fullName: "Audit Test User",
        email: userEmail,
        password: userPassword,
        authProvider: "email",
      },
    });
    ensure(res.status === 201, `Expected 201, got ${res.status}`);
    ensure(res.json?.success === true, "Register did not return success=true");
    ensure(res.json?.token, "Register response missing token");
    ensure(res.json?.profile?._id, "Register response missing profile._id");
    userToken = res.json.token;
    userId = String(res.json.profile._id);
  }, { fatal: true });

  await runStep("POST /api/auth/login", async () => {
    const res = await request("POST", "/api/auth/login", {
      body: { email: userEmail, password: userPassword },
    });
    ensure(res.status === 200, `Expected 200, got ${res.status}`);
    ensure(res.json?.success === true, "Login did not return success=true");
    ensure(res.json?.token, "Login response missing token");
    userToken = res.json.token;
  }, { fatal: true });

  await runStep("GET /api/auth/me", async () => {
    const res = await request("GET", "/api/auth/me", { token: userToken });
    ensure(res.status === 200, `Expected 200, got ${res.status}`);
    ensure(res.json?.success === true, "Profile endpoint did not return success=true");
    ensure(res.json?.profile?.email?.toLowerCase() === userEmail.toLowerCase(), "Profile email mismatch");
  }, { fatal: true });

  await runStep("POST /api/auth/guardian", async () => {
    const res = await request("POST", "/api/auth/guardian", {
      token: userToken,
      body: {
        fullName: "Audit Guardian",
        relationship: "Parent",
        email: guardianEmail,
        phone: "+15555550123",
        consentGiven: true,
      },
    });
    ensure(res.status === 201, `Expected 201, got ${res.status}`);
    ensure(res.json?.success === true, "Guardian save did not return success=true");
    inviteToken = String(res.json?.guardian?.inviteToken || "");
    ensure(inviteToken.length > 10, "Guardian invite token missing in response");
  }, { fatal: true });

  await runStep("POST /api/auth/invite/verify", async () => {
    const res = await request("POST", "/api/auth/invite/verify", {
      body: { token: inviteToken },
    });
    ensure(res.status === 200, `Expected 200, got ${res.status}`);
    ensure(res.json?.success === true, "Invite verify did not return success=true");
  }, { fatal: true });

  await runStep("POST /api/auth/invite/complete", async () => {
    const res = await request("POST", "/api/auth/invite/complete", {
      body: { token: inviteToken, password: guardianPassword },
    });
    ensure(res.status === 200, `Expected 200, got ${res.status}`);
    ensure(res.json?.success === true, "Invite complete did not return success=true");
    ensure(res.json?.token, "Invite complete response missing guardian token");
  }, { fatal: true });

  await runStep("POST /api/auth/login (guardian)", async () => {
    const res = await request("POST", "/api/auth/login", {
      body: { email: guardianEmail, password: guardianPassword },
    });
    ensure(res.status === 200, `Expected 200, got ${res.status}`);
    ensure(res.json?.success === true, "Guardian login did not return success=true");
  }, { fatal: true });

  await runStep("POST /api/state/init", async () => {
    const res = await request("POST", "/api/state/init", { body: { userId } });
    ensure(res.status === 200, `Expected 200, got ${res.status}`);
    ensure(res.json?.success === true, "State init did not return success=true");
  }, { fatal: true });

  await runStep("PATCH /api/state/:userId/intake", async () => {
    const res = await request("PATCH", `/api/state/${userId}/intake`, {
      body: { baselineArousalScore: 6 },
    });
    ensure(res.status === 200, `Expected 200, got ${res.status}`);
    ensure(res.json?.success === true, "State intake patch did not return success=true");
  });

  await runStep("POST /api/forge/extract", async () => {
    const res = await request("POST", "/api/forge/extract", {
      body: {
        userId,
        text: "I am worried about deadlines, my finances, and whether I will finish my project on time.",
      },
      timeout: Math.max(timeoutMs, 25000),
    });
    ensure(res.status === 200, `Expected 200, got ${res.status}`);
    ensure(res.json?.success === true, "Forge extract did not return success=true");
    const worries = res.json?.worries || [];
    ensure(Array.isArray(worries) && worries.length > 0, "Forge extract returned no worries");
    worryId = String(worries[0]?.uuid || worries[0]?.id || "");
    ensure(worryId, "Could not read worry id from forge response");
  }, { fatal: true });

  await runStep("POST /api/forge/vault", async () => {
    const res = await request("POST", "/api/forge/vault", {
      body: { userId, worryId },
    });
    ensure(res.status === 200, `Expected 200, got ${res.status}`);
    ensure(res.json?.success === true, "Forge vault did not return success=true");
  });

  await runStep("GET /api/forge/vault/:userId", async () => {
    const res = await request("GET", `/api/forge/vault/${userId}`);
    ensure(res.status === 200, `Expected 200, got ${res.status}`);
    ensure(res.json?.success === true, "Forge vault fetch did not return success=true");
  });

  await runStep("POST /api/forge/destroy", async () => {
    const res = await request("POST", "/api/forge/destroy", {
      body: { userId, worryId },
    });
    ensure(res.status === 200, `Expected 200, got ${res.status}`);
    ensure(res.json?.success === true, "Forge destroy did not return success=true");
  });

  await runStep("POST /api/clinical/vocal-stress", async () => {
    const res = await request("POST", "/api/clinical/vocal-stress", {
      body: {
        userId,
        emotion: "mild_anxiety",
        arousalScore: 6,
        taskContext: "Audit simulation",
      },
    });
    ensure(res.status === 200, `Expected 200, got ${res.status}`);
    ensure(res.json?.success === true, "Clinical vocal-stress did not return success=true");
  });

  await runStep("POST /api/clinical/guardian", async () => {
    const res = await request("POST", "/api/clinical/guardian", {
      body: {
        userId,
        name: "Observer Guardian",
        email: guardianEmail,
        relation: "Parent",
        alertPreference: "email",
      },
    });
    ensure(res.status === 200, `Expected 200, got ${res.status}`);
    ensure(res.json?.success === true, "Clinical guardian did not return success=true");
  });

  await runStep("POST /api/clinical/trigger-alert", async () => {
    const res = await request("POST", "/api/clinical/trigger-alert", {
      body: {
        userId,
        currentTask: "Complete audit checklist",
        selectedBlocker: "too_overwhelming",
        vocalArousalScore: 8,
        emotion: "high_anxiety",
        alertPreference: "email",
        guardianName: "Observer Guardian",
      },
      timeout: Math.max(timeoutMs, 25000),
    });
    ensure(res.status === 200, `Expected 200, got ${res.status}`);
    ensure(res.json?.success === true, "Clinical trigger-alert did not return success=true");
  });

  await runStep("GET /api/clinical/dashboard/:userId (authorized)", async () => {
    const res = await request("GET", `/api/clinical/dashboard/${userId}?days=7`, {
      token: userToken,
    });
    ensure(res.status === 200, `Expected 200, got ${res.status}`);
    ensure(res.json?.success === true, "Clinical dashboard did not return success=true");
    ensure(res.json?.charts && res.json?.stats, "Clinical dashboard missing charts/stats payload");
  });

  await runStep("GET /api/clinical/dashboard/:userId (no token)", async () => {
    const res = await request("GET", `/api/clinical/dashboard/${userId}?days=7`);
    ensure(res.status === 401, `Expected 401 without token, got ${res.status}`);
  });

  await runStep("POST /api/clinical/recovery-protocol", async () => {
    const res = await request("POST", "/api/clinical/recovery-protocol", {
      body: {
        userId,
        reportData: {
          status: "audit",
          notes: "integration test payload",
        },
      },
      timeout: Math.max(timeoutMs, 25000),
    });
    ensure(res.status === 200, `Expected 200, got ${res.status}`);
    ensure(res.json?.success === true, "Recovery protocol did not return success=true");
  });

  await runStep("POST /api/clinical/session-report", async () => {
    const res = await request("POST", "/api/clinical/session-report", {
      body: {
        userId,
        source: "manual",
        currentTask: "Complete audit checklist",
        selectedBlocker: "too_overwhelming",
        vocalArousalScore: 7,
        initialAnxietyQuery: "Feeling overloaded by pending tasks",
        sendToGuardian: false,
      },
      timeout: Math.max(timeoutMs, 25000),
    });
    ensure(res.status === 200, `Expected 200, got ${res.status}`);
    ensure(res.json?.success === true, "Session report did not return success=true");
    ensure(res.json?.downloadUrl, "Session report missing downloadUrl");
    const parsed = new URL(res.json.downloadUrl, baseUrl);
    reportPath = `${parsed.pathname}${parsed.search || ""}`;
  });

  if (reportPath) {
    await runStep("GET /api/clinical/session-report/:id/pdf", async () => {
      const res = await request("GET", reportPath, { timeout: Math.max(timeoutMs, 20000) });
      ensure(res.status === 200, `Expected 200, got ${res.status}`);
      const contentType = String(res.headers.get("content-type") || "").toLowerCase();
      ensure(contentType.includes("application/pdf"), `Expected PDF content-type, got "${contentType}"`);
    });
  } else {
    skipStep("GET /api/clinical/session-report/:id/pdf", "Skipped because reportPath was not created.");
  }

  await runStep("GET /api/admin/stats (non-admin token)", async () => {
    const res = await request("GET", "/api/admin/stats", { token: userToken });
    ensure(res.status === 403, `Expected 403 for non-admin, got ${res.status}`);
  });

  await runStep("DELETE /api/state/:userId", async () => {
    const res = await request("DELETE", `/api/state/${userId}`);
    ensure(res.status === 200, `Expected 200, got ${res.status}`);
    ensure(res.json?.success === true, "State wipe did not return success=true");
  });

  await runStep("DELETE /api/auth/account", async () => {
    const res = await request("DELETE", "/api/auth/account", { token: userToken });
    ensure(res.status === 200, `Expected 200, got ${res.status}`);
    ensure(res.json?.success === true, "Account delete did not return success=true");
  });
};

main()
  .catch((err) => {
    results.push({
      name: "Fatal",
      status: "FAIL",
      elapsedMs: 0,
      detail: err?.message || String(err),
    });
  })
  .finally(() => {
    stopBackend();
    printSummary();
  });
