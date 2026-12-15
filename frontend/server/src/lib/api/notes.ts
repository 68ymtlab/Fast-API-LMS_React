import apiClient from "@/lib/api/apiClient";
import type {
  NoteUploadResponse,
  Block,
  SideBlock,
  ImageInfo,
  SolutionEvaluation,
  ProblemEvaluation,
  ReEvaluateResult,
} from "@/types/api/notes";

// ---- ノートの処理待ちの列 ----
// アップロードすると、すぐ「受け付けました」が返り、変換・採点は裏で1件ずつ行われる。
// status: queued(待機中) / processing(処理中) / done(完了) / failed(失敗)
export type NoteJobStatus = "queued" | "processing" | "done" | "failed";

export type NoteJob = {
  id: number;
  status: NoteJobStatus;
  filename: string | null;
  error: string | null;              // 学生に見せる失敗の理由
  note_record_id: number | null;     // 完了したら、履歴の番号が入る
  queued_at: string;
  ahead: number | null;              // 自分より前にいる件数(処理中の1件を含む)
  eta_seconds: number | null;        // 終わるまでの目安(秒)
};

export async function uploadNoteFile(file: File): Promise<NoteJob> {
  const form = new FormData();
  form.append("file", file);
  const res = await apiClient.post<NoteJob>("/notes/upload", form, {
    headers: { "Content-Type": "multipart/form-data" },
  });
  return res.data;
}

// 自分のノートの状況(待機中・処理中はすべて、完了・失敗は最近のもの)
export async function fetchNoteJobs(): Promise<NoteJob[]> {
  const res = await apiClient.get<NoteJob[]>("/notes/jobs");
  return res.data;
}

// 失敗したノートを、列の最後に並び直す
export async function retryNoteJob(id: number): Promise<NoteJob> {
  const res = await apiClient.post<NoteJob>(`/notes/jobs/${id}/retry`);
  return res.data;
}

// 待機中のノートの取り消し・終わった表示の消去(完了したノートの履歴は消えない)
export async function deleteNoteJob(id: number): Promise<void> {
  await apiClient.delete(`/notes/jobs/${id}`);
}

// 履歴に保存されたノートの元の画像
export async function fetchNoteImage(recordId: number): Promise<Blob> {
  const res = await apiClient.get(`/notes/history/${recordId}/image`, { responseType: "blob" });
  return res.data as Blob;
}

export type UpdateNoteBlock = {
  tag: string;
  text: string;
  box: [number, number, number, number];
};

export async function updateNoteDocument(
  documentId: string,
  blocks: UpdateNoteBlock[]
): Promise<void> {
  await apiClient.put(`/notes/documents/${documentId}`, { blocks });
}

export type NoteRecord = {
  id: number;
  user_id: number;
  document_id: string;
  upload_id: string;
  title: string | null;
  unit: string | null;
  markdown: string | null;
  feedback: string | null;
  blocks: Block[] | null;
  side_blocks: SideBlock[] | null;
  solution_evaluations: SolutionEvaluation[] | null;
  problem_evaluations: ProblemEvaluation[] | null;
  unit_tags?: string[] | null;
  error_tags?: string[] | null;
  image_url: string | null;
  created_at: string;
  updated_at: string;
};

export async function fetchNoteHistory(): Promise<NoteRecord[]> {
  const res = await apiClient.get<NoteRecord[]>("/notes/history");
  return res.data;
}

export async function fetchNoteRecord(id: number): Promise<NoteRecord> {
  const res = await apiClient.get<NoteRecord>(`/notes/history/${id}`);
  return res.data;
}

export async function deleteNoteRecord(id: number): Promise<void> {
  await apiClient.delete(`/notes/history/${id}`);
}

export async function reEvaluateNoteDocument(
  documentId: string,
  blocks: UpdateNoteBlock[]
): Promise<ReEvaluateResult> {
  const res = await apiClient.put(`/notes/documents/${documentId}/re-evaluate`, { blocks });
  return res.data;
}

export type DashboardData = {
  total_notes: number;
  accuracy: number;
  total_problems: number;
  correct_problems: number;
  error_tag_ranking: [string, number][];
  unit_tag_ranking: [string, number][];
  recent_notes: {
    id: number;
    title: string;
    created_at: string;
    unit_tags: string[];
    error_tags: string[];
    correct: number;
    total: number;
  }[];
  timeline: {
    date: string;
    accuracy: number;
    note_title: string;
  }[];
  recommended_questions: RecommendQuestion[];
};

export async function fetchDashboard(): Promise<DashboardData> {
  const res = await apiClient.get<DashboardData>("/notes/dashboard");
  return res.data;
}

// 推薦される演習問題。question_type は mcq / numeric / multiple_numeric のどれか(記述式は出さない)
export type RecommendQuestion = {
  id: number;
  title: string;
  question_type: string;
  difficulty: number | null;
  question: string;
  answer: string;
  content_data: Record<string, unknown>;   // 選択肢・正解・許容誤差・ヒント・解説
  matched_tags: string[];                  // この問題が選ばれた理由のタグ
};

export async function fetchRecommendQuestions(
  unitTags: string[],
  errorTags: string[]
): Promise<RecommendQuestion[]> {
  const res = await apiClient.post<RecommendQuestion[]>("/notes/recommend", {
    unit_tags: unitTags,
    error_tags: errorTags,
  });
  return res.data;
}

// ---- 管理者用: 学生のノートの閲覧(閲覧のみ) ----
export type AdminStudent = {
  id: number;
  username: string | null;
  display_name: string | null;
  email: string;
  student_number: string | null;
  department: string | null;
  grade: number | null;
  class_number: string | null;
};

export type AdminNoteListItem = {
  id: number;
  document_id: string;
  title: string | null;
  created_at: string;
  unit_tags: string[];
  error_tags: string[];
  summary: { total: number; ok: number; ng: number; unknown: number };
  student: AdminStudent;
};

export type AdminNoteList = { items: AdminNoteListItem[]; total: number; limit: number; offset: number };

export type AdminNoteRecord = NoteRecord & { student: AdminStudent };

export function studentLabel(s: AdminStudent): string {
  return s.display_name || s.username || s.email;
}

export async function fetchAdminNotes(params: {
  q?: string;
  limit?: number;
  offset?: number;
}): Promise<AdminNoteList> {
  const res = await apiClient.get<AdminNoteList>("/admin/notes", { params });
  return res.data;
}

export async function fetchAdminNote(id: number): Promise<AdminNoteRecord> {
  const res = await apiClient.get<AdminNoteRecord>(`/admin/notes/${id}`);
  return res.data;
}

// 型の定義は @/types/api/notes にまとめた。これまでどおり、こちらからも読み込める
export type {
  Block,
  SideBlock,
  ImageInfo,
  SolutionEvaluation,
  ProblemEvaluation,
  NoteUploadResponse,
  ReEvaluateResult,
};

// ---- 日時 ----
// サーバーが返す日時は UTC で、タイムゾーンの印(Z や +00:00)が付かないことがある(例: "2026-12-15T06:00:00")。
// そのまま new Date() に渡すと、ブラウザは手元の時刻と解釈し、日本では9時間ずれて表示される。
// 印が無い文字列は UTC として読む。画面で日時を表示するときは、new Date の代わりにこれを使う。
export function parseApiDate(value: string | null | undefined): Date {
  if (!value) return new Date(Number.NaN);
  const s = value.trim();
  // 日付だけ("2026-12-15")は、時刻が無いのでそのまま
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return new Date(`${s}T00:00:00`);
  const iso = s.includes("T") ? s : s.replace(" ", "T");
  const hasTimeZone = /(Z|[+-]\d{2}(:?\d{2})?)$/i.test(iso.slice(10));
  return new Date(hasTimeZone ? iso : `${iso}Z`);
}