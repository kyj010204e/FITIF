export type GlucosePoint = {
  timestamp: number;
  glucose: number;
};

const MAX_READINGS = 500;

export const glucoseReadingPaths = ["/api/glucose/readings", "/api/cgm/readings"] as const;

function parsePoints(data: unknown) {
  const body = data as Record<string, unknown> | null;
  const rows = Array.isArray(data)
    ? data
    : body?.readings ?? body?.items ?? body?.data ?? body?.results;

  if (!Array.isArray(rows)) {
    throw new Error("혈당 기록 응답 형식을 확인해 주세요.");
  }

  const points = rows.flatMap((row) => {
    if (
      typeof row?.measured_at !== "string" ||
      !["number", "string"].includes(typeof row?.glucose_mg_dl)
    ) {
      return [];
    }

    const timestamp = Date.parse(row.measured_at);
    const glucose = Number(row.glucose_mg_dl);
    return Number.isFinite(timestamp) && Number.isFinite(glucose) && glucose > 0
      ? [{ timestamp, glucose }]
      : [];
  });
  return { points, count: rows.length };
}

export async function fetchPeriodPoints<Point extends { timestamp: number }>(
  fetchPoints: (path: string) => Promise<{ points: Point[]; count: number }>,
  path: string, start: number, end: number,
): Promise<Point[]> {
  const params = new URLSearchParams({
    start_at: new Date(start).toISOString(),
    end_at: new Date(end).toISOString(),
    limit: String(MAX_READINGS),
  });
  const { points, count } = await fetchPoints(`${path}?${params}`);
  const inRange = points.filter(({ timestamp }) => timestamp >= start && timestamp < end);

  if (count < MAX_READINGS) return inRange;

  // API 응답이 조회 한도까지 차면 해당 구간을 나눠 기간 평균 누락을 막는다.
  const middle = start + Math.floor((end - start) / 2);
  if (middle === start || inRange.length !== points.length) {
    throw new Error("측정 기록을 지정한 기간으로 모두 가져올 수 없어요.");
  }
  const earlier = await fetchPeriodPoints(fetchPoints, path, start, middle);
  const later = await fetchPeriodPoints(fetchPoints, path, middle, end);
  return [...earlier, ...later];
}

export async function loadGlucosePoints(
  token: string,
  path: (typeof glucoseReadingPaths)[number],
  range: { start: number; end: number } | undefined,
  signal: AbortSignal,
) {
  async function fetchPoints(path: string) {
    const response = await fetch(path, {
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
      signal,
    });

    if (!response.ok) {
      throw new Error(`혈당 조회 실패 (${response.status})`);
    }

    return parsePoints(await response.json());
  }

  return range
    ? fetchPeriodPoints(fetchPoints, path, range.start, range.end)
    : (await fetchPoints(`${path}?limit=20`)).points;
}
