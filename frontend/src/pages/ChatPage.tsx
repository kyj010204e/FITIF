import React, { useCallback, useEffect, useRef, useState } from "react";
import { useAuth } from "../auth/useAuth";
import "./ChatPage.css";

interface DietDraft {
  food_summary: string;
  energy_kcal: number;
  protein_g: number;
  sodium_mg: number;
  potassium_mg: number;
  phosphorus_mg: number;
  carbs_g: number;
}

interface MedicationDraft {
  drug_name: string;
  dose: string;
  frequency: string;
  duration_days: number;
}

interface ExtractedDraft {
  diet: DietDraft | null;
  medications: MedicationDraft[];
  glucose_mg_dl: number | null;
  bp_systolic: number | null;
  bp_diastolic: number | null;
}

interface ChatMessage {
  id: string;
  role: "assistant" | "user";
  text: string;
}

interface DailySummary {
  date: string;
  diet_summary: {
    total_kcal: number;
    total_protein_g: number;
    total_sodium_mg: number;
    count: number;
  };
  medications: unknown[];
  glucoses: unknown[];
  vitals: unknown[];
}

function todayKST(): string {
  const now = new Date(Date.now() + 9 * 60 * 60 * 1000);
  return now.toISOString().slice(0, 10);
}

function hasAnyData(draft: ExtractedDraft | null): boolean {
  if (!draft) return false;
  return Boolean(
    draft.diet ||
      (draft.medications && draft.medications.length > 0) ||
      draft.glucose_mg_dl !== null ||
      draft.bp_systolic !== null ||
      draft.bp_diastolic !== null
  );
}

export default function ChatPage() {
  const { token, authStatus } = useAuth();

  const [targetDate, setTargetDate] = useState<string>(todayKST());
  const [inputText, setInputText] = useState<string>("");
  const [ocrText, setOcrText] = useState<string | null>(null);
  const [ocrFileName, setOcrFileName] = useState<string | null>(null);
  const [sourceChannel, setSourceChannel] = useState<"text" | "voice" | "image_ocr">("text");

  const [messages, setMessages] = useState<ChatMessage[]>([
    {
      id: "welcome",
      role: "assistant",
      text: "안녕하세요! 오늘 드신 식단, 복용한 약, 혈당·혈압을 말씀하시거나 처방전·식단 사진을 첨부해 주세요. 추출 결과를 확인한 뒤 '저장해줘'라고 말씀하시거나 저장 버튼을 누르면 홈 캘린더와 신장·대사 CDSS에 바로 반영됩니다.",
    },
  ]);

  const [pendingDraft, setPendingDraft] = useState<ExtractedDraft | null>(null);
  const [missingFields, setMissingFields] = useState<string[]>([]);
  const [loading, setLoading] = useState<boolean>(false);
  const [saving, setSaving] = useState<boolean>(false);
  const [listening, setListening] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [dailySummary, setDailySummary] = useState<DailySummary | null>(null);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const chatEndRef = useRef<HTMLDivElement | null>(null);

  const appendMessage = useCallback((role: "assistant" | "user", text: string) => {
    setMessages((prev) => [
      ...prev,
      { id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`, role, text },
    ]);
  }, []);

  const fetchDailyLogs = useCallback(
    async (dateStr: string) => {
      if (!token) return;
      try {
        const res = await fetch(`/api/chat/multimodal/daily-logs?date=${encodeURIComponent(dateStr)}`, {
          cache: "no-store",
          headers: { Authorization: `Bearer ${token}` },
        });
        if (res.ok) {
          const data: DailySummary = await res.json();
          setDailySummary(data);
        }
      } catch {
        // 누적 현황 조회 실패 시 기존 상태 유지
      }
    },
    [token]
  );

  useEffect(() => {
    if (token) {
      void fetchDailyLogs(targetDate);
    }
  }, [token, targetDate, fetchDailyLogs]);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, pendingDraft]);

  const handleCommitSave = useCallback(
    async (draftToSave: ExtractedDraft | null) => {
      if (!token) {
        setErrorMsg("유효한 로그인이 필요합니다.");
        return;
      }
      if (!draftToSave || !hasAnyData(draftToSave)) {
        appendMessage("assistant", "현재 저장할 추출 항목이 없습니다. 먼저 식단, 복약, 혈당 또는 혈압을 입력해 주세요.");
        return;
      }

      if (draftToSave.bp_systolic !== null && draftToSave.bp_diastolic === null) {
        setMissingFields(["bp_diastolic"]);
        appendMessage(
          "assistant",
          `수축기 혈압(${draftToSave.bp_systolic} mmHg)만 입력되어 있습니다. 이완기(최저) 혈압을 말씀하시거나 아래 카드 빈칸에 입력한 뒤 저장해 주세요.`
        );
        return;
      }

      setSaving(true);
      setErrorMsg(null);
      try {
        const res = await fetch("/api/chat/multimodal/commit", {
          method: "POST",
          cache: "no-store",
          headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${token}`,
          },
          body: JSON.stringify({
            record_date: targetDate,
            source_channel: sourceChannel,
            diet: draftToSave.diet,
            medications: draftToSave.medications,
            glucose_mg_dl: draftToSave.glucose_mg_dl,
            bp_systolic: draftToSave.bp_systolic,
            bp_diastolic: draftToSave.bp_diastolic,
          }),
        });

        if (!res.ok) {
          const errData = await res.json().catch(() => ({}));
          const detail = typeof errData.detail === "string" ? errData.detail : "공용 DB 저장에 실패했습니다.";
          setErrorMsg(detail);
          appendMessage("assistant", detail);
          return;
        }

        const result = await res.json();
        const count = Array.isArray(result.saved_items) ? result.saved_items.length : 0;
        setPendingDraft(null);
        setMissingFields([]);
        setOcrText(null);
        setOcrFileName(null);
        setSourceChannel("text");
        appendMessage(
          "assistant",
          `${targetDate} 날짜로 총 ${count}건의 건강 기록이 공용 DB에 저장되었습니다. 홈 캘린더와 신장·대사 CDSS에도 즉시 반영됩니다.`
        );
        await fetchDailyLogs(targetDate);
      } catch {
        setErrorMsg("서버에 연결하거나 요청을 처리할 수 없습니다.");
      } finally {
        setSaving(false);
      }
    },
    [appendMessage, fetchDailyLogs, sourceChannel, targetDate, token]
  );

  const handleSend = useCallback(
    async (overrideText?: string, overrideChannel?: "text" | "voice" | "image_ocr") => {
      if (!token) {
        setErrorMsg("유효한 로그인이 필요합니다.");
        return;
      }
      const rawText = (overrideText ?? inputText).trim();
      const channel = overrideChannel ?? (ocrText ? "image_ocr" : sourceChannel);
      if (!rawText && !ocrText) return;

      const userDisplay = rawText || `[사진 첨부: ${ocrFileName || "이미지 OCR"}]`;
      appendMessage("user", userDisplay);
      if (overrideText === undefined) {
        setInputText("");
      }
      setLoading(true);
      setErrorMsg(null);

      try {
        const res = await fetch("/api/chat/multimodal/parse", {
          method: "POST",
          cache: "no-store",
          headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${token}`,
          },
          body: JSON.stringify({
            text: rawText || "첨부된 이미지 OCR 내용을 분석해 주세요.",
            ocr_text: ocrText,
            target_date: targetDate,
            source_channel: channel,
            pending_draft: pendingDraft,
          }),
        });

        if (!res.ok) {
          const errData = await res.json().catch(() => ({}));
          setErrorMsg(
            typeof errData.detail === "string" ? errData.detail : "서버에 연결하거나 요청을 처리할 수 없습니다."
          );
          return;
        }

        const data = await res.json();
        const intent: string = data.intent || "extract";
        const reply: string = data.assistant_reply || "";
        const extracted: ExtractedDraft | null = data.extracted || null;
        const missing: string[] = Array.isArray(data.missing_fields) ? data.missing_fields : [];

        if (intent === "commit_pending") {
          await handleCommitSave(pendingDraft);
          return;
        }

        if (intent === "cancel_pending") {
          setPendingDraft(null);
          setMissingFields([]);
          appendMessage("assistant", reply || "대기 중인 입력 항목을 취소했습니다.");
          return;
        }

        if ((intent === "extract" || intent === "merge_update") && hasAnyData(extracted)) {
          setPendingDraft(extracted);
          setMissingFields(missing);
          if (reply) {
            appendMessage("assistant", reply);
          } else if (missing.includes("bp_diastolic")) {
            appendMessage(
              "assistant",
              "수축기 혈압만 확인되었습니다. 이완기(최저) 혈압 수치도 말씀하시거나 아래 카드 빈칸에 입력해 주세요."
            );
          } else {
            appendMessage(
              "assistant",
              `${targetDate} 날짜로 기록할 항목을 추출했습니다. 아래 확인 카드에서 내용을 검토한 뒤 '저장해줘'라고 말씀하시거나 [공용 DB에 저장]을 눌러주세요.`
            );
          }
          return;
        }

        appendMessage(
          "assistant",
          reply || "식단 메뉴(예: 김치볶음밥, 닭가슴살), 복용 약품명, 또는 혈당·혈압 수치를 포함해 말씀해 주시면 자동으로 추출해 드립니다."
        );
      } catch {
        setErrorMsg("서버에 연결하거나 요청을 처리할 수 없습니다.");
      } finally {
        setLoading(false);
      }
    },
    [appendMessage, handleCommitSave, inputText, ocrFileName, ocrText, pendingDraft, sourceChannel, targetDate, token]
  );

  const handleVoiceInput = () => {
    const SpeechRecognition =
      (window as unknown as Record<string, unknown>).SpeechRecognition ||
      (window as unknown as Record<string, unknown>).webkitSpeechRecognition;

    if (!SpeechRecognition) {
      setErrorMsg("현재 브라우저에서는 음성 인식을 지원하지 않습니다. Chrome 또는 Edge를 사용해 주세요.");
      return;
    }

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const recognition = new (SpeechRecognition as any)();
    recognition.lang = "ko-KR";
    recognition.interimResults = false;
    recognition.maxAlternatives = 1;

    recognition.onstart = () => {
      setListening(true);
      setErrorMsg(null);
    };

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    recognition.onresult = (event: any) => {
      const transcript = event.results?.[0]?.[0]?.transcript?.trim();
      if (transcript) {
        setSourceChannel("voice");
        setInputText("");
        void handleSend(transcript, "voice");
      }
    };

    recognition.onerror = () => {
      setErrorMsg("음성 인식 중 오류가 발생했습니다. 마이크 권한을 확인해 주세요.");
      setListening(false);
    };

    recognition.onend = () => {
      setListening(false);
    };

    recognition.start();
  };

  const handleFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file || !token) return;
    setErrorMsg(null);
    setLoading(true);
    try {
      const formData = new FormData();
      formData.append("file", file);
      const res = await fetch("/api/ocr/extract", {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
        body: formData,
      });
      if (!res.ok) {
        setErrorMsg("이미지 OCR 분석에 실패했습니다. 텍스트로 직접 입력해 주세요.");
        return;
      }
      const data = await res.json();
      const extractedText = data.text || data.ocr_text || "";
      setOcrText(extractedText);
      setOcrFileName(file.name);
      setSourceChannel("image_ocr");
      appendMessage("assistant", `첨부된 이미지(${file.name})에서 텍스트를 인식했습니다. 추가 메모를 입력하거나 [전송 및 분석]을 눌러주세요.`);
    } catch {
      setErrorMsg("이미지 업로드 중 서버 연결에 실패했습니다.");
    } finally {
      setLoading(false);
      e.target.value = "";
    }
  };

  return (
    <div className="multimodal-chat-page">
      <header className="chat-topbar">
        <h1>FITIF 멀티모달 건강 기록 채팅</h1>
        <nav className="chat-nav-links">
          <a href="/home">홈 캘린더</a>
          <a href="/diet">신장·대사 CDSS</a>
          <a href="/records">기록 조회</a>
        </nav>
      </header>

      <section className="chat-date-bar">
        <label htmlFor="target-date">캘린더 연동 기준 날짜</label>
        <input
          id="target-date"
          type="date"
          value={targetDate}
          onChange={(e) => setTargetDate(e.target.value)}
        />
      </section>

      <section className="chat-quick-chips">
        <button
          type="button"
          onClick={() => setInputText("점심으로 김치볶음밥 1공기랑 닭가슴살 소시지 1개 먹었어")}
        >
          + 식단 예시 입력
        </button>
        <button
          type="button"
          onClick={() => setInputText("아침 식후에 메트포르민 500mg 1정 복용했어")}
        >
          + 복약 예시 입력
        </button>
        <button
          type="button"
          onClick={() => setInputText("식후 혈당 118이고 혈압 126/82 나왔어")}
        >
          + 혈당·혈압 예시
        </button>
      </section>

      <section className="chat-stream">
        {messages.map((msg) => (
          <div key={msg.id} className={`chat-bubble ${msg.role}`}>
            {msg.text}
          </div>
        ))}
        <div ref={chatEndRef} />
      </section>

      {pendingDraft && hasAnyData(pendingDraft) && (
        <section className="chat-confirm-card">
          <h2>추출 결과 확인 ({targetDate} DB 적재 예정)</h2>

          {pendingDraft.diet && (
            <div className="extract-box">
              <strong>식단: {pendingDraft.diet.food_summary}</strong>
              <div className="extract-grid">
                <span>열량 {pendingDraft.diet.energy_kcal} kcal</span>
                <span>단백질 {pendingDraft.diet.protein_g}g</span>
                <span>나트륨 {pendingDraft.diet.sodium_mg}mg</span>
              </div>
            </div>
          )}

          {pendingDraft.medications.length > 0 && (
            <div className="extract-box">
              <strong>복약 ({pendingDraft.medications.length}건)</strong>
              <ul style={{ margin: "6px 0 0", paddingLeft: "18px" }}>
                {pendingDraft.medications.map((m, idx) => (
                  <li key={idx}>
                    {m.drug_name} ({m.dose}, {m.frequency})
                  </li>
                ))}
              </ul>
            </div>
          )}

          {(pendingDraft.glucose_mg_dl !== null ||
            pendingDraft.bp_systolic !== null ||
            pendingDraft.bp_diastolic !== null) && (
            <div className="extract-box">
              <strong>생체 신호</strong>
              <div style={{ marginTop: "6px", display: "flex", gap: "12px", flexWrap: "wrap", alignItems: "center" }}>
                {pendingDraft.glucose_mg_dl !== null && (
                  <span>혈당: {pendingDraft.glucose_mg_dl} mg/dL</span>
                )}
                {(pendingDraft.bp_systolic !== null || pendingDraft.bp_diastolic !== null) && (
                  <span>
                    혈압: {pendingDraft.bp_systolic ?? "-"} /{" "}
                    <input
                      type="number"
                      aria-label="이완기 혈압 입력"
                      placeholder="이완기 입력"
                      value={pendingDraft.bp_diastolic ?? ""}
                      onChange={(e) => {
                        const val = e.target.value === "" ? null : Number(e.target.value);
                        setPendingDraft((prev) => (prev ? { ...prev, bp_diastolic: val } : prev));
                        if (val !== null) {
                          setMissingFields((prev) => prev.filter((f) => f !== "bp_diastolic"));
                        }
                      }}
                      style={{
                        width: "88px",
                        padding: "3px 6px",
                        border: missingFields.includes("bp_diastolic")
                          ? "1.5px solid #d97706"
                          : "1px solid #cbd5e1",
                        borderRadius: "6px",
                      }}
                    />{" "}
                    mmHg
                  </span>
                )}
              </div>
              {missingFields.includes("bp_diastolic") && (
                <p style={{ color: "#b45309", fontSize: "0.84rem", margin: "6px 0 0" }}>
                  * 이완기(최저) 혈압이 비어 있습니다. 말씀하시거나 위 칸에 입력한 뒤 저장해 주세요.
                </p>
              )}
            </div>
          )}

          <div className="chat-tool-btns">
            <button
              type="button"
              className="btn-primary"
              disabled={saving}
              onClick={() => void handleCommitSave(pendingDraft)}
            >
              {saving ? "저장 중..." : "공용 DB에 저장"}
            </button>
            <button
              type="button"
              className="btn-secondary"
              disabled={saving}
              onClick={() => {
                setPendingDraft(null);
                setMissingFields([]);
              }}
            >
              취소
            </button>
          </div>
        </section>
      )}

      <section className="chat-composer">
        {ocrFileName && (
          <div style={{ fontSize: "0.84rem", color: "#0f766e", fontWeight: 600 }}>
            첨부됨: {ocrFileName}{" "}
            <button
              type="button"
              className="btn-secondary"
              style={{ padding: "2px 8px", marginLeft: "6px" }}
              onClick={() => {
                setOcrText(null);
                setOcrFileName(null);
                setSourceChannel("text");
              }}
            >
              제거
            </button>
          </div>
        )}
        <textarea
          rows={3}
          placeholder="오늘 먹은 음식, 복용 약, 혈당/혈압을 입력하거나 음성·사진으로 등록하세요..."
          value={inputText}
          onChange={(e) => {
            setInputText(e.target.value);
            if (!ocrText) setSourceChannel("text");
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void handleSend();
            }
          }}
        />
        <div className="chat-toolbar">
          <div className="chat-tool-btns">
            <input
              ref={fileInputRef}
              type="file"
              accept="image/*"
              hidden
              onChange={(e) => void handleFileUpload(e)}
            />
            <button
              type="button"
              className="btn-secondary"
              onClick={() => fileInputRef.current?.click()}
              disabled={loading || authStatus !== "authenticated"}
            >
              사진/처방전 OCR
            </button>
            <button
              type="button"
              className="btn-secondary"
              onClick={handleVoiceInput}
              disabled={loading || listening || authStatus !== "authenticated"}
            >
              {listening ? "듣는 중..." : "음성 입력"}
            </button>
          </div>
          <button
            type="button"
            className="btn-primary"
            disabled={loading || authStatus !== "authenticated" || (!inputText.trim() && !ocrText)}
            onClick={() => void handleSend()}
          >
            {loading ? "분석 중..." : "전송 및 분석"}
          </button>
        </div>
      </section>

      {errorMsg && <p style={{ color: "#dc2626", fontSize: "0.9rem", margin: 0 }}>{errorMsg}</p>}

      {dailySummary && (
        <section className="daily-sync-panel">
          <h3>{dailySummary.date} 공용 DB 누적 현황 (홈 캘린더·CDSS 연동)</h3>
          <p style={{ margin: "4px 0" }}>
            식단 {dailySummary.diet_summary.count}건 · 총 {dailySummary.diet_summary.total_kcal} kcal / 단백질{" "}
            {dailySummary.diet_summary.total_protein_g}g / 나트륨 {dailySummary.diet_summary.total_sodium_mg}mg
          </p>
          <p style={{ margin: "4px 0" }}>복약 {dailySummary.medications.length}건</p>
          <p style={{ margin: "4px 0" }}>
            혈당 {dailySummary.glucoses.length}건 · 혈압 {dailySummary.vitals.length}건
          </p>
        </section>
      )}
    </div>
  );
}
