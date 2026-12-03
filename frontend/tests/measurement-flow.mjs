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
const checkins = {stress: [], condition: []};
let failNextStressSave = true;
const glucose = [];
const extractedPressure = [];
const todayKst = new Date(Date.now() + 9 * 3_600_000).toISOString().slice(0, 10);
const pastDate = new Date(Date.parse(todayKst) - 86_400_000).toISOString().slice(0, 10);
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
    const checkin = pathname.match(/^\/api\/(stress|condition)\/readings(?:\/(\d{4}-\d{2}-\d{2}))?$/);
    if (checkin) {
      const [, metric, day] = checkin;
      if (req.method === "PUT") {
        assert.equal(day, pastDate);
        assert.deepEqual(data, {score: 3});
        if (metric === "stress" && failNextStressSave) {
          failNextStressSave = false;
          return json(503, {});
        }
        const row = {recorded_on: day, score: data.score};
        checkins[metric].push(row);
        return json(200, row);
      }
      const {searchParams} = new URL(req.url, "http://127.0.0.1");
      return json(200, checkins[metric].filter(({recorded_on}) =>
        recorded_on >= searchParams.get("start") && recorded_on <= searchParams.get("end")));
    }
    if (pathname === "/api/glucose/readings") {
      if (req.method === "POST") {
        assert.equal(data.measured_at, new Date(pastDate + "T07:30+09:00").toISOString());
        glucose.push({reading_id: 3, ...data});
        return json(201, {});
      }
      const {searchParams} = new URL(req.url, "http://127.0.0.1");
      const start = searchParams.get("start_at");
      const end = searchParams.get("end_at");
      return json(200, {readings: glucose.filter(({measured_at}) =>
        (!start || measured_at >= start) && (!end || measured_at < end))});
    }
    if (pathname === "/api/cgm/readings") return json(200, {readings: []});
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
    if (pathname === "/api/chat/multimodal/parse") {
      assert.equal(data.target_date, pastDate);
      return json(200, {intent: data.pending_draft ? "commit_pending" : "extract", extracted: {
        diet: null, medications: [], glucose_mg_dl: null, bp_systolic: 118, bp_diastolic: 72,
      }});
    }
    if (pathname === "/api/chat/multimodal/prepare") {
      assert.equal(data.record_date, pastDate);
      assert.equal(data.measured_at, pastDate + "T08:20:00+09:00");
      assert.equal(data.bp_systolic, 118);
      assert.equal(data.bp_diastolic, 72);
      return json(200, {proposals: [{token: "calendar-pressure", proposal: {
        name: "record_blood_pressure", arguments: {systolic: 118, diastolic: 72, measured_at: data.measured_at},
      }}]});
    }
    if (pathname === "/api/chat/measurements/confirm" && data.token === "calendar-pressure") {
      assert.equal(data.confirmed, true);
      extractedPressure.push({measured_at: data.proposal.arguments.measured_at, systolic_mm_hg: 118, diastolic_mm_hg: 72});
      return json(200, {reading_id: 4, replayed: false});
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
      if (req.method === "GET") {
        const {searchParams} = new URL(req.url, "http://127.0.0.1");
        const start = searchParams.get("start_at");
        const end = searchParams.get("end_at");
        return json(200, {readings: start && end ? [...rows, ...extractedPressure].filter(({measured_at}) =>
          Date.parse(measured_at) >= Date.parse(start) && Date.parse(measured_at) < Date.parse(end)) : rows});
      }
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
    const found = Array.from(document.querySelectorAll("button")).find(x => x.textContent.trim() === t || x.getAttribute("aria-label") === t);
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
  await follow("/chat");
  await visible("FITIF 멀티모달 건강 기록 채팅");
  await visible("캘린더 연동 기준 날짜");
  await visible("사진/처방전 OCR");
  await visible("전송 및 분석");
  await follow("/home");
  if (!upstreamPort) {
    await cdp("Emulation.setTimezoneOverride", {timezoneId: "America/Los_Angeles"});
    if (todayKst.endsWith("-01")) {
      await evaluate(() => document.querySelector('button[aria-label="이전 달"]').click());
    }
    const selectPastDate = new Intl.DateTimeFormat("ko-KR", {
      year: "numeric", month: "long", day: "numeric", weekday: "long", timeZone: "UTC",
    }).format(Date.parse(pastDate));
    await evaluate(label => Array.from(document.querySelectorAll(".home-calendar-day"))
      .find(day => day.getAttribute("aria-label").startsWith(label + ",")).click(), selectPastDate);
    const waitForCalendar = () => wait(() => evaluate((date, label) =>
      location.pathname === "/home" && new URLSearchParams(location.search).get("date") === date &&
      document.querySelector('.home-calendar-day[aria-pressed="true"]')?.getAttribute("aria-label")
        ?.startsWith(label + ","), pastDate, selectPastDate), "Save should return to the calendar on the selected date");
    await follow(`/chat/record?date=${pastDate}`);
    await visible("FITIF 멀티모달 건강 기록 채팅");
    await input('textarea[aria-label="기록할 내용"]', "혈압 118/72를 기록하고 싶어");
    await button("기록 분석");
    await visible("추출한 항목을 확인해 주세요.");
    await input('textarea[aria-label="기록할 내용"]', "저장해줘");
    await button("기록 분석");
    await visible("아래에서 날짜·시각과 측정값을 확인한 뒤 저장해 주세요.");
    assert.equal(extractedPressure.length, 0);
    await input('input[type="time"]', "08:20");
    await button("측정값 확인 후 저장");
    await waitForCalendar();
    await wait(() => evaluate(() => document.querySelector('.home-calendar-day[aria-pressed="true"]')?.dataset.recordState === "present"),
      "Pressure saved through chat should mark the selected date");
    assert.equal(extractedPressure.length, 1);
    await visible("118 / 72 mmHg");
    for (const metric of ["stress", "condition"]) {
      await follow(`/records/${metric}?date=${pastDate}`);
      await wait(() => evaluate(() => document.querySelectorAll(".stress-options button").length === 5), "Check-in choices");
      await evaluate(() => document.querySelectorAll(".stress-options button")[2].click());
      await button("저장");
      if (metric === "stress") {
        await visible("저장하지 못했어요.");
        assert.equal(await evaluate(() => location.pathname), "/records/stress");
        assert.equal(await evaluate(() => document.querySelector('.stress-options button[aria-pressed="true"] strong').textContent), "3");
        await button("저장");
      }
      await waitForCalendar();
      await wait(() => evaluate(() => document.querySelector('.home-calendar-day[aria-pressed="true"]')?.dataset.recordState === "present"),
        "The selected date should be marked after saving a check-in");
    }
    await follow(`/records/glucose?date=${pastDate}`);
    await wait(() => evaluate(day => document.querySelector("#glucose-datetime")?.value.startsWith(day + "T"), pastDate),
      "The glucose form should use the calendar date");
    await input("#glucose-datetime", pastDate + "T07:30");
    await input("#glucose-value", "107");
    await button("혈당 기록 저장");
    await waitForCalendar();
    assert.equal(glucose.length, 1);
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
    await visible("FITIF 멀티모달 건강 기록 채팅");
    await follow("/chat/assistant");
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
  await cdp("Emulation.setDeviceMetricsOverride", {width: 320, height: 744, deviceScaleFactor: 1, mobile: true});
  await follow("/chat");
  await visible("FITIF 멀티모달 건강 기록 채팅");
  await follow("/chat/assistant");
  await visible("FITIF AI 건강 도우미");
  await evaluate(() => document.querySelector('input[type="checkbox"]').click());
  await input("textarea", "기록과 의료 근거");
  await button("질문 보내기");
  await visible("의료 근거 출처");
  await visible("내 측정 기록");
  assert(await evaluate(() => {
    const question = document.querySelector(".voice-chat__message--user");
    const answer = document.querySelector(".voice-chat__message--assistant");
    const composer = document.querySelector(".voice-chat__composer");
    const panel = document.querySelector(".voice-chat__messages");
    return question.textContent === "기록과 의료 근거" &&
      answer.innerText.includes("합성 답변") &&
      getComputedStyle(question).justifySelf === "end" &&
      getComputedStyle(answer).justifySelf === "start" &&
      panel.getBoundingClientRect().bottom <= composer.getBoundingClientRect().top &&
      panel.scrollWidth === panel.clientWidth &&
      composer.getBoundingClientRect().right <= document.querySelector(".app-shell").getBoundingClientRect().right;
  }));
  await button("답변 읽어 주기");
  await wait(() => evaluate(() => window.syntheticRead === "합성 답변"), "TTS did not read the mock answer");

  let proposalRequests = 0;
  async function voiceProposal() {
    await button("음성 입력 시작");
    await visible("음성 인식 문장 확인");
    assert.equal(await evaluate(() => document.querySelector("textarea").value), speech);
    assert(await evaluate(() => [...document.querySelectorAll("button")].find(b => b.getAttribute("aria-label") === "질문 보내기").disabled));
    await button("음성 인식 문장 확인");
    await button("질문 보내기");
    await visible("측정 기록 저장 확인");
    proposalRequests++;
    assert.equal(await evaluate(() => document.querySelectorAll(".voice-chat__message--assistant").length), 1 + proposalRequests);
    assert.equal(await evaluate(() => document.activeElement?.id), "care-confirm-title");
    await visible("126 / 79 mmHg");
    await visible(proposal.arguments.measured_at);
  }
  await voiceProposal();
  await button("제안 취소");
  assert(!calls.some(call => call.path.endsWith("/confirm") && call.data?.token !== "calendar-pressure"));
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
  await button("새 대화");
  await visible("궁금한 점을 입력하거나");
  assert.equal(await evaluate(() => document.querySelectorAll(".voice-chat__message").length), 0);
  assert.equal(await evaluate(() => document.querySelector(".voice-chat__tools input").checked), false);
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
