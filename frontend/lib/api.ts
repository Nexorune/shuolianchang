export type Practice = {
  id: string;
  scenario_type: string;
  title: string;
  audience: string;
  goal: string;
  target_duration_seconds: number;
  required_points: string[];
  assist_mode: string;
  status: string;
  created_at: string;
};

export type Assist = {
  event_id: string;
  structure_question: string | null;
  keywords: string[];
  example_sentence: string | null;
};

export type Recording = {
  id: string;
  practice_id: string;
  mime_type: string;
  size_bytes: number;
  duration_seconds: number;
  retain_audio: boolean;
  status: string;
  created_at: string;
};

export type AnalysisJob = {
  id: string;
  recording_id: string;
  provider: string;
  status: "queued" | "processing" | "completed" | "failed";
  error_code: string | null;
  error_message: string | null;
  feedback_id: string | null;
};

export type FeedbackItem = {
  title: string;
  detail: string;
  action: string | null;
  evidence: { start_seconds: number | null; quote: string } | null;
};

export type Feedback = {
  id: string;
  analysis_job_id: string;
  transcript: Array<{
    start_seconds: number;
    end_seconds: number;
    text: string;
    confidence: number | null;
  }>;
  content: {
    summary: string;
    completion: Record<string, unknown>;
    strengths: FeedbackItem[];
    improvements: FeedbackItem[];
    next_practice: string;
    dimensions: Array<{
      dimension: string;
      level: number | null;
      confidence: number;
      note: string;
    }>;
  };
  provider: string;
  model: string;
  prompt_version: string;
  created_at: string;
};

export type LatestReport = {
  feedback_id: string;
  practice_id: string;
  duration_seconds: number;
};

type ErrorPayload = { error?: { code?: string; message?: string } };

export class ApiError extends Error {
  code: string;
  status: number;

  constructor(code: string, message: string, status: number) {
    super(message);
    this.code = code;
    this.status = status;
  }
}

const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000/api/v1";

export function getClientId(): string {
  const key = "expression-coach-client-id";
  const existing = window.localStorage.getItem(key);
  if (existing) return existing;
  const next = window.crypto.randomUUID();
  window.localStorage.setItem(key, next);
  return next;
}

async function apiRequest(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers);
  headers.set("X-Client-Id", getClientId());
  if (init.body && !(init.body instanceof FormData)) headers.set("Content-Type", "application/json");
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, { ...init, headers });
  } catch {
    throw new ApiError("NETWORK_ERROR", "无法连接本地服务，请确认后端已启动。", 0);
  }
  if (!response.ok) {
    const payload = (await response.json().catch(() => ({}))) as ErrorPayload;
    throw new ApiError(
      payload.error?.code ?? "REQUEST_FAILED",
      payload.error?.message ?? "请求未能完成，请重试。",
      response.status,
    );
  }
  return response;
}

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await apiRequest(path, init);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export async function apiFetchBlob(path: string, init: RequestInit = {}): Promise<Blob> {
  return (await apiRequest(path, init)).blob();
}
