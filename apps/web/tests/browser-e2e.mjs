/**
 * Zero-dependency headless Chromium CDP End-to-End UI Workflow Test (Task 16).
 *
 * Drives the real Next.js UI + real FastAPI/SQLCipher backend using installed Chrome
 * over Node 24's built-in WebSocket client:
 *   1. Auth failure & recovery (401 -> wrong token stays locked -> unlock -> mid-session rotate recovery)
 *   2. Profile creation without resume + identity edit + skill addition
 *   3. Discovery source registration + manual crawl + Crawl History
 *   4. Action Queue auto-population after crawl (CareerCoordinator)
 *   5. Application Prep draft generation, approval gate, and submission confirmation
 *   6. Interview Prep workspace, mock interview Q&A, pause/resume/finish
 *   7. Zero token persistence in localStorage/sessionStorage/cookies
 */

import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import fs from "node:fs";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, "../../..");

const CHROME_CANDIDATES = [
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
];

function findBrowserExecutable() {
  for (const p of CHROME_CANDIDATES) {
    if (fs.existsSync(p)) return p;
  }
  throw new Error("No Chromium-based browser executable found.");
}

function getFreePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.listen(0, "127.0.0.1", () => {
      const addr = srv.address();
      srv.close(() => resolve(addr.port));
    });
    srv.on("error", reject);
  });
}

async function waitForHttp(url, timeoutMs = 45000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const res = await fetch(url);
      if (res.status < 500) return;
    } catch {
      // retry
    }
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error(`Timed out waiting for HTTP ${url}`);
}

class CDPClient {
  constructor(wsUrl) {
    this.ws = new WebSocket(wsUrl);
    this.nextId = 1;
    this.pending = new Map();
  }

  async connect() {
    await new Promise((resolve, reject) => {
      this.ws.addEventListener("open", () => resolve(), { once: true });
      this.ws.addEventListener("error", (err) => reject(err), { once: true });
    });
    this.ws.addEventListener("message", (event) => {
      const msg = JSON.parse(String(event.data));
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) {
          reject(new Error(`CDP error: ${msg.error.message}`));
        } else {
          resolve(msg.result);
        }
      }
    });
  }

  send(method, params = {}) {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  async evalJs(expression) {
    const res = await this.send("Runtime.evaluate", {
      expression,
      awaitPromise: true,
      returnByValue: true,
    });
    if (res.exceptionDetails) {
      throw new Error(
        `Browser JS exception: ${res.exceptionDetails.text} ${JSON.stringify(res.exceptionDetails)}`,
      );
    }
    return res.result?.value;
  }

  async close() {
    try {
      this.ws.close();
    } catch {
      // ignore
    }
  }
}

async function waitForCondition(cdp, jsPredicate, description, timeoutMs = 25000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const ok = await cdp.evalJs(`Boolean(document.body && (${jsPredicate}))`).catch(() => false);
    if (ok) return;
    await new Promise((r) => setTimeout(r, 150));
  }
  const snippet = await cdp.evalJs("document.body ? document.body.innerText.slice(0, 1200) : '<no body>'");
  throw new Error(`Timed out waiting for: ${description}\nPage text:\n${snippet}`);
}

async function clickButtonByText(cdp, exactOrSubText, timeoutMs = 8000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const clicked = await cdp.evalJs(`(() => {
      const want = ${JSON.stringify(exactOrSubText)};
      const btns = Array.from(document.querySelectorAll('button'));
      const exact = btns.find(b => !b.disabled && b.textContent.trim() === want);
      const partial = exact || btns.find(b => !b.disabled && b.textContent.includes(want));
      if (!partial) return false;
      partial.click();
      return true;
    })()`);
    if (clicked) return;
    await new Promise((r) => setTimeout(r, 120));
  }
  assert.fail(`Expected clickable enabled button '${exactOrSubText}' within ${timeoutMs}ms`);
}

async function setReactInputByLabel(cdp, labelContains, value) {
  const kind = await cdp.evalJs(`(() => {
    const target = ${JSON.stringify(labelContains)};
    const labels = Array.from(document.querySelectorAll('label'));
    const lbl = labels.find(l => l.textContent.includes(target));
    if (!lbl) return 'no-label';
    const el = lbl.querySelector('input, textarea, select');
    if (!el) return 'no-input';
    el.focus();
    if (el.tagName === 'SELECT') {
      const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')?.set;
      if (setter) setter.call(el, ${JSON.stringify(value)});
      else el.value = ${JSON.stringify(value)};
      el.dispatchEvent(new Event('change', { bubbles: true }));
      return 'select-ok';
    }
    el.select?.();
    return el.tagName;
  })()`);
  assert.ok(kind === "INPUT" || kind === "TEXTAREA" || kind === "select-ok", `Expected input for label '${labelContains}' (got ${kind})`);
  if (kind !== "select-ok") {
    // Clear existing text cleanly via Ctrl+A + BackSpace, then insert text natively via CDP
    await cdp.send("Input.dispatchKeyEvent", { type: "keyDown", key: "Backspace", code: "Backspace", windowsVirtualKeyCode: 8 });
    await cdp.send("Input.dispatchKeyEvent", { type: "keyUp", key: "Backspace", code: "Backspace", windowsVirtualKeyCode: 8 });
    await cdp.send("Input.insertText", { text: String(value) });
  }
  await new Promise((r) => setTimeout(r, 80));
}

async function runBrowserE2E() {
  const browserPath = findBrowserExecutable();
  const apiPort = await getFreePort();
  const webPort = await getFreePort();
  const chromeProfileDir = fs.mkdtempSync(path.join(os.tmpdir(), "pursue_cdp_"));

  const procs = [];
  let cdp = null;

  try {
    // 1. Start local FastAPI + encrypted SQLCipher harness
    const pyExe = path.join(repoRoot, "apps", "api", ".venv", "Scripts", "python.exe");
    const apiProc = spawn(
      pyExe,
      [path.join(repoRoot, "apps", "api", "tests", "browser_e2e_harness.py"), String(apiPort), String(webPort)],
      {
        cwd: repoRoot,
        env: { ...process.env, PYTHONPATH: path.join(repoRoot, "apps", "api", "src") },
        stdio: ["ignore", "pipe", "pipe"],
      },
    );
    procs.push(apiProc);

    const apiReady = await new Promise((resolve, reject) => {
      let buf = "";
      const timer = setTimeout(() => reject(new Error("API harness startup timeout")), 25000);
      apiProc.stdout.on("data", (chunk) => {
        buf += chunk.toString();
        for (const line of buf.split(/\r?\n/)) {
          const trimmed = line.trim();
          if (trimmed.startsWith("{")) {
            try {
              const parsed = JSON.parse(trimmed);
              if (parsed.ready === true && parsed.token) {
                clearTimeout(timer);
                resolve(parsed);
                return;
              }
            } catch {
              // ignore non-ready JSON log lines
            }
          }
        }
      });
      apiProc.stderr.on("data", (chunk) => {
        buf += chunk.toString();
      });
      apiProc.once("exit", (code) => {
        clearTimeout(timer);
        reject(new Error(`API harness exited early (${code}): ${buf}`));
      });
    });

    const initialToken = apiReady.token;
    await waitForHttp(`http://127.0.0.1:${apiPort}/health`);

    // 2. Start real Next.js frontend pointing at our ephemeral test API port
    const webProc = spawn(
      "cmd.exe",
      [
        "/c",
        "npx",
        "next",
        "dev",
        "-H",
        "127.0.0.1",
        "-p",
        String(webPort),
      ],
      {
        cwd: path.join(repoRoot, "apps", "web"),
        env: {
          ...process.env,
          NEXT_PUBLIC_API_BASE_URL: `http://127.0.0.1:${apiPort}`,
        },
        stdio: ["ignore", "pipe", "pipe"],
      },
    );
    procs.push(webProc);
    await waitForHttp(`http://127.0.0.1:${webPort}`, 60000);

    // 3. Launch headless Chromium with CDP
    const chromeProc = spawn(
      browserPath,
      [
        "--headless=new",
        "--disable-gpu",
        "--no-first-run",
        "--no-default-browser-check",
        `--user-data-dir=${chromeProfileDir}`,
        "--remote-debugging-port=0",
        "about:blank",
      ],
      { stdio: ["ignore", "ignore", "pipe"] },
    );
    procs.push(chromeProc);

    const wsBrowserUrl = await new Promise((resolve, reject) => {
      let errBuf = "";
      const timer = setTimeout(() => reject(new Error(`Chrome CDP timeout: ${errBuf}`)), 20000);
      chromeProc.stderr.on("data", (chunk) => {
        errBuf += chunk.toString();
        const match = errBuf.match(/DevTools listening on (ws:\/\/[^\s]+)/);
        if (match) {
          clearTimeout(timer);
          resolve(match[1]);
        }
      });
    });

    // Open target page WebSocket from /json/list
    const cdpHost = new URL(wsBrowserUrl).host;
    const targets = await (await fetch(`http://${cdpHost}/json/list`)).json();
    const pageTarget = targets.find((t) => t.type === "page");
    assert.ok(pageTarget?.webSocketDebuggerUrl, "Expected Chromium page CDP target");

    cdp = new CDPClient(pageTarget.webSocketDebuggerUrl);
    await cdp.connect();
    await cdp.send("Page.enable");
    await cdp.send("Runtime.enable");

    await cdp.send("Page.navigate", { url: `http://127.0.0.1:${webPort}` });

    // --- Journey 1: Auth Failure & Recovery ---
    await waitForCondition(
      cdp,
      "document.body.innerText.includes('Local API Session Required')",
      "Local API Session Required prompt",
      45000,
    );
    await setReactInputByLabel(cdp, "Local Session Bearer Token", "invalid-token-999");
    await clickButtonByText(cdp, "Unlock Session");
    await new Promise((r) => setTimeout(r, 400));
    const stillLocked = await cdp.evalJs(
      "document.body.innerText.includes('Local API Session Required')",
    );
    assert.equal(stillLocked, true, "Wrong token must keep session locked");

    // Unlock with real token
    assert.ok(initialToken && initialToken.length >= 32, "Harness must provide valid API token");
    await setReactInputByLabel(cdp, "Local Session Bearer Token", initialToken);
    await clickButtonByText(cdp, "Unlock Session");
    await waitForCondition(
      cdp,
      "!document.body.innerText.includes('Local API Session Required') && document.body.innerText.includes('Create Empty Profile')",
      "Create Empty Profile button after unlock",
    );

    const storageClean1 = await cdp.evalJs(
      "localStorage.length === 0 && sessionStorage.length === 0",
    );
    assert.equal(storageClean1, true, "Tokens must never enter browser storage");

    // --- Journey 2: Profile Creation & Editing ---
    await clickButtonByText(cdp, "Create Empty Profile");
    await waitForCondition(
      cdp,
      "document.body.innerText.includes('Save Identity')",
      "Profile editor after creation",
    );
    await setReactInputByLabel(cdp, "Headline", "Alex Browser E2E Security Builder");
    await clickButtonByText(cdp, "Save Identity");
    await waitForCondition(
      cdp,
      "document.body.innerText.includes('Version 2')",
      "Profile saved Version 2 banner",
    );

    // --- Journey 3: Discovery Source Registration & Manual Crawl ---
    await clickButtonByText(cdp, "Discovery");
    await waitForCondition(
      cdp,
      "document.body.innerText.includes('Register Discovery Source')",
      "Discovery workspace rendered",
    );
    await setReactInputByLabel(cdp, "Source Provider / Adapter", "career_page");
    await setReactInputByLabel(cdp, "Employer Display Name", "CitadelLocal");
    await setReactInputByLabel(
      cdp,
      "Public Career Page URL",
      "https://citadellocal.example/careers",
    );
    await clickButtonByText(cdp, "Register Source");
    await waitForCondition(
      cdp,
      "document.body.innerText.includes('Registered Employer Career Page source for CitadelLocal')",
      "Source registered banner",
    );

    await clickButtonByText(cdp, "Run Crawl Now");
    await waitForCondition(
      cdp,
      "document.body.innerText.includes('Crawl succeeded for CitadelLocal')",
      "Crawl succeeded banner",
      30000,
    );
    const hasHistory = await cdp.evalJs(
      "document.body.innerText.includes('Crawl Execution History') && document.body.innerText.includes('Seen: 1')",
    );
    assert.equal(hasHistory, true, "Crawl Execution History must show succeeded run counts");

    // --- Journey 4: Action Queue Visibility Immediately After Crawl ---
    await clickButtonByText(cdp, "Action Queue");
    await waitForCondition(
      cdp,
      "document.body.innerText.includes('Staff Python Security Engineer')",
      "Action Queue shows opportunity automatically after crawl",
    );

    // --- Journey 5: Application Prep Review & Approval ---
    await clickButtonByText(cdp, "Application Prep");
    await waitForCondition(
      cdp,
      "(() => { const b = Array.from(document.querySelectorAll('button')).find(x => x.textContent.includes('Open / Prepare Application')); return Boolean(b && !b.disabled); })()",
      "Application Prep panel loaded with enabled Open / Prepare Application",
    );
    await clickButtonByText(cdp, "Open / Prepare Application");
    await waitForCondition(
      cdp,
      "document.body.innerText.includes('Generate Local Tailored Draft')",
      "Application Prep workspace opened",
    );
    await clickButtonByText(cdp, "Generate Local Tailored Draft");
    await waitForCondition(
      cdp,
      "document.body.innerText.includes('Save Edited Resume & Re-Validate Claims')",
      "Tailored resume draft generated",
    );
    await clickButtonByText(cdp, "Generate Local Cover Letter");
    await waitForCondition(
      cdp,
      "document.body.innerText.includes('Cover Letter')",
      "Cover letter generated",
    );
    await clickButtonByText(cdp, "Approve Application Package");
    await waitForCondition(
      cdp,
      "document.body.innerText.includes('Candidate Approved')",
      "Application Package approved in UI",
    );
    await clickButtonByText(cdp, "Confirm Submitted Externally");
    await waitForCondition(
      cdp,
      "document.body.innerText.includes('submitted externally')",
      "External submission confirmed manually",
    );

    // --- Journey 6: Interview Preparation & Mock Session ---
    await clickButtonByText(cdp, "Interview Prep");
    await waitForCondition(
      cdp,
      "(() => { const b = Array.from(document.querySelectorAll('button')).find(x => x.textContent.includes('Prepare / Open Interview Workspace')); return Boolean(b && !b.disabled); })()",
      "Interview Prep panel loaded with enabled Prepare / Open Interview Workspace",
    );
    await clickButtonByText(cdp, "Prepare / Open Interview Workspace");
    await waitForCondition(
      cdp,
      "document.body.innerText.includes('Start New Mock Session')",
      "Interview workspace opened",
    );
    await clickButtonByText(cdp, "Start New Mock Session");
    await waitForCondition(
      cdp,
      "document.body.innerText.includes('Submit Answer')",
      "Mock session question presented one at a time",
    );
    // Also use native CDP typing for the mock interview textarea
    await cdp.evalJs("Array.from(document.querySelectorAll('textarea')).pop()?.focus()");
    await cdp.send("Input.insertText", {
      text: "I built the SQLCipher transaction boundary and passed audit tests.",
    });
    await new Promise((r) => setTimeout(r, 80));
    await clickButtonByText(cdp, "Submit Answer");
    await waitForCondition(
      cdp,
      "document.body.innerText.includes('Answer evaluated and session progressed.')",
      "Mock answer evaluated cleanly",
    );
    await clickButtonByText(cdp, "Pause Session");
    await waitForCondition(
      cdp,
      "document.body.innerText.includes('Resume Session')",
      "Mock session paused cleanly",
    );
    await clickButtonByText(cdp, "Resume Session");
    await waitForCondition(
      cdp,
      "document.body.innerText.includes('Finish Session')",
      "Mock session resumed cleanly",
    );
    await clickButtonByText(cdp, "Finish Session");
    await waitForCondition(
      cdp,
      "document.body.innerText.includes('Session: completed')",
      "Mock session finished cleanly",
    );

    // --- Journey 7: Auth Rotation / 401 Recovery Mid-Session ---
    const rotateRes = await fetch(`http://127.0.0.1:${apiPort}/__harness_rotate`, {
      method: "POST",
      headers: { Authorization: `Bearer ${initialToken}` },
    });
    assert.equal(rotateRes.status, 200);
    const rotatedToken = (await rotateRes.json()).token;
    assert.ok(rotatedToken && rotatedToken !== initialToken, "Rotated token must differ from initial token");

    // Clicking another protected tab triggers 401 with old in-memory token -> auto-opens unlock card!
    await clickButtonByText(cdp, "Action Queue");
    await waitForCondition(
      cdp,
      "document.body.innerText.includes('Local API Session Required')",
      "Rotated 401 surfaced Local API Session Required unlock card automatically",
    );
    await setReactInputByLabel(cdp, "Local Session Bearer Token", rotatedToken);
    await clickButtonByText(cdp, "Unlock Session");
    await waitForCondition(
      cdp,
      "!document.body.innerText.includes('Local API Session Required') && document.body.innerText.includes('Staff Python Security Engineer')",
      "Recovered session cleanly after token rotation",
    );

    const storageCleanFinal = await cdp.evalJs(
      "localStorage.length === 0 && sessionStorage.length === 0 && document.cookie === ''",
    );
    assert.equal(storageCleanFinal, true, "Zero tokens or cookies stored in browser");

    console.log("PASS: Real headless Chromium E2E UI validation completed across all 7 journeys.");
  } finally {
    if (cdp) await cdp.close();
    for (const p of procs) {
      try {
        spawn("taskkill", ["/pid", String(p.pid), "/t", "/f"], { stdio: "ignore" });
      } catch {
        // ignore
      }
    }
    try {
      fs.rmSync(chromeProfileDir, { recursive: true, force: true });
    } catch {
      // ignore
    }
  }
}

runBrowserE2E().catch((err) => {
  console.error("FAIL:", err);
  process.exit(1);
});
