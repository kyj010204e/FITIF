export class ApiError extends Error {
  readonly status: number;

  constructor(status: number) {
    super(status === 401 ? "로그인이 만료되었습니다. 다시 로그인해 주세요."
      : status === 403 ? "사용 권한 또는 확인 시간이 지났습니다. 다시 요청해 주세요."
      : status === 404 ? "기록을 찾을 수 없습니다."
      : status === 422 ? "입력한 수치, 단위와 측정 시각을 다시 확인해 주세요."
      : "서버에 연결하거나 요청을 처리할 수 없습니다.");
    this.status = status;
  }
}

export async function patientRequest<T>(token: string, path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(path, {
    ...options,
    cache: "no-store",
    headers: { Authorization: "Bearer " + token, ...(options.body ? {"Content-Type": "application/json"} : {}) },
  });
  if (!response.ok) throw new ApiError(response.status);
  return response.status === 204 ? undefined as T : response.json();
}

export function errorMessage(error: unknown) {
  return error instanceof ApiError ? error.message : "연결 상태를 확인한 뒤 다시 시도해 주세요.";
}

export const RECORDS_CHANGED = "fitif-measurement-saved";
