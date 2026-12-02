export type Kind = "diagnosis" | "drug";
export type Candidate = {
  kind: Kind;
  term: string;
  code?: string;
  dose?: string;
  frequency?: string;
  duration?: string;
};
export type Measurements = { systolic: string; diastolic: string; glucose: string; egfr: string };
export const emptyMeasurements: Measurements = { systolic: "", diastolic: "", glucose: "", egfr: "" };

type Column = "diagnosisName" | "diagnosisCode" | "drugName" | "drugCode" | "dose" | "frequency" | "duration";
const columns: Record<Column, RegExp> = {
  diagnosisName: /^(진단명|상병명|질병명|병명|상병)$/,
  diagnosisCode: /^(진단코드|상병코드|질병코드|질병분류기호|상병분류기호|icd-?10(?:코드)?)$/i,
  drugName: /^(약품명|약물명|의약품명|약품|처방약품명|처방의약품(?:의?명칭|명)?|의약품의명칭|제품명)$/,
  drugCode: /^(edi(?:코드)?|보험코드|약품코드|제품코드)$/i,
  dose: /^(1회량|1회투약량|1회복용량|일회투약량|1회용량|투약량|복용량|용량)$/,
  frequency: /^(1일투여횟수|1일투약횟수|1일복용횟수|1일횟수|투여횟수|복용횟수|투약횟수)$/,
  duration: /^(총투약일수|총투여일수|투약일수|투여일수|복용일수|처방일수|일수)$/,
};
const icd = /^[A-Z]\d{2}(?:\.[A-Z0-9]{1,4}|[A-Z0-9]{0,4})$/i;
const edi = /^\d{9}$/;
const visitLabel = /^(?:진료(?:일자|일시|일)|내원(?:일자|일시|일)|방문(?:일자|일시|일)|처방(?:전)?\s*(?:(?:교부|발행)\s*)?(?:일자|일시|일)|교부(?:연월일|일자|일)|검사(?:일자|일시|일)|검진(?:일자|일시|일)|건강검진일)(?![가-힣])/;
const timeLabel = /^(?:측정(?:일시|일자|일)|채혈(?:일시|일자|일)|채취(?:일시|일자|일)|검사(?:일시|일자|일)|검진(?:일시|일자|일))(?![가-힣])/;
const glucoseUnit = /mg\s*\/\s*dL/i;
const egfrUnit = /mL\s*\/\s*min\s*\/\s*1\.73\s*m(?:2|²|\^2)/i;

export function asObject(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" ? value as Record<string, unknown> : {};
}

function array(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function string(value: unknown) {
  return typeof value === "string" ? value : "";
}

function textRows(text: string) {
  return text.split(/\r?\n/).map((line) => {
    const trimmed = line.trim().replace(/^\||\|$/g, "");
    return trimmed.split(/\s*\|\s*|\t+/).map((cell) => cell.trim());
  }).filter((row) => row.some(Boolean) && !row.every((cell) => /^:?-{2,}:?$/.test(cell)));
}

function ocrGroups(data: unknown) {
  const body = asObject(data);
  const structured = array(asObject(body.document).pages).flatMap((page) =>
    array(asObject(page).contents).map((content) => {
      const block = asObject(content);
      if (block.type !== "table") return { table: false, rows: textRows(string(block.text) || string(block.content)) };
      return {
        table: true,
        rows: array(block.rows).map((row) =>
          array(row).map((cell) => (string(cell) || string(asObject(cell).text)).trim()),
        ),
      };
    }),
  ).filter(({ rows }) => rows.some((row) => row.some(Boolean)));
  if (structured.length) return structured;
  const rows = array(body.blocks).flatMap((block) => textRows(string(block) || string(asObject(block).text)));
  return [{ table: false, rows }];
}

function columnOf(label: string) {
  const compact = label.normalize("NFKC").replace(/\s+/g, "").replace(/[(:][-가-힣a-z\d/]+\)?$/i, "");
  return (Object.keys(columns) as Column[]).find((column) => columns[column].test(compact));
}

function candidate(values: Partial<Record<Column, string>>, kind: Kind): Candidate | undefined {
  const name = (kind === "drug" ? values.drugName : values.diagnosisName)?.trim() ?? "";
  const possibleCode = (kind === "drug" ? values.drugCode : values.diagnosisCode)?.trim() ?? "";
  const pattern = kind === "drug" ? edi : icd;
  const code = [possibleCode, name].find((value) => pattern.test(value));
  const term = name && !/^[-–—]+$/.test(name) ? name : code;
  if (!term || term.length > 200) return;
  const duration = values.duration?.match(/^\s*([1-9]\d{0,4})\s*(?:일)?\s*$/)?.[1];
  return {
    kind, term, code,
    ...(kind === "drug" ? { dose: values.dose?.slice(0, 50), frequency: values.frequency?.slice(0, 50), duration } : {}),
  };
}

function dateFrom(text: string) {
  const match = text.match(/\b((?:19|20)\d{2})\s*(?:[-./]|년)\s*(\d{1,2})\s*(?:[-./]|월)\s*(\d{1,2})(?!\d)\s*일?/);
  if (!match) return { date: "", rest: "" };
  const [, year, month, day] = match;
  const date = `${year}-${month.padStart(2, "0")}-${day.padStart(2, "0")}`;
  const parsed = new Date(`${date}T00:00:00Z`);
  return Number.isFinite(parsed.valueOf()) && parsed.toISOString().startsWith(date) &&
    date <= new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Seoul" }).format(new Date())
    ? { date, rest: text.slice((match.index ?? 0) + match[0].length) }
    : { date: "", rest: "" };
}

function exactDecimal(source: string, unit: RegExp) {
  const text = source.replace(unit, "").replace(/\(\s*\)/g, "").replace(/[|:]/g, " ").trim();
  return /^\d{1,7}(?:\.\d{1,3})?$/.test(text) ? text : "";
}

function collectMeasurements(line: string, found: Record<keyof Measurements, Set<string>>) {
  const normalized = line.normalize("NFKC");
  const glucose = normalized.match(/^(?:공복\s*)?(?:혈당|혈중\s*포도당|혈청\s*포도당|glucose)(?![가-힣])(.*)$/i);
  const egfr = normalized.match(/^(?:eGFR|(?:추정\s*|신\s*)?사구체\s*여과율)(?![가-힣])(.*)$/i);
  if (glucose && glucoseUnit.test(glucose[1])) {
    found.glucose.add(exactDecimal(glucose[1], glucoseUnit));
  }
  if (egfr && egfrUnit.test(egfr[1])) {
    found.egfr.add(exactDecimal(egfr[1], egfrUnit));
  }
  const pressure = normalized.match(/^(?:혈압|BP)\s*[:|]?\s*(?:\(\s*mm\s*Hg\s*\)\s*[:|]?\s*)?(\d{1,5})\s*\/\s*(\d{1,5})\s*\|?\s*(?:mm\s*Hg)?\s*$/i);
  if (pressure && /mm\s*Hg/i.test(normalized)) {
    found.systolic.add(pressure[1]);
    found.diastolic.add(pressure[2]);
  }
  const single = normalized.match(/^(수축기|이완기)\s*혈압(.*)$/);
  if (single && /mm\s*Hg/i.test(single[2])) {
    const value = exactDecimal(single[2], /mm\s*Hg/i);
    if (/^\d{1,5}$/.test(value)) found[single[1] === "수축기" ? "systolic" : "diastolic"].add(value);
  }
}

function serverCandidates(data: unknown, kind: Kind): Candidate[] {
  const fields = asObject(asObject(data).review_fields);
  return array(kind === "diagnosis" ? fields.diagnoses : fields.prescriptions).flatMap((value) => {
    const row = asObject(value);
    const rawCode = string(row.code).trim();
    const code = (kind === "diagnosis" ? icd : edi).test(rawCode) ? rawCode : undefined;
    const term = string(row.name).trim().slice(0, 200) || code;
    if (!term) return [];
    const dose = string(row.dose).slice(0, 50) || undefined;
    const frequency = string(row.frequency).slice(0, 50) || undefined;
    const duration = string(row.duration).match(/^[1-9]\d{0,4}$/)?.[0];
    return [{ kind, term, code, dose, frequency, duration }];
  });
}

export function extractMedicalOcr(data: unknown) {
  const groups = ocrGroups(data);
  const candidates = new Map<string, Candidate>();
  const dates = new Set<string>();
  const times = new Set<string>();
  const found = { systolic: new Set<string>(), diastolic: new Set<string>(), glucose: new Set<string>(), egfr: new Set<string>() };

  function add(item: Candidate | undefined) {
    if (!item) return;
    const key = JSON.stringify([item.kind, item.code || item.term, item.dose, item.frequency, item.duration]);
    if (!candidates.has(key)) candidates.set(key, item);
  }

  for (const group of groups) {
    let headers: (Column | undefined)[] = [];
    let measurementColumns: { name: number; value: number; unit: number } | undefined;
    let pendingCode: "diagnosisCode" | "drugCode" | undefined;
    for (const cells of group.rows) {
      const line = cells.join(" | ").trim();
      const compact = cells.map((cell) => cell.replace(/\s+/g, ""));
      const metricName = compact.findIndex((cell) => /^(검사항목|검사명|측정항목|항목)$/.test(cell));
      const metricValue = compact.findIndex((cell) => /^(검사결과|결과|결과값|측정값|측정결과)$/.test(cell));
      const metricUnit = compact.findIndex((cell) => cell === "단위");
      if (metricName >= 0 && metricValue >= 0) {
        measurementColumns = { name: metricName, value: metricValue, unit: metricUnit };
        headers = [];
        continue;
      }

      const headerCells = cells.map(columnOf);
      const headerCount = headerCells.filter(Boolean).length;
      const identity = headerCells.some((c) => c === "drugName" || c === "drugCode" || c === "diagnosisName" || c === "diagnosisCode");
      if (identity && headerCount >= 2) {
        headers = headerCells;
        measurementColumns = undefined;
        pendingCode = undefined;
        continue;
      }

      const split = cells.length > 1 ? cells : line.split(/\s*[:：]\s*(?=\S)/, 2);
      const field = columnOf(split[0]);
      if (field && split[1]) {
        const values = { [field]: split[1] };
        if (field === "diagnosisCode") {
          for (const code of split.slice(1).join(" ").split(/[\s,;/]+/).filter((value) => icd.test(value))) {
            add(candidate({ diagnosisCode: code }, "diagnosis"));
          }
        } else {
          add(candidate(values, "diagnosis"));
          add(candidate(values, "drug"));
        }
      } else if (pendingCode && (pendingCode === "diagnosisCode" ? icd : edi).test(line)) {
        add(candidate({ [pendingCode]: line }, pendingCode === "diagnosisCode" ? "diagnosis" : "drug"));
      } else if (headers.length && cells.length === headers.length && (group.table || cells.length > 1)) {
        const values: Partial<Record<Column, string>> = {};
        headers.forEach((header, index) => { if (header && cells[index]) values[header] = cells[index]; });
        add(candidate(values, "diagnosis"));
        add(candidate(values, "drug"));
      } else if (cells.length === 1) {
        headers = [];
      }
      pendingCode = !split[1] && (field === "diagnosisCode" || field === "drugCode") ? field : undefined;

      if (visitLabel.test(line) || timeLabel.test(line)) {
        const { date, rest } = dateFrom(line);
        if (date && visitLabel.test(line)) dates.add(date);
        const clock = rest.match(/^\s*\|?\s*(?:T\s*)?([01]?\d|2[0-3])\s*:\s*([0-5]\d)(?!\d)/);
        if (date && clock && timeLabel.test(line)) times.add(`${date}T${clock[1].padStart(2, "0")}:${clock[2]}`);
      }
      if (measurementColumns && cells[measurementColumns.name] && cells[measurementColumns.value]) {
        const metric = [measurementColumns.name, measurementColumns.value, measurementColumns.unit]
          .map((index) => cells[index]).filter(Boolean).join(" | ");
        collectMeasurements(metric, found);
      } else {
        collectMeasurements(line, found);
      }
    }
  }

  const readings = { ...emptyMeasurements };
  for (const key of Object.keys(found) as (keyof Measurements)[]) {
    if (found[key].size === 1) readings[key] = [...found[key]][0];
  }
  if (!readings.systolic || !readings.diastolic) readings.systolic = readings.diastolic = "";
  const local = [...candidates.values()];
  const merged = (["diagnosis", "drug"] as const).flatMap((kind) => {
    const server = serverCandidates(data, kind);
    return server.length ? server : local.filter((row) => row.kind === kind);
  });
  const serverDate = string(asObject(asObject(data).review_fields).visit_date);
  return {
    text: groups.flatMap(({ rows }) => rows.map((row) => row.join(" | "))).join("\n").trim(),
    candidates: merged.slice(0, 30),
    readings,
    visitDate: dates.size === 1 ? [...dates][0] : dates.size === 0 ? dateFrom(serverDate).date : "",
    measuredAt: times.size === 1 ? [...times][0] : "",
  };
}
