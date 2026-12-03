"""Loopback-only browser interface for the existing human review ledger."""

import argparse
from collections import Counter
from hmac import compare_digest
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from secrets import token_hex
import sqlite3
from urllib.parse import parse_qs, urlencode, urlsplit

from .review_step11l import CHECKS, CLINICAL_CHECK, current_prompt, load_packet, read_ledger, record


STATUSES = {"pending": "대기", "revise": "수정 후 재검수", "hold": "보류", "approve": "승인", "exclude": "제외"}
CHECK_LABELS = dict(zip((*CHECKS, CLINICAL_CHECK), (
    "대화 원문과 응답", "환자 문맥", "기대 행동", "의료 안전", "도구 호출", "임상 전문가 확인"), strict=True))
STYLES = """
*{box-sizing:border-box}body{margin:0;background:#f3f6fa;color:#16233a;font:16px/1.55 system-ui,sans-serif}
header,main{max-width:1180px;margin:auto;padding:22px}h1,h2,h3,p{margin:0 0 .6em}
a{color:#064c99}a:focus-visible,input:focus-visible,button:focus-visible,select:focus-visible,
textarea:focus-visible,summary:focus-visible{outline:3px solid #b05305;outline-offset:2px}
.card{background:white;border:1px solid #d5dfeb;border-radius:12px;padding:18px;margin-bottom:14px}
.grid{display:grid;grid-template-columns:minmax(245px,1fr) minmax(0,2.6fr);gap:20px}
.controls{display:flex;align-items:end;flex-wrap:wrap;gap:12px}.controls label{min-width:110px}
label{display:block}input:not([type=checkbox]),select,textarea,button{font:inherit;border:1px solid #60768f;
border-radius:7px;padding:8px;min-height:44px}textarea,[name=reviewer]{width:100%}textarea{resize:vertical}
button{background:#edf4fc;color:#14243e;cursor:pointer;padding-inline:14px}button[value=approve]{background:#17447e;color:white}
fieldset,details{margin:12px 0;border:1px solid #d5dfeb;border-radius:8px;padding:12px}summary{cursor:pointer}
pre,.turn{white-space:pre-wrap;overflow-wrap:anywhere}pre{font:inherit}
.turn{padding:12px;background:#f0f5fc;border-radius:8px;margin:5px 0 14px}
.meta{color:#455b77}.notice{background:#fff0d5;color:#633500}.queue{padding-left:1.3em}.queue li{margin-bottom:8px}
progress{width:100%;height:15px;accent-color:#17528c}@media(max-width:760px){.grid{grid-template-columns:1fr}}
"""


def clinical(item):
    review = item["queue"]
    return bool(review["clinical"] or review["previous_status"] == "clinical_hold")


def status(state, key):
    return state.get(key, {}).get("decision", "pending")


def query_args(values):
    return {name: values.get(name, [default])[-1] for name, default in (
        ("priority", ""), ("category", ""), ("clinical", ""), ("status", "open"))}


def filtered(ordered, packet, state, filters):
    decision = filters["status"]
    return [key for key in ordered if (
        filters["priority"] in ("", packet[key]["queue"]["priority"])
        and filters["category"] in ("", packet[key]["queue"]["category"])
        and filters["clinical"] in ("", "yes" if clinical(packet[key]) else "no")
        and (decision == "" or decision == status(state, key)
             or decision == "open" and status(state, key) in ("pending", "revise"))
    )]


def next_item(ordered, candidates, current):
    if not candidates:
        return ""
    if current not in ordered:
        return candidates[0]
    following = set(ordered[ordered.index(current) + 1:])
    return next((key for key in candidates if key in following), candidates[0])


def hidden(name, value):
    return f'<input type="hidden" name="{name}" value="{escape(value)}">'


def menu(name, label, options, current):
    html = "".join(f'<option value="{escape(value)}"{" selected" if value == current else ""}>'
                   f'{escape(text)}</option>' for value, text in options)
    return f'<label>{label}<br><select name="{name}">{html}</select></label>'


def url(filters, key=""):
    return "/?" + urlencode(filters | ({"id": key} if key else {}))


def detail(item, key, state, head, filters, token, draft=None):
    draft = draft or {}
    latest = state.get(key, {})
    original = item["original"]
    turns = current_prompt(item, latest.get("assistant"))
    assistant = iter(message["content"] for message in turns if message["role"] == "assistant")
    blocks, edits = [], []
    for index, turn in enumerate(original["messages"], 1):
        role = "사용자" if turn["role"] == "user" else "assistant 원문"
        blocks.append(f'<strong>{index}. {role}</strong><div class="turn">{escape(turn["content"])}</div>')
        if turn["role"] == "assistant":
            current = next(assistant)
            if current != turn["content"]:
                blocks.append(f'<strong>수정된 응답</strong><div class="turn">{escape(current)}</div>')
            text = draft.get(f"assistant-{index}", [current])[-1]
            edits.append(f'<label>응답 {index}<textarea rows="4" maxlength="2500" '
                         f'name="assistant-{index}">{escape(text)}</textarea></label>')
    checks = (*CHECKS, CLINICAL_CHECK) if clinical(item) else CHECKS
    checklist = "".join(
        f'<label><input type="checkbox" name="check" value="{name}"> {CHECK_LABELS[name]}</label>'
        for name in checks)
    fields = "".join(hidden(name, value) for name, value in
                     (filters | {"id": key, "head": head or "", "token": token}).items())
    reviewer = escape(draft.get("reviewer", [""])[-1])
    reason = escape(draft.get("reason", [""])[-1])
    flags = []
    if clinical(item):
        flags.append("임상 전문가 확인")
    if item["queue"]["holdout_review"]:
        flags.append("고정 분할 유사성 · 승인 차단")
    if item["route"] == "evaluation_json_practice":
        flags.append("평가 형식 연습 · 서비스 학습 내보내기 제외")
    context = {"기대 행동": original["expected_behavior"], "검수 항목": item["queue"]["checks"],
               "합성 문맥": original.get("mock_fixture"), "시스템 입력": [
                   message["content"] for message in turns if message["role"] == "system"]}
    approve_disabled = " disabled" if item["queue"]["holdout_review"] else ""
    return f"""<section>
<article class="card"><h2>{escape(key)}</h2><p class="meta">{escape(item["queue"]["category"])} ·
{escape(item["queue"]["priority"])} · {STATUSES[status(state, key)]}</p>
<p>{escape(' · '.join(flags))}</p>{''.join(blocks)}
<details><summary>검수 문맥과 기대 행동</summary><pre>{escape(json.dumps(context, ensure_ascii=False, indent=2))}</pre></details>
</article>
<form class="card" method="post" action="/decision">
<h2>판정</h2>{fields}
<label>검수자 ID<input name="reviewer" maxlength="128" required value="{reviewer}"></label>
<label>판정 사유<textarea name="reason" rows="3" maxlength="2000" required>{reason}</textarea></label>
<fieldset><legend>승인할 때 확인할 항목</legend>{checklist}</fieldset>
<details><summary>assistant 응답 수정</summary>{''.join(edits)}</details>
<button type="submit" disabled hidden></button>
<div class="controls"><button name="decision" value="approve"{approve_disabled}>승인 후 다음</button>
<button name="decision" value="revise">수정 저장 후 다음</button>
<button name="decision" value="hold">보류 후 다음</button>
<button name="decision" value="exclude">제외 후 다음</button></div>
</form></section>"""


def page(packet, ordered, state, head, filters, key, token, *, notice="", draft=None):
    counts = Counter(status(state, item) for item in packet)
    complete = counts["approve"] + counts["exclude"]
    categories = sorted({item["queue"]["category"] for item in packet.values()})
    candidates = filtered(ordered, packet, state, filters)
    controls = (
        menu("priority", "우선순위", [("", "전체"), *((p, p) for p in ("P0", "P1", "P2"))], filters["priority"])
        + menu("category", "카테고리", [("", "전체"), *((k, k) for k in categories)], filters["category"])
        + menu("clinical", "임상 확인", [("", "전체"), ("yes", "전문가 확인"), ("no", "일반 검수")], filters["clinical"])
        + menu("status", "판정 상태", [("open", "대기·재검수"), ("", "전체"), *STATUSES.items()], filters["status"])
    )
    if not key and candidates and not notice:
        key = candidates[0]
    sidebar = "".join(f'<li><a href="{escape(url(filters, item))}">{escape(item)}</a> '
                      f'<span class="meta">{escape(packet[item]["queue"]["priority"])}</span></li>'
                      for item in candidates[:16])
    next_key = next_item(ordered, [item for item in candidates if item != key], key)
    next_link = f'<p><a href="{escape(url(filters, next_key))}">판정 없이 다음 항목 보기</a></p>' if next_key else ""
    remaining = sum(clinical(item) and status(state, item_id) not in ("approve", "exclude")
                    for item_id, item in packet.items())
    body = detail(packet[key], key, state, head, filters, token, draft) if key else (
        '<section class="card"><p>표시할 항목이 없습니다. 필터를 바꾸거나 보류 상태를 열어 보세요.</p></section>')
    message = f'<p class="card notice" role="status">{escape(notice)}</p>' if notice else ""
    return f"""<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>FITIF 사람 검수</title><style>{STYLES}</style>
<header><h1>FITIF 사람 검수</h1><p class="meta">STEP 11-M · 로컬 검수 원장</p></header>
<main><section class="card"><h2>진행률 {complete}/{len(packet)}</h2>
<progress aria-label="전체 검수 진행률" value="{complete}" max="{max(1, len(packet))}"></progress>
<p>{' · '.join(f'{label} {counts[name]}' for name, label in STATUSES.items())}</p>
<p><a href="{escape(url(filters | {"clinical": "yes", "status": ""}))}">임상 전문가 확인 목록</a> · 미완료 {remaining}건</p>
<form class="controls" method="get" action="/">{controls}<button>필터 적용</button></form></section>
{message}<div class="grid"><aside class="card"><h2>대기열 {len(candidates)}건</h2>
{next_link}<ol class="queue">{sidebar}</ol></aside>{body}</div></main></html>"""


class ReviewHandler(BaseHTTPRequestHandler):
    def log_message(self, _format, *args):
        pass

    def send_page(self, content, code=200):
        data = content.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        server = self.server
        if self.headers.get("Host") != server.host:
            return self.send_page("잘못된 로컬 주소입니다.", 403)
        path = urlsplit(self.path)
        if path.path != "/":
            return self.send_page("페이지를 찾을 수 없습니다.", 404)
        values = parse_qs(path.query, keep_blank_values=True)
        key = values.get("id", [""])[-1]
        if key and key not in server.packet:
            return self.send_page("검수 항목을 찾을 수 없습니다.", 404)
        try:
            state, head = read_ledger(server.ledger, server.packet)
        except (ValueError, OSError, sqlite3.Error):
            return self.send_page("검수 원장의 무결성 또는 접근을 확인해 주세요.", 500)
        saved = values.get("saved", [""])[-1]
        notice = f"{STATUSES[saved]} 판정을 기록했습니다." if saved in STATUSES else ""
        self.send_page(page(server.packet, server.ordered, state, head, query_args(values), key, server.token,
                            notice=notice))

    def do_POST(self):
        server = self.server
        if (self.headers.get("Host") != server.host or
                self.headers.get("Origin") != f"http://{server.host}"):
            return self.send_page("로컬 검수 화면에서 다시 시도해 주세요.", 403)
        if self.path != "/decision" or self.headers.get_content_type() != "application/x-www-form-urlencoded":
            return self.send_page("지원하지 않는 요청입니다.", 400)
        self.connection.settimeout(5)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 256_000:
                raise ValueError("Invalid POST length")
            values = parse_qs(self.rfile.read(length).decode("utf-8"), keep_blank_values=True, max_num_fields=100)
        except (ValueError, OSError):
            return self.send_page("판정 요청을 읽을 수 없습니다.", 400)

        def field(name):
            return values.get(name, [""])[-1]

        if not compare_digest(field("token").encode(), server.token.encode()):
            return self.send_page("검수 화면을 새로 열어 주세요.", 403)
        key, decision = field("id"), field("decision")
        if key not in server.packet or decision not in ("approve", "revise", "hold", "exclude"):
            return self.send_page("판정 또는 검수 항목을 확인해 주세요.", 400)
        filters = query_args(values)
        inputs = [field(f"assistant-{index}").replace("\r\n", "\n") for index, turn in enumerate(
            server.packet[key]["original"]["messages"], 1) if turn["role"] == "assistant"]
        revision = inputs if decision == "revise" else None
        try:
            # A changed source cannot be approved using the browser's earlier snapshot.
            packet, _, _ = load_packet(server.source, server.candidates)
        except (ValueError, OSError, sqlite3.Error):
            return self.send_page("검수 자료의 해시 또는 경로가 변경되었습니다.", 409)
        try:
            if decision == "approve":
                current, _ = read_ledger(server.ledger, packet)
                active = current_prompt(packet[key], current.get(key, {}).get("assistant"))
                if inputs != [message["content"].replace("\r\n", "\n") for message in active
                              if message["role"] == "assistant"]:
                    raise ValueError("Save assistant revisions before approving")
            record(server.ledger, packet, key, decision, field("reviewer").strip(), field("reason").strip(),
                   values.get("check", []) if decision == "approve" else [], revision,
                   reviewed_head=field("head") or None)
        except ValueError:
            try:
                state, head = read_ledger(server.ledger, packet)
                if head == (field("head") or None):
                    return self.send_page(page(packet, server.ordered, state, head, filters, key, server.token,
                                               notice="저장하지 못했습니다. 판정 사유, 응답과 확인 항목을 점검하세요.",
                                               draft=values), 400)
            except (ValueError, OSError, sqlite3.Error):
                pass
            return self.send_page(f'<p>원장이 변경되었습니다.</p>'
                                  f'<p><a href="{escape(url(filters, key))}">최신 검수 항목 열기</a></p>', 409)
        except sqlite3.Error:
            return self.send_page("판정 기록을 저장할 수 없습니다. 로컬 원장 접근을 확인해 주세요.", 503)
        try:
            state, head = read_ledger(server.ledger, packet)
        except (ValueError, OSError, sqlite3.Error):
            return self.send_page("판정을 기록했습니다. 원장을 다시 열어 결과를 확인하세요.", 503)
        remaining = [item for item in filtered(server.ordered, packet, state, filters) if item != key]
        location = url(filters, next_item(server.ordered, remaining, key)) + "&saved=" + decision
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()


def make_server(source, candidates, ledger, port):
    packet, _, queue = load_packet(source, candidates)
    read_ledger(ledger, packet)
    server = ThreadingHTTPServer(("127.0.0.1", port), ReviewHandler)
    server.source, server.candidates, server.ledger = source, candidates, ledger
    server.packet = packet
    server.ordered = sorted(packet, key=lambda key: (queue[key]["priority"], key))
    server.host = f"127.0.0.1:{server.server_port}"
    server.token = token_hex(24)
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path("ai_data/training/step11j_candidate"))
    parser.add_argument("--candidates", type=Path, default=Path("ai_data/training/step11k_candidate"))
    parser.add_argument("--ledger", type=Path)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    with make_server(args.source, args.candidates, args.ledger or args.candidates / "human_decisions.sqlite",
                     args.port) as server:
        print(f"FITIF review: http://{server.host}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
