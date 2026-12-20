"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const VERSION_RE = /^[A-Za-z0-9._+\- ]{1,40}$/;
  const MIN_WAIT_MS = 9000; // the server drops answers sent sooner than 8 s after the challenge
  const RESTING = "The survey is resting, please try again later.";
  const SOLVE_TIMEOUT_MS = 45000; // a worker that cannot start never answers: fail instead of hanging
  const SETUP = { // payload field -> [link parameter, short name for the "detected" list]
    install_tier: ["tier", "install"], music_generation: ["music", "generated music"],
    cpu_cores: ["cores", "CPU cores"], gpu: ["gpu", "Acceleration"], ram: ["ram", "RAM"], runs_on: ["runs", "runs on"],
  };
  const params = new URLSearchParams(location.search);
  const fromApp = params.get("src") === "app";
  const appVersion = VERSION_RE.test(params.get("v") || "") ? params.get("v") : null;
  const appInterface = ["gui", "cli"].includes(params.get("ui")) ? params.get("ui") : null;
  const detected = fromApp && appInterface !== null;

  // Which value a setup field may hold is the list the server rendered as radios; anything else is "unknown".
  function setupOptions(field) {
    return [...document.querySelectorAll(`input[name="setup-${field}"]`)].map((el) => el.value);
  }
  function appSetupValue(field) {
    const value = params.get(SETUP[field][0]);
    return setupOptions(field).includes(value) ? value : "unknown";
  }
  function setupValue(field) {
    return detected ? appSetupValue(field) : chosen(`setup-${field}`) || "unknown";
  }

  // A failure with a short code naming the stage; the code never carries data.
  class Failure extends Error {
    constructor(code, cause) { super(code); this.code = code; this.cause_name = cause ? cause.name : ""; }
  }

  let challengeFetchedAt = 0;
  let solving = null;
  let widget = null;

  function show(id) {
    document.querySelectorAll("[data-step]").forEach((el) => { el.hidden = el.id !== id; });
    const heading = $(id).querySelector("h2, legend, p");
    if (heading) { heading.setAttribute("tabindex", "-1"); heading.focus({ preventScroll: false }); }
  }

  function chosen(name) {
    const el = document.querySelector(`input[name="${name}"]:checked`);
    return el ? el.value : null;
  }

  function currentInterface() { return detected ? appInterface : chosen("interface"); }

  function currentVersion() {
    if (detected && appVersion) return appVersion;
    if ($("version-unknown").checked) return null;
    return $("version").value.trim() || null;
  }

  function buildPayload() {
    return {
      source: detected ? "app" : "readme",
      version: currentVersion(),
      interface: currentInterface(),
      uses_other_interface: $("other-interface").checked,
      uses_scheduler: chosen("scheduler"),
      ...Object.fromEntries(Object.keys(SETUP).map((field) => [field, setupValue(field)])),
      features: [...document.querySelectorAll('input[name="features"]:checked')].map((el) => el.value),
      liked_most: $("liked_most").value.trim(),
      missed_most: $("missed_most").value.trim(),
      hurdles: $("hurdles").value.trim(),
      other: $("other").value.trim(),
      website: $("website").value,
    };
  }

  function problem(p) {
    if (!p.interface) return "Please say whether you mostly use the web UI or the command line.";
    if (!p.uses_scheduler) return "Please answer the scheduler question.";
    if (p.version !== null && !VERSION_RE.test(p.version)) return "The version can only hold letters, digits and . _ + -";
    return "";
  }

  function otherLabel() {
    const mine = currentInterface();
    const text = mine === "gui" ? "I also use the CLI" : mine === "cli" ? "I also use the web UI"
      : "I also use the other one (CLI or web UI)";
    $("other-interface-label").textContent = text;
  }

  function setupDetected() {
    if (!detected) return;
    $("detected").hidden = false;
    $("detected-version").textContent = appVersion || "unknown";
    $("detected-interface").textContent = appInterface === "gui" ? "web UI" : "command line";
    $("version-group").hidden = true;
    $("interface-group").hidden = true;
    $("setup-group").hidden = true;
    const list = $("detected-setup");
    for (const [field, [, name]] of Object.entries(SETUP)) {
      const value = appSetupValue(field);
      const radio = document.querySelector(`input[name="setup-${field}"][value="${value}"]`);
      const item = document.createElement("li");
      item.textContent = `${name}: ${radio ? radio.parentElement.textContent.trim() : "I don't know"}`;
      list.appendChild(item);
    }
  }

  function reset() {
    $("step-questions").reset();
    solving = null;
    show("step-stopped");
  }

  async function fetchChallenge() {
    let res;
    try {
      res = await fetch("/api/challenge", { credentials: "omit", cache: "no-store" });
    } catch (error) {
      throw new Failure("net", error);
    }
    if (!res.ok) throw new Failure("challenge");
    challengeFetchedAt = Date.now();
    try { return await res.json(); } catch (error) { throw new Failure("challenge", error); }
  }

  async function mountWidget() {
    if (!window.customElements || !customElements.get("altcha-widget")) throw new Failure("solve");
    const el = document.createElement("altcha-widget");
    el.setAttribute("display", "invisible");
    el.setAttribute("auto", "off");
    document.body.appendChild(el);
    for (let i = 0; i < 100 && typeof el.configure !== "function"; i++) {
      await new Promise((resolve) => setTimeout(resolve, 50)); // methods appear once it has mounted
    }
    if (typeof el.configure !== "function") throw new Failure("solve");
    return el;
  }

  // The widget's verify() can wait forever when its worker cannot start: race it with its own
  // error state and a deadline, so that case is a "solve" failure and not a hang.
  function verified(el) {
    let stop;
    const failing = new Promise((_, reject) => {
      stop = setTimeout(() => reject(new Failure("solve", { name: "Timeout" })), SOLVE_TIMEOUT_MS);
      el.addEventListener("statechange", (event) => {
        if (event.detail && event.detail.state === "error") reject(new Failure("solve", { name: "WidgetError" }));
      });
    });
    return Promise.race([el.verify(), failing]).finally(() => clearTimeout(stop));
  }

  async function solve() {
    const challenge = await fetchChallenge();
    let result;
    try {
      if (!widget) widget = await mountWidget();
      widget.configure({ challenge, humanInteractionSignature: false, hideFooter: true, minDuration: 0 });
      result = await verified(widget);
    } catch (error) {
      throw error instanceof Failure ? error : new Failure("solve", error);
    }
    if (!result || !result.payload) throw new Failure("solve");
    return result.payload;
  }

  function startSolving() { solving = solve(); solving.catch(() => {}); }

  function toRecap(event) {
    event.preventDefault();
    const payload = buildPayload();
    const message = problem(payload);
    $("form-error").hidden = !message;
    $("form-error").textContent = message;
    if (message) return;
    $("payload").textContent = JSON.stringify(payload, null, 2);
    $("destination").textContent = `${location.origin}/api/responses`;
    $("send-error").hidden = true;
    if (!solving) startSolving();
    show("step-recap");
  }

  async function post(payload, proof) {
    const wait = MIN_WAIT_MS - (Date.now() - challengeFetchedAt);
    if (wait > 0) await new Promise((resolve) => setTimeout(resolve, wait));
    try {
      return await fetch("/api/responses", {
        method: "POST", credentials: "omit", cache: "no-store",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...payload, altcha: proof }),
      });
    } catch (error) {
      throw new Failure("net", error);
    }
  }

  async function attempt(payload) {
    let res = await post(payload, await solving);
    if (res.status === 400) { // expired or replayed proof: one fresh try
      solving = solve();
      res = await post(payload, await solving);
    }
    return res;
  }

  function codeFor(status) {
    if ([400, 413, 422, 429].includes(status)) return String(status);
    return status >= 500 ? "5xx" : String(status);
  }

  function message(code) {
    if (code === "429") return `${RESTING} (code 429)`;
    return `Something went wrong sending your answers (code ${code}). Nothing was stored.`;
  }

  function sendFailed(code, failure) {
    // The name of the error (TypeError, NotSupportedError...) can help; its message is never logged.
    const name = failure && failure.cause_name && ["solve", "net"].includes(code) ? ` ${failure.cause_name}` : "";
    console.warn(`survey: send failed, code ${code}${name}`);
    $("send-error").textContent = message(code);
    $("send-error").hidden = false;
    $("send").disabled = false;
    $("back").disabled = false;
    solving = null;
    startSolving();
  }

  async function send() {
    $("send").disabled = true;
    $("back").disabled = true;
    $("send-error").hidden = true;
    try {
      const res = await attempt(buildPayload());
      if (res.ok) { $("step-questions").reset(); show("step-thanks"); return; }
      sendFailed(codeFor(res.status));
    } catch (error) {
      sendFailed(error instanceof Failure ? error.code : "net", error instanceof Failure ? error : null);
    }
  }

  setupDetected();
  otherLabel();
  document.querySelectorAll('input[name="interface"]').forEach((el) => el.addEventListener("change", otherLabel));
  $("version-unknown").addEventListener("change", (e) => { $("version").disabled = e.target.checked; });
  $("start").addEventListener("click", () => { if (!solving) startSolving(); show("step-questions"); });
  $("step-questions").addEventListener("submit", toRecap);
  $("back").addEventListener("click", () => show("step-questions"));
  $("send").addEventListener("click", send);
  document.querySelectorAll("[data-stop]").forEach((el) => el.addEventListener("click", reset));
})();
