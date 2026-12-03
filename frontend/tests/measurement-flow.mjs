// Run after npm run build: node tests/measurement-flow.mjs <Chromium executable>
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { readFile, mkdtemp, rm } from "node:fs/promises";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { basename, join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";

const chrome = process.argv[2];
assert(chrome, "Pass the Chromium executable");
const speech = "혈압 126에 79 mmHg, 2025년 1월 1일 오전 9시 한국 시간에 쟀어요.";
const upstreamPort = process.env.FITIF_TEST_BACKEND_PORT;
const proposal = {name: "record_blood_pressure", arguments: {
  systolic: 126, diastolic: 79, unit: "mmHg", measured_at: "2025-01-01T09:00:00+09:00",
}};
const empty = {count: 0, missing: 0, average: null, min: null, max: null, latest: null, trend: "insufficient", delta: null};
const summary = {series: {blood_pressure: {unit: "mmHg", status: "missing",
  windows: {"7": {count: 0, fields: {systolic_mm_hg: empty}}, "30": {count: 0, fields: {systolic_mm_hg: empty}}}}}};
const rows = [];
const calls = [];
let committed = false;
let reviewSaved = false;
const server = createServer(async (req, res) => {
  function json(code, data) {
    res.writeHead(code, {"Content-Type": "application/json; charset=utf-8"});
    res.end(JSON.stringify(data));
  }
  const {pathname} = new URL(req.url, "http://127.0.0.1");
  try {
    if (!pathname.startsWith("/api/")) {
      const file = pathname.startsWith("/assets/") ? "assets/" + basename(pathname) : "index.html";
      const bytes = await readFile(join("dist", file));
      const mime = file.endsWith(".js") ? "text/javascript" : file.endsWith(".css") ? "text/css"
        : file.endsWith(".png") ? "image/png" : "text/html";
      res.writeHead(200, {"Content-Type": mime + "; charset=utf-8"});
      res.end(bytes);
      return;
    }
    const buffers = [];
    for await (const chunk of req) buffers.push(chunk);
    if (!upstreamPort && pathname === "/api/documents/ocr") {
      assert.equal(req.headers.authorization, "Bearer synthetic-jwt");
      assert.equal(req.headers["content-type"], "image/png");
      assert(Buffer.concat(buffers).length > 0);
      return json(200, {blocks: ["질병분류기호 J101"],
        review_fields: {diagnoses: [{code: "J101"}], prescriptions: [], visit_date: "2025-01-02"}});
    }
    const data = buffers.length ? JSON.parse(Buffer.concat(buffers)) : null;
    calls.push({path: pathname, method: req.method, data});
    if (upstreamPort) {
      assert.match(upstreamPort, /^\d{1,5}$/);
      const query = new URL(req.url, "http://127.0.0.1").search;
      const upstream = await fetch("http://127.0.0.1:" + upstreamPort + pathname + query, {
        method: req.method, headers: {Authorization: req.headers.authorization ?? "",
          ...(data ? {"Content-Type": "application/json"} : {}),
          ...(req.headers.origin ? {Origin: req.headers.origin} : {}),
          ...(req.headers.cookie ? {Cookie: req.headers.cookie} : {})},
        body: data ? JSON.stringify(data) : undefined,
      });
      for (const cookie of upstream.headers.getSetCookie()) res.appendHeader("Set-Cookie", cookie);
      if (upstream.status === 204) { res.writeHead(204).end(); return; }
      const result = await upstream.json();
      if (upstream.ok && pathname === "/api/chat/measurements/confirm" && !committed) {
        committed = true;
        return json(503, {});
      }
      if (upstream.ok && pathname === "/api/chat" && data.messages.at(-1).content === "만료 제안") {
        result.tool_results[0].expires_at = "2025-01-01T00:00:00Z";
      }
      return json(upstream.status, result);
    }
    if (pathname === "/api/auth/refresh") return json(401, {});
    if (pathname === "/api/auth/logout") { res.writeHead(204).end(); return; }
    if (pathname === "/api/auth/login") {
      assert.equal(data.login_id, "fixture");
      return json(200, {access_token: "synthetic-jwt", token_type: "bearer"});
    }
    assert.equal(req.headers.authorization, "Bearer synthetic-jwt");
    if (pathname === "/api/auth/me") return json(200, {member_id: 101, login_id: "fixture", name: "합성"});
    if (pathname === "/api/documents/review/matches") {
      assert.equal(data.kind, "diagnosis");
      return json(200, [{id: 1, code: "J101", name: "합성 진단"}]);
    }
    if (pathname === "/api/documents/review") {
      assert.equal(data.confirmed, true);
      assert.equal(data.visit_date, "2025-01-02");
      assert.deepEqual(data.diagnosis_ids, [1]);
      reviewSaved = true;
      return json(201, {encounter_id: 7});
    }
    if (pathname === "/api/documents/review/history") {
      return json(200, {items: reviewSaved ? [{encounter_id: 7, visit_date: "2025-01-02"}] : [], has_more: false});
    }
    if (pathname === "/api/documents/review/history/7" && reviewSaved) {
      return json(200, {encounter_id: 7, visit_date: "2025-01-02", diagnoses: [{code: "J101", name: "합성 진단"}],
        prescriptions: [], blood_pressure: [], labs: []});
    }
    if (pathname === "/api/patient/measurements/summary") return json(200, summary);
    if (pathname === "/api/chat") {
      assert.equal(data.use_health_tools, true);
      const question = data.messages.at(-1).content;
      if (question === "기록과 의료 근거") return json(200, {answer: "합성 답변", evidence_status: "evidence_found",
        citations: [{title: "합성 근거", document_id: "s", ranges: [{page: 1, start: 0, end: 2}]}],
        missing_fields: [], tool_results: [{status: "ok", data: summary}]});
      assert([speech, "만료 제안"].includes(question), question);
      return json(200, {answer: "확인해 주세요.", evidence_status: "insufficient_evidence", citations: [], missing_fields: [],
        tool_results: [{status: "confirmation_required", token: "synthetic-confirmation", proposal,
          expires_at: new Date(Date.now() + (question === "만료 제안" ? -1000 : 120000)).toISOString()}]});
    }
    if (pathname === "/api/chat/measurements/confirm") {
      assert.deepEqual(data, {confirmed: true, token: "synthetic-confirmation", proposal});
      if (committed) return json(200, {reading_id: 1, replayed: true});
      committed = true;
      rows.push({reading_id: 1, systolic_mm_hg: 126, diastolic_mm_hg: 79,
        measured_at: proposal.arguments.measured_at, note: null});
      return json(503, {}); // The write committed but its original response was lost.
    }
    if (pathname.startsWith("/api/blood-pressure/readings")) {
      if (req.method === "GET") return json(200, {readings: rows});
      if (req.method === "POST") {
        assert.equal(data.systolic_mm_hg, 123);
        assert.match(data.measured_at, /Z$/);
        rows.push({reading_id: 2, ...data});
        return json(201, {});
      }
      const id = Number(pathname.split("/").at(-1));
      const index = rows.findIndex(item => item.reading_id === id);
      assert(index >= 0);
      if (req.method === "PUT") {
        rows[index] = {reading_id: id, ...data};
        return json(200, {});
      }
      assert.equal(req.method, "DELETE");
      rows.splice(index, 1);
      res.writeHead(204).end();
      return;
    }
    json(404, {});
  } catch (error) {
    console.error(error);
    json(500, {});
  }
});

const profile = await mkdtemp(join(tmpdir(), "fitif-ui-test-"));
await new Promise(resolve => server.listen(Number(process.env.FITIF_TEST_FRONTEND_PORT ?? 0), "127.0.0.1", resolve));
const origin = "http://127.0.0.1:" + server.address().port;
const browser = spawn(chrome, ["--headless=new", "--no-first-run", "--disable-background-networking",
  "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1", "--remote-debugging-port=0",
  "--user-data-dir=" + profile, "about:blank"], {stdio: "ignore"});
const browserExited = new Promise(resolve => browser.once("exit", resolve));
let ws;
async function wait(fn, message) {
  for (let i = 0; i < 120; i++) {
    const value = await fn();
    if (value) return value;
    await delay(100);
  }
  throw new Error(message);
}

try {
  const port = await wait(async () => {
    try { return (await readFile(join(profile, "DevToolsActivePort"), "utf8")).split(/\r?\n/)[0]; } catch { return null; }
  }, "Chromium debugging port was not created");
  const [page] = await fetch("http://127.0.0.1:" + port + "/json/list").then(r => r.json());
  ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { ws.addEventListener("open", resolve); ws.addEventListener("error", reject); });
  let id = 0;
  function cdp(method, params = {}) {
    const message = ++id;
    return new Promise((resolve, reject) => {
      function listener(event) {
        const data = JSON.parse(event.data);
        if (data.id !== message) return;
        ws.removeEventListener("message", listener);
        if (data.error) reject(new Error(data.error.message)); else resolve(data.result);
      }
      ws.addEventListener("message", listener);
      ws.send(JSON.stringify({id: message, method, params}));
    });
  }
  async function evaluate(fn, ...args) {
    const result = await cdp("Runtime.evaluate", {expression: "(" + fn + ")(..." + JSON.stringify(args) + ")",
      returnByValue: true, awaitPromise: true});
    assert(!result.exceptionDetails, JSON.stringify(result.exceptionDetails));
    return result.result.value;
  }
  const visible = text => wait(() => evaluate(t => document.body?.innerText.includes(t) ?? false, text), "Missing text: " + text);
  const button = label => evaluate(t => {
    const found = Array.from(document.querySelectorAll("button")).find(x => x.textContent.trim() === t);
    if (!found || found.disabled) throw new Error("Unavailable button: " + t);
    found.click();
  }, label);
  const input = (selector, value) => evaluate((s, v) => {
    const element = document.querySelector(s);
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(element), "value").set.call(element, v);
    element.dispatchEvent(new Event("input", {bubbles: true}));
  }, selector, value);
  const follow = path => evaluate(p => document.querySelector('a[href="' + p + '"]').click(), path);
  const loginVisible = () => wait(() => evaluate(() => Boolean(document.querySelector("#login-id"))),
    "Login form did not render");
  await cdp("Emulation.setDeviceMetricsOverride", {width: 390, height: 844, deviceScaleFactor: 1, mobile: true});
  await cdp("Page.navigate", {url: origin});
  await loginVisible();
  await input("#login-id", "fixture");
  await input("#login-password", upstreamPort ? "Synthetic!Fixture-2030" : "fixture-pass");
  await button("로그인");
  await visible("건강기록");
  if (!upstreamPort) {
    await follow("/records");
    await follow("/records/documents");
    await visible("의료문서 등록");
    await evaluate(() => {
      const field = document.querySelector("#medical-document-file");
      const pixel = atob("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLbtAAAAABJRU5ErkJggg==");
      const transfer = new DataTransfer();
      transfer.items.add(new File([Uint8Array.from(pixel, ch => ch.charCodeAt(0))], "synthetic.png", {type: "image/png"}));
      field.files = transfer.files;
      field.dispatchEvent(new Event("change", {bubbles: true}));
    });
    await button("문서 인식하기");
    await visible("합성 진단");
    assert(!reviewSaved);
    await evaluate(() => document.querySelector(".ocr-review__confirm input").click());
    await button("검수 완료 및 저장");
    await visible("검수한 항목을 저장했어요.");
    await follow("/records/documents/history");
    await visible("진료 기록 7");
    await follow("/records/documents/history/7");
    await visible("합성 진단");
  }
  if (upstreamPort) {
    await cdp("Page.reload");
    await visible("건강기록");
    await follow("/records");
    await visible("의료문서 등록");
    await follow("/records/documents");
    await visible("의료문서");
    await follow("/records");
    await follow("/records/stress");
    await visible("스트레스");
    await follow("/chat");
    await input("textarea", "스트레스 기록해 주세요");
    await button("질문 보내기");
    await visible("몇 점");
    await input("textarea", "3점이에요");
    await button("질문 보내기");
    await wait(() => evaluate(() => location.pathname === "/records/stress"), "Check-in navigation failed");
    assert(!(await evaluate(() => JSON.stringify(history.state))).includes('"value"'));
    assert(!calls.some(call => call.path === "/api/stress/today" && call.method === "PUT"));
  }
  await evaluate(transcript => {
    window.SpeechRecognition = class {
      start() { queueMicrotask(() => {
        this.onresult?.({results: [[{transcript}]]});
        this.onend?.();
      }); }
      abort() {}
    };
    Object.defineProperty(window, "speechSynthesis", {
      configurable: true, value: {cancel() {}, speak(utterance) { window.syntheticRead = utterance.text; }},
    });
    window.SpeechSynthesisUtterance = class { constructor(text) { this.text = text; } };
  }, speech);
  await follow("/chat");
  await visible("FITIF AI 건강 도우미");
  await evaluate(() => document.querySelector('input[type="checkbox"]').click());
  await input("textarea", "기록과 의료 근거");
  await button("질문 보내기");
  await visible("의료 근거 출처");
  await visible("내 측정 기록");
  await button("답변 읽어 주기");
  await wait(() => evaluate(() => window.syntheticRead === "합성 답변"), "TTS did not read the mock answer");

  async function voiceProposal() {
    await button("음성 입력 시작");
    await visible("음성 인식 문장 확인");
    assert.equal(await evaluate(() => document.querySelector("textarea").value), speech);
    assert(await evaluate(() => [...document.querySelectorAll("button")].find(b => b.textContent === "질문 보내기").disabled));
    await button("음성 인식 문장 확인");
    await button("질문 보내기");
    await visible("측정 기록 저장 확인");
    assert.equal(await evaluate(() => document.activeElement?.id), "care-confirm-title");
    await visible("126 / 79 mmHg");
    await visible(proposal.arguments.measured_at);
  }
  await voiceProposal();
  await button("제안 취소");
  assert(!calls.some(call => call.path.endsWith("/confirm")));
  await voiceProposal();
  await button("이 값으로 저장 확인");
  await visible("서버에 연결하거나 요청을 처리할 수 없습니다.");
  await button("이 값으로 저장 확인");
  await visible("중복 저장하지 않았습니다.");
  if (!upstreamPort) assert.equal(rows.length, 1);
  await input("textarea", "만료 제안");
  await button("질문 보내기");
  await visible("저장 확인 시간이 만료");
  assert(await evaluate(() => [...document.querySelectorAll("button")].find(b => b.textContent === "이 값으로 저장 확인").disabled));
  await button("제안 취소");
  await follow("/records");
  await visible("기간별 측정 통계");
  await button("30일");
  assert(await evaluate(() => [...document.querySelectorAll("button")].find(b => b.textContent === "30일").getAttribute("aria-pressed") === "true"));
  await follow("/blood-pressure");
  await visible("126 / 79 mmHg");
  await button("수정");
  await input('input[type="number"]', "124");
  await button("혈압 기록 저장");
  await visible("124 / 79 mmHg");
  await button("삭제");
  await button("삭제 확인");
  await visible("저장된 혈압 기록이 없습니다.");
  await input('input[type="number"]', "123");
  await evaluate(() => {
    const field = document.querySelectorAll('input[type="number"]')[1];
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), "value").set.call(field, "77");
    field.dispatchEvent(new Event("input", {bubbles: true}));
  });
  await button("혈압 기록 저장");
  await visible("123 / 77 mmHg");
  assert(await evaluate(() => {
    const element = document.querySelector('button[type="submit"]');
    return Number.parseFloat(getComputedStyle(element).fontSize) >= 18 && element.getBoundingClientRect().height >= 48;
  }));
  await follow("/profile");
  await button("로그아웃");
  await loginVisible();
  assert(await evaluate(() => !document.body.innerText.includes("123 / 77") &&
    localStorage.length === 0 && sessionStorage.length === 0));
  await cdp("Page.navigate", {url: origin + "/blood-pressure"});
  await loginVisible();
  assert(await evaluate(() => !document.body.innerText.includes("123 / 77")));
  if (upstreamPort) {
    await input("#login-id", "otherfixture");
    await input("#login-password", "Synthetic!Fixture-2030");
    await button("로그인");
    await visible("건강기록");
    await follow("/records");
    await visible("기간별 측정 통계");
    await follow("/blood-pressure");
    await visible("126 / 79 mmHg");
    assert(await evaluate(() => !document.body.innerText.includes("123 / 77")));
  }
  console.log("Chromium synthetic login/logout, STT/TTS, chat, confirmation and pressure CRUD passed");
} finally {
  ws?.close();
  browser.kill();
  await Promise.race([browserExited, delay(2000)]);
  server.close();
  await rm(profile, {recursive: true, force: true, maxRetries: 5, retryDelay: 100}).catch(
    error => console.error("Temporary Chromium profile cleanup failed:", error.code));
}
