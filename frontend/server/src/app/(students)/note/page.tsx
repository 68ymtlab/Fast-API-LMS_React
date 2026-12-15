"use client";

import { useEffect, useRef, useState, type ChangeEvent } from "react";
import { ImagePlus, Sparkles, ThumbsUp, Lightbulb, ArrowRight, History, BarChart2, BookOpen, Plus, X, Info, RotateCw, Clock } from "lucide-react";
import { Alert, AlertTitle, AlertDescription } from "@/components/ui/alert";
import { NoteBook } from "@/components/students/NoteBook";
import { MathJax, MathJaxSetup } from "@/components/shared/MathJax";
import {
  uploadNoteFile,
  fetchNoteJobs,
  retryNoteJob,
  deleteNoteJob,
  fetchNoteRecord,
  fetchNoteImage,
  fetchRecommendQuestions,
  type NoteJob,
  type NoteRecord,
  type RecommendQuestion,
  type ReEvaluateResult,
} from "@/lib/api/notes";
import type { Block, SideBlock, SolutionEvaluation, ProblemEvaluation } from "@/types/api/notes";
import { useRouter } from "next/navigation";
import TcAccessTime from "@/components/tc_access_time";
import { PracticeQuestion } from "@/components/students/PracticeQuestion";


function parseFeedback(feedback: string) {
  const praiseMatch1 = feedback.match(/【よくできました】\s*([\s\S]*?)(?=【発展チャレンジ】|$)/);
  const nextMatch1   = feedback.match(/【発展チャレンジ】\s*([\s\S]*?)$/);
  const praiseMatch2 = feedback.match(/【ここまでは完璧】\s*([\s\S]*?)(?=【ここを見直そう】|$)/);
  const hintMatch2   = feedback.match(/【ここを見直そう】\s*([\s\S]*?)(?=【次の一手】|$)/);
  const nextMatch2   = feedback.match(/【次の一手】\s*([\s\S]*?)$/);
  const praiseMatch3 = feedback.match(/【称賛・共感】\s*([\s\S]*?)(?=【分析・ヒント】|$)/);
  const hintMatch3   = feedback.match(/【分析・ヒント】\s*([\s\S]*?)(?=【次への一歩】|$)/);
  const nextMatch3   = feedback.match(/【次への一歩】\s*([\s\S]*?)$/);
  return {
    praise: (praiseMatch1?.[1] ?? praiseMatch2?.[1] ?? praiseMatch3?.[1] ?? "").trim(),
    hint:   (hintMatch2?.[1]   ?? hintMatch3?.[1]   ?? "").trim(),
    next:   (nextMatch1?.[1]   ?? nextMatch2?.[1]   ?? nextMatch3?.[1]   ?? "").trim(),
  };
}

function FeedbackPanel({ feedback, correctCount, totalCount }: {
  feedback: string;
  correctCount?: number;
  totalCount?: number;
}) {
  const { praise, hint, next } = parseFeedback(feedback);
  const defaultTab = hint ? "hint" : "praise";
  const [activeTab, setActiveTab] = useState<"praise" | "hint" | "next">(defaultTab);

  const tabs = [
    {
      key: "praise" as const,
      text: praise,
      icon: (active: boolean) => <ThumbsUp size={13} className={active ? "text-emerald-500" : "text-slate-400"} />,
      label: hint ? "ここまでは完璧" : "よくできました",
      activeColor: "border-sky-500 text-sky-600",
    },
    {
      key: "hint" as const,
      text: hint,
      icon: (active: boolean) => <Lightbulb size={13} className={active ? "text-amber-500" : "text-slate-400"} />,
      label: "ここを見直そう",
      activeColor: "border-sky-500 text-sky-600",
    },
    {
      key: "next" as const,
      text: next,
      icon: (active: boolean) => <ArrowRight size={13} className={active ? "text-sky-500" : "text-slate-400"} />,
      label: hint ? "次の一手" : "発展チャレンジ",
      activeColor: "border-sky-500 text-sky-600",
    },
  ].filter(t => t.text);

  const active = tabs.find(t => t.key === activeTab) ?? tabs[0];

  return (
    <div className="rounded-2xl border border-slate-200/90 bg-white shadow-sm overflow-hidden">
      <div className="px-5 py-3 border-b border-slate-100 bg-gradient-to-r from-slate-50 to-white flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Sparkles size={14} className="text-sky-500" />
          <span className="text-sm font-semibold text-slate-800">AIフィードバック</span>
        </div>
        {totalCount !== undefined && (
          <span className="text-xs text-slate-400">{correctCount}/{totalCount} 問正解</span>
        )}
      </div>
      <div className="flex border-b border-slate-100">
        {tabs.map(tab => (
          <button
            key={tab.key}
            type="button"
            onClick={() => setActiveTab(tab.key)}
            className={`flex items-center gap-1.5 px-4 py-3 text-sm font-medium border-b-2 transition-colors ${
              activeTab === tab.key
                ? tab.activeColor
                : "border-transparent text-slate-400 hover:text-slate-600"
            }`}
          >
            {tab.icon(activeTab === tab.key)}
            {tab.label}
          </button>
        ))}
      </div>
      {active && (
        <div className="px-6 py-5">
          <div className="text-sm text-slate-700 leading-loose">
            <MathJaxSetup>
              <MathJax text={active.text} protectMath />
            </MathJaxSetup>
          </div>
        </div>
      )}
    </div>
  );
}

// ─────────────────────────────────────────────
// 複数のノートを、サーバーの処理待ちの列に入れて解析する
//   画面 → (1人3枚まで送る) → サーバーの列 → 1件ずつ変換・採点 → 履歴に保存
//   送ったあとは、ページを離れても解析は続く。戻ってきたら、状況を読み直す。
// ─────────────────────────────────────────────

// ready    : 選んだだけ(まだ解析を始めていない)
// waiting  : 解析を始めたが、まだ送っていない(1人3枚までのため、順番に送る)
// sending  : 送っている
// queued   : サーバーの列で、順番を待っている
// analyzing: 解析中
// done     : 完了
// error    : 失敗
type ItemStatus = "ready" | "waiting" | "sending" | "queued" | "analyzing" | "done" | "error";

// 失敗の種類
//   "send"  : 送れなかった(手元に画像があるので、送り直せる)
//   "failed": サーバーでの解析に失敗した(サーバーで、やり直せる)
//   "empty" : 解析は終わったが、変換結果が空だった
//   "load"  : 解析は終わったが、結果を読み込めなかった(読み込み直せる)
type ErrorKind = "send" | "failed" | "empty" | "load";

// 1枚分の変換結果(画面に出すのに使う分だけ)
type NoteResult = {
  documentId: string;
  markdown: string;
  blocks: Block[];
  sideBlocks: SideBlock[];
};

type NoteItem = {
  id: string;
  file: File | null;          // 前に送ったノート(ページを開き直したとき)は、手元に画像がない
  name: string;
  previewUrl: string | null;
  status: ItemStatus;
  jobId: number | null;       // サーバーの列の番号
  recordId: number | null;    // 完了したノートの、履歴の番号
  ahead: number | null;       // 前にいる件数
  etaSeconds: number | null;  // 終わるまでの目安(秒)
  result: NoteResult | null;
  solutionEvaluations: SolutionEvaluation[];
  problemEvaluations: ProblemEvaluation[];
  feedback: string | null;
  unitTags: string[];
  errorTags: string[];
  recommendQuestions: RecommendQuestion[];
  error: string | null;
  errorDetail: string | null;   // 技術的な詳細(HTTPの番号など)。小さく見せる
  errorKind: ErrorKind | null;
};

const STATUS_LABEL: Record<ItemStatus, string> = {
  ready: "準備完了",
  waiting: "送信待ち",
  sending: "送信中",
  queued: "順番待ち",
  analyzing: "解析中",
  done: "完了",
  error: "失敗",
};

// 1人が同時にサーバーの列に入れられる枚数(サーバー側の MAX_ACTIVE_JOBS と同じ)
const MAX_ACTIVE_JOBS = 3;
// 状況を見に行く間隔(ミリ秒)
const POLL_MS = 3000;

const EMPTY_RESULT_MESSAGE = "ノートから読み取れた内容がありませんでした。";
const JOB_FAILED_MESSAGE = "AIでの処理に失敗しました。もう一度お試しください。";

const ACTIVE: ItemStatus[] = ["sending", "queued", "analyzing"];
const isActive = (it: NoteItem) => ACTIVE.includes(it.status);
const isBusy = (it: NoteItem) => it.status === "waiting" || isActive(it);

function blankItem(name: string): NoteItem {
  return {
    id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    file: null,
    name,
    previewUrl: null,
    status: "ready",
    jobId: null,
    recordId: null,
    ahead: null,
    etaSeconds: null,
    result: null,
    solutionEvaluations: [],
    problemEvaluations: [],
    feedback: null,
    unitTags: [],
    errorTags: [],
    recommendQuestions: [],
    error: null,
    errorDetail: null,
    errorKind: null,
  };
}

function makeItem(file: File): NoteItem {
  return { ...blankItem(file.name), file, previewUrl: URL.createObjectURL(file) };
}

// サーバーの状況を、1枚分の表示に反映する
function applyJob(it: NoteItem, job: NoteJob): NoteItem {
  const base = { ...it, jobId: job.id, ahead: job.ahead, etaSeconds: job.eta_seconds };
  switch (job.status) {
    case "queued":
      return { ...base, status: "queued" };
    case "processing":
      return { ...base, status: "analyzing" };
    case "done":
      // 空の結果と分かったものは、失敗の表示のままにする
      if (it.errorKind === "empty") return it;
      return { ...base, status: "done", recordId: job.note_record_id, error: null, errorDetail: null, errorKind: null };
    case "failed":
      return { ...base, status: "error", error: job.error || JOB_FAILED_MESSAGE, errorDetail: null, errorKind: "failed" };
  }
}

// 「約◯分」
function formatEta(sec: number | null): string | null {
  if (sec == null) return null;
  return `約${Math.max(1, Math.round(sec / 60))}分`;
}

// 通信の失敗を、学生に分かる文にする(技術的な詳細は別に返す)
function describeError(e: unknown): { message: string; detail: string; status: number } {
  const raw = e instanceof Error ? e.message : "";
  const info = e as { response?: { status?: number; data?: { detail?: unknown } }; code?: string } | null;
  const status = info?.response?.status ?? Number(/status code (\d{3})/.exec(raw)?.[1] ?? 0);
  const code = info?.code;
  const serverDetail = typeof info?.response?.data?.detail === "string" ? info.response.data.detail : "";
  const detail = [status ? `HTTP ${status}` : null, code ?? null, raw || null]
    .filter((v, i, a): v is string => !!v && a.indexOf(v) === i)
    .join(" / ");

  const isJa = (t: string) => /[぀-ヿ一-鿿]/.test(t);
  let message: string;
  if (serverDetail && isJa(serverDetail) && (status === 429 || status === 503 || status === 413 || status === 415)) {
    message = serverDetail;   // 3枚まで・AI停止中など、サーバーが日本語で説明したものは、そのまま見せる
  } else if (status === 502 || status === 503 || status === 504) {
    message = "サーバーが混み合っているか、一時的に止まっています。しばらくしてから、もう一度お試しください。";
  } else if (status === 413) {
    message = "画像が大きすぎます。小さくして、もう一度お試しください。";
  } else if (status === 401 || status === 403) {
    message = "ログインの有効期限が切れた可能性があります。ページを読み込み直すか、ログインし直してください。";
  } else if (status === 408 || code === "ECONNABORTED" || code === "ETIMEDOUT") {
    message = "送信に時間がかかりすぎて、途中で止まりました。もう一度お試しください。";
  } else if (!status && (code === "ERR_NETWORK" || /network error/i.test(raw))) {
    message = "通信が途中で切れました。ネットワークを確認して、もう一度お試しください。";
  } else if (serverDetail && isJa(serverDetail)) {
    message = serverDetail;
  } else if (isJa(raw)) {
    message = raw;   // すでに日本語で書かれた説明は、そのまま見せる
  } else {
    message = "解析中に問題が起きました。もう一度お試しください。続くときは、時間をおいてお試しください。";
  }
  return { message, detail, status };
}

// 履歴に保存された結果が空かどうか(文章もブロックも、1つも読み取れていない)
function isEmptyRecord(rec: NoteRecord): boolean {
  const hasText = (rec.markdown ?? "").trim().length > 0;
  const hasBlocks = (rec.blocks ?? []).length > 0;
  const hasSideBlocks = (rec.side_blocks ?? []).length > 0;
  return !hasText && !hasBlocks && !hasSideBlocks;
}

// ── PDF を1ページずつの画像にする(ブラウザの中で行う) ──────────
const MAX_PDF_PAGES = 30;       // 1つのPDFから取り出す最大ページ数
const PDF_TARGET_LONG_SIDE = 2800; // 取り出す画像の長辺(px)。手書きの数式が読める細かさ

const isPdf = (f: File) => f.type === "application/pdf" || /\.pdf$/i.test(f.name);

// 受け付ける形式。サーバーが読めるのは JPEG / PNG / WebP(と、PDF を画像にしたもの)だけ。
// accept をこれだけにすると、iPhone は HEIC の写真を、選ぶときに自動で JPEG にしてくれる
const FILE_ACCEPT = "image/jpeg,image/png,image/webp,application/pdf,.pdf";
const isSupportedImage = (f: File) =>
  ["image/jpeg", "image/png", "image/webp"].includes(f.type) ||
  (f.type === "" && /\.(jpe?g|png|webp)$/i.test(f.name));

async function pdfToImageFiles(
  file: File,
  onProgress: (done: number, total: number) => void,
): Promise<{ files: File[]; truncated: boolean }> {
  // サーバー側の描画で壊れないよう、使うときに読み込む
  const pdfjs = await import("pdfjs-dist");
  pdfjs.GlobalWorkerOptions.workerSrc = new URL(
    "pdfjs-dist/build/pdf.worker.min.mjs",
    import.meta.url,
  ).toString();

  const pdf = await pdfjs.getDocument({ data: await file.arrayBuffer() }).promise;
  const total = Math.min(pdf.numPages, MAX_PDF_PAGES);
  const base = file.name.replace(/\.pdf$/i, "");
  const out: File[] = [];
  for (let n = 1; n <= total; n++) {
    const page = await pdf.getPage(n);
    const v1 = page.getViewport({ scale: 1 });
    const scale = Math.min(4, PDF_TARGET_LONG_SIDE / Math.max(v1.width, v1.height));
    const viewport = page.getViewport({ scale });
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(viewport.width);
    canvas.height = Math.round(viewport.height);
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("画像の変換に失敗しました。");
    ctx.fillStyle = "#ffffff"; // 透明な背景は白にする
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    await page.render({ canvasContext: ctx, viewport }).promise;
    const blob = await new Promise<Blob | null>(resolve => canvas.toBlob(resolve, "image/png"));
    if (!blob) throw new Error("画像の変換に失敗しました。");
    out.push(new File([blob], `${base}_p${String(n).padStart(2, "0")}.png`, { type: "image/png" }));
    page.cleanup();
    onProgress(n, total);
  }
  const truncated = pdf.numPages > total;
  await pdf.destroy();
  return { files: out, truncated };
}

// ファイル名の数字を数として並べる(page2 < page10)
function sortByName(files: File[]): File[] {
  return [...files].sort((a, b) => a.name.localeCompare(b.name, "ja", { numeric: true }));
}

// 対応するノートの形(✓)と、対応しない形(✕)の小さな図
function LayoutExample({ ok }: { ok: boolean }) {
  const q = "#38bdf8";   // 問題の行
  const line = "#cbd5e1"; // 式の行
  return (
    <figure className="m-0 flex flex-col items-center gap-1">
      <svg width="132" height="104" viewBox="0 0 132 104" role="img"
        aria-label={ok ? "上から下へ1列に書かれたノート" : "左右2列などに書かれたノート"}>
        <rect x="1" y="1" width="130" height="102" rx="6" fill="#ffffff" stroke="#94a3b8" />
        {ok ? (
          <>
            <rect x="14" y="12" width="56" height="6" rx="3" fill={q} />
            <rect x="14" y="26" width="84" height="5" rx="2.5" fill={line} />
            <rect x="14" y="38" width="70" height="5" rx="2.5" fill={line} />
            <rect x="14" y="50" width="48" height="5" rx="2.5" fill={line} />
            <rect x="14" y="64" width="56" height="6" rx="3" fill={q} />
            <rect x="14" y="78" width="78" height="5" rx="2.5" fill={line} />
            <rect x="14" y="90" width="58" height="5" rx="2.5" fill={line} />
            <path d="M118 22 v62" stroke="#16a34a" strokeWidth="2" strokeLinecap="round" />
            <path d="M113 78 l5 7 l5 -7" fill="none" stroke="#16a34a" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
          </>
        ) : (
          <>
            <rect x="10" y="12" width="40" height="6" rx="3" fill={q} />
            <rect x="10" y="26" width="48" height="5" rx="2.5" fill={line} />
            <rect x="10" y="38" width="36" height="5" rx="2.5" fill={line} />
            <rect x="10" y="50" width="44" height="5" rx="2.5" fill={line} />
            <rect x="72" y="12" width="40" height="6" rx="3" fill={q} />
            <rect x="72" y="26" width="46" height="5" rx="2.5" fill={line} />
            <rect x="72" y="38" width="34" height="5" rx="2.5" fill={line} />
            <rect x="72" y="50" width="42" height="5" rx="2.5" fill={line} />
            <rect x="26" y="70" width="30" height="5" rx="2.5" fill={line} transform="rotate(-8 41 72)" />
            <rect x="74" y="82" width="38" height="5" rx="2.5" fill={line} transform="rotate(6 93 84)" />
            <path d="M66 8 v92" stroke="#dc2626" strokeWidth="1.5" strokeDasharray="3 3" />
          </>
        )}
      </svg>
      <figcaption className={`text-[11px] font-semibold ${ok ? "text-emerald-700" : "text-red-600"}`}>
        {ok ? "✓ 上から下へ順番に" : "✕ 左右に分けて・あちこちに"}
      </figcaption>
    </figure>
  );
}

// 「AIの採点は間違えることがある」を示す小さな図(○の行と、確かめてほしい「?」の行)
function AiCaveatExample() {
  const line = "#cbd5e1";
  return (
    <figure className="m-0 flex flex-col items-center gap-1">
      <svg width="132" height="104" viewBox="0 0 132 104" role="img" aria-label="採点の結果に、確かめてほしい行(?)がある例">
        <rect x="1" y="1" width="130" height="102" rx="6" fill="#ffffff" stroke="#94a3b8" />
        <rect x="14" y="14" width="62" height="5" rx="2.5" fill={line} />
        <circle cx="104" cy="16.5" r="7" fill="none" stroke="#16a34a" strokeWidth="2" />
        <rect x="14" y="38" width="70" height="5" rx="2.5" fill={line} />
        <circle cx="104" cy="40.5" r="7" fill="none" stroke="#16a34a" strokeWidth="2" />
        <rect x="14" y="62" width="54" height="5" rx="2.5" fill={line} />
        <circle cx="104" cy="64.5" r="8" fill="#fef3c7" stroke="#d97706" strokeWidth="1.5" />
        <text x="104" y="69" textAnchor="middle" fontSize="12" fontWeight="700" fill="#b45309">?</text>
        <rect x="14" y="86" width="64" height="5" rx="2.5" fill={line} />
        <circle cx="104" cy="88.5" r="7" fill="none" stroke="#16a34a" strokeWidth="2" />
      </svg>
      <figcaption className="text-[11px] font-semibold text-amber-700">? は、確かめてほしい所</figcaption>
    </figure>
  );
}

// 使う前に知っておいてほしい2点(書き方・AIの採点は間違えることがある)と、その他の注意
function LimitationsNote() {
  const others = [
    "手書きの文字を読み間違えることがあります。式が違って見えたら、編集して「保存して再評価」を押してください。",
    "行列式・逆行列・微分など、対応している単元以外はAIの推定による採点です。各問題の「計算で確認」「AIの推定」は、その根拠を示しています。",
    "証明問題と手書きのグラフは採点できません。",
    "複数ページのノートは、1ページずつ別々に採点されます。",
    "解析は、全員のノートを1枚ずつ順番に行います。混んでいるときは、待ち時間が長くなります。送ったあとは、ページを離れても解析は続き、結果は履歴に保存されます。",
  ];
  return (
    <div className="space-y-3">
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="rounded-2xl border border-emerald-200/80 bg-emerald-50/50 px-5 py-4">
          <p className="text-sm font-semibold text-emerald-900 mb-3">ノートは「上から下へ1列に」書く</p>
          <div className="flex items-start gap-4 flex-wrap">
            <LayoutExample ok />
            <LayoutExample ok={false} />
          </div>
          <p className="mt-3 text-[12px] leading-relaxed text-emerald-900/80">
            左右に分けたり、あちこちに書き込んだりすると、順序を読み違えることがあります。
          </p>
        </div>
        <div className="rounded-2xl border border-amber-200/80 bg-amber-50/60 px-5 py-4">
          <p className="flex items-center gap-2 text-sm font-semibold text-amber-900 mb-3">
            <Info size={15} className="text-amber-600" />AIの採点は、間違えることがあります
          </p>
          <div className="flex items-start gap-4 flex-wrap">
            <AiCaveatExample />
            <p className="flex-1 min-w-[150px] text-[13px] leading-relaxed text-amber-900/90">
              文字の読み取りも、採点も、AIによる推定です。結果は参考にして、自分でも確かめてください。
            </p>
          </div>
          <p className="mt-3 text-[12px] leading-relaxed text-amber-900/70">
            おかしいと思ったら、式を直して「保存して再評価」を押せます。
          </p>
        </div>
      </div>
      <details className="rounded-xl border border-slate-200 bg-white px-4 py-2.5 text-[13px] text-slate-600">
        <summary className="cursor-pointer select-none text-xs font-medium text-slate-500">その他の注意</summary>
        <ul className="mt-2 mb-1 space-y-1 list-disc pl-5 leading-relaxed">
          {others.map(t => <li key={t}>{t}</li>)}
        </ul>
      </details>
    </div>
  );
}

// 元の画像(前に送ったノートで、まだ読み込めていないときは、灰色の枠)
function Thumb({ url, alt, className }: { url: string | null; alt: string; className: string }) {
  if (!url) return <div className={`${className} bg-slate-100`} aria-hidden />;
  // eslint-disable-next-line @next/next/no-img-element
  return <img src={url} alt={alt} className={`${className} object-cover`} />;
}

function AnalyzingView({ previewUrl, etaSeconds }: { previewUrl: string | null; etaSeconds: number | null }) {
  const [step, setStep] = useState(0);
  useEffect(() => {
    const t1 = setTimeout(() => setStep(1), 12000);
    const t2 = setTimeout(() => setStep(2), 16000);
    const t3 = setTimeout(() => setStep(3), 19000);
    return () => { clearTimeout(t1); clearTimeout(t2); clearTimeout(t3); };
  }, []);
  const eta = formatEta(etaSeconds);
  return (
    <div className="flex justify-center animate-in fade-in-0 duration-300">
      <div className="w-full max-w-lg rounded-2xl border border-slate-200/90 bg-white shadow-sm p-8">
        <div className="relative w-44 h-56 mx-auto mb-8 rounded-xl overflow-hidden shadow-lg">
          <Thumb url={previewUrl} alt="analyzing" className="w-full h-full" />
          <div className="absolute inset-x-0 h-0.5 bg-sky-400/70" style={{ animation: "npScan 2s linear infinite", boxShadow: "0 0 8px 2px rgba(56,189,248,0.4)" }} />
          <div className="absolute right-3 text-sky-500" style={{ animation: "npPen 2s linear infinite" }}>
            <svg width="22" height="22" viewBox="0 0 24 24" fill="currentColor">
              <path d="M3 21l3.5-1L18 8.5 15.5 6 4 17.5 3 21zM19.5 5.5l-1-1c-.6-.6-1.5-.6-2.1 0L15 5.9l2.5 2.5 1.5-1.5c.6-.5.6-1.4.5-1.4z" />
            </svg>
          </div>
        </div>
        <p className="text-center text-base font-semibold text-slate-700 mb-1">採点中...</p>
        <p className="text-center text-xs text-slate-400 mb-6">
          ノートを丁寧に読み取っています{eta && `(${eta}かかります)`}
        </p>
        <div className="space-y-2">
          {[
            { label: "手書き文字を読み取り中", sub: "OCR · LaTeX変換" },
            { label: "構造を分析中", sub: "問題・解答・メモを分類" },
            { label: "採点しています", sub: "ステップごとに正誤を判定" },
            { label: "フィードバックを生成中", sub: "教育理論に基づいて分析" },
          ].map((st, i) => {
            const isDone = step > i;
            const isActive = step === i;
            return (
              <div key={st.label} className={`flex items-center gap-3 px-4 py-3 rounded-xl border transition-all duration-300 ${isDone ? "bg-emerald-50 border-emerald-100" : isActive ? "bg-sky-50 border-sky-100" : "bg-slate-50 border-slate-100 opacity-40"}`}>
                <div className={`w-6 h-6 rounded-full flex items-center justify-center flex-shrink-0 ${isDone ? "bg-emerald-500" : isActive ? "border-2 border-sky-400" : "border-2 border-slate-200"}`}>
                  {isDone ? <span className="text-white text-xs">✓</span> : isActive ? <div className="w-3 h-3 rounded-full border-2 border-sky-400 border-t-transparent" style={{ animation: "npSpin 0.8s linear infinite" }} /> : null}
                </div>
                <div>
                  <p className="text-sm font-medium text-slate-700">{st.label}</p>
                  <p className="text-xs text-slate-400">{st.sub}</p>
                </div>
              </div>
            );
          })}
        </div>
        <p className="mt-5 text-center text-[11px] text-slate-400">このページを離れても、解析は続きます。結果は履歴に保存されます。</p>
      </div>
    </div>
  );
}

// 順番待ち・送信待ち・送信中の表示
function WaitingView({ item, onCancel }: { item: NoteItem; onCancel: () => void }) {
  const eta = formatEta(item.etaSeconds);
  let title: string;
  let sub: string;
  if (item.status === "queued") {
    title = item.ahead != null && item.ahead > 0 ? `順番を待っています(前に${item.ahead}件)` : "まもなく始まります";
    sub = eta ? `終わるまで、${eta}の見込みです。` : "前のノートの解析が終わると、自動で始まります。";
  } else if (item.status === "sending") {
    title = "送っています";
    sub = "送り終わると、順番に並びます。";
  } else {
    title = "送るのを待っています";
    sub = `一度に送れるのは${MAX_ACTIVE_JOBS}枚までです。前のノートが終わると、自動で送ります。このページを開いたままにしてください。`;
  }
  return (
    <div className="rounded-2xl border border-slate-200/90 bg-white shadow-sm p-6 sm:p-8">
      <div className="flex items-center gap-5">
        <Thumb url={item.previewUrl} alt={item.name} className="w-20 h-28 flex-shrink-0 rounded-lg border border-slate-200" />
        <div className="min-w-0 flex-1">
          <p className="flex items-center gap-2 text-sm font-semibold text-slate-700">
            <Clock size={15} className="text-sky-500 flex-shrink-0" />{title}
          </p>
          <p className="text-xs text-slate-400 mt-0.5 truncate">{item.name}</p>
          <p className="mt-2 text-sm leading-relaxed text-slate-600">{sub}</p>
          {item.status === "queued" && (
            <p className="mt-1 text-[11px] text-slate-400">このページを離れても、解析は続きます。結果は履歴に保存されます。</p>
          )}
          {item.status !== "sending" && (
            <button type="button" onClick={onCancel}
              className="mt-3 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-slate-500 text-sm px-4 py-1.5 transition-colors">
              取り消す
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

// 全体の進み具合:「N / M 枚」+ 1枚ずつに区切ったバー(完了=緑、失敗=赤、解析中=動く、待機=灰)
function ProgressPanel({ items, busy, selectedId, onSelect, onAdd }: {
  items: NoteItem[];
  busy: boolean;
  selectedId: string | null;
  onSelect: (id: string) => void;
  onAdd: (e: ChangeEvent<HTMLInputElement>) => void;
}) {
  const total = items.length;
  const errorCount = items.filter(it => it.status === "error").length;
  const finished = items.filter(it => it.status === "done" || it.status === "error").length;
  const label = busy
    ? "解析中"
    : errorCount > 0
      ? `解析終了(失敗 ${errorCount}枚)`
      : "解析完了";

  return (
    <div className="px-5 py-3 border-b border-slate-100 bg-slate-50/60">
      <div className="flex items-center justify-between mb-2 gap-3">
        <p className="text-xs font-medium text-slate-500 tracking-wide">{label}</p>
        <div className="flex items-center gap-3">
          <p className="text-xs text-slate-500 tabular-nums">
            <span className="text-sm font-semibold text-slate-700">{finished}</span> / {total} 枚
          </p>
          <label className="flex items-center gap-1 rounded-lg border border-slate-200 bg-white hover:border-sky-400 hover:text-sky-600 text-slate-500 text-xs px-2.5 py-1 cursor-pointer transition-colors">
            <input type="file" multiple onChange={onAdd} accept={FILE_ACCEPT} className="sr-only" />
            <Plus size={13} />追加
          </label>
        </div>
      </div>
      <div
        className="flex gap-1"
        role="group"
        aria-label={`ノート解析の進み具合(${total}枚中 ${finished}枚が終了)。押すと、そのノートの結果を表示します`}
      >
        {items.map((it, i) => {
          const color =
            it.status === "done" ? "bg-emerald-500"
            : it.status === "error" ? "bg-red-400"
            : it.status === "analyzing" ? "bg-sky-100"
            : "bg-slate-200";
          const selected = it.id === selectedId;
          return (
            <button key={it.id} type="button" onClick={() => onSelect(it.id)}
              className="group flex-1 min-w-[6px] py-1.5 -my-1.5 cursor-pointer"
              title={`${i + 1}. ${it.name}(${STATUS_LABEL[it.status]})`}
              aria-label={`${i + 1}枚目 ${it.name} ${STATUS_LABEL[it.status]}`}
              aria-current={selected ? "true" : undefined}>
              <div className={`relative h-2 w-full rounded-full overflow-hidden transition-shadow ${color} ${
                selected ? "ring-2 ring-sky-500 ring-offset-1" : "group-hover:ring-2 group-hover:ring-slate-300 group-hover:ring-offset-1"
              }`}>
                {it.status === "analyzing" && (
                  <span className="absolute inset-y-0 w-1/2 rounded-full bg-sky-400" style={{ animation: "npSlide 1.4s ease-in-out infinite" }} />
                )}
              </div>
            </button>
          );
        })}
      </div>
      <div className="flex items-center gap-3 mt-1.5 text-[10px] text-slate-400">
        <span className="flex items-center gap-1"><span className="w-2 h-2 rounded-full bg-emerald-500 inline-block" />完了</span>
        <span className="flex items-center gap-1"><span className="w-2 h-2 rounded-full bg-sky-400 inline-block" />解析中</span>
        <span className="flex items-center gap-1"><span className="w-2 h-2 rounded-full bg-slate-200 inline-block" />順番待ち</span>
        {errorCount > 0 && <span className="flex items-center gap-1"><span className="w-2 h-2 rounded-full bg-red-400 inline-block" />失敗</span>}
      </div>
    </div>
  );
}

// 1枚分の結果(サマリー・ノート・フィードバック・演習問題)
function ResultView({ item, patch }: { item: NoteItem; patch: (p: Partial<NoteItem>) => void }) {
  const result = item.result!;
  const { solutionEvaluations, problemEvaluations, feedback, unitTags, errorTags, recommendQuestions } = item;

  // 誤りがあるときだけ、タグに合う演習問題を出す(なければ空にする)
  const loadRecommendations = async (evals: ProblemEvaluation[], units: string[], errors: string[]) => {
    const hasIncorrect = evals.some(e => e.is_correct === false);
    if (!hasIncorrect || (units.length === 0 && errors.length === 0)) {
      patch({ recommendQuestions: [] });
      return;
    }
    try {
      patch({ recommendQuestions: await fetchRecommendQuestions(units, errors) });
    } catch (e) {
      console.error("推薦問題の取得に失敗しました", e);
    }
  };

  // 再評価が終わったら、採点・フィードバック・タグ・演習問題をまとめて入れ替える
  const onReEvaluated = (r: ReEvaluateResult) => {
    const units = r.unit_tags ?? unitTags;
    const errors = r.error_tags ?? errorTags;
    patch({
      solutionEvaluations: r.solution_evaluations ?? [],
      problemEvaluations: r.problem_evaluations ?? [],
      feedback: r.feedback ?? null,
      unitTags: units,
      errorTags: errors,
    });
    void loadRecommendations(r.problem_evaluations ?? [], units, errors);
  };

  return (
    <div className="space-y-4 animate-in fade-in-0 duration-400">

      {/* ① サマリーカード */}
      <div className="rounded-2xl border border-slate-200/90 bg-white shadow-sm p-5">
        <div className="flex items-center gap-6 flex-wrap">
          <div className="flex items-center gap-5">
            <div className="text-center">
              <div className="text-3xl font-bold text-emerald-500">{problemEvaluations.filter(e => e.is_correct === true).length}</div>
              <div className="text-xs text-slate-400 mt-0.5">正解</div>
            </div>
            <div className="text-center">
              <div className="text-3xl font-bold text-red-400">{problemEvaluations.filter(e => e.is_correct === false).length}</div>
              <div className="text-xs text-slate-400 mt-0.5">要確認</div>
            </div>
            {problemEvaluations.some(e => e.is_correct == null) && (
              <div className="text-center">
                <div className="text-3xl font-bold text-slate-400">{problemEvaluations.filter(e => e.is_correct == null).length}</div>
                <div className="text-xs text-slate-400 mt-0.5">判定不能</div>
              </div>
            )}
            <div className="text-center">
              <div className="text-3xl font-bold text-slate-600">{problemEvaluations.length}</div>
              <div className="text-xs text-slate-400 mt-0.5">問題数</div>
            </div>
          </div>
          <div className="w-px h-12 bg-slate-200 hidden sm:block" />
          {unitTags.length > 0 && (
            <div className="flex-1 min-w-0">
              <p className="text-xs text-slate-400 mb-1.5">単元</p>
              <div className="flex items-center gap-2 flex-wrap">
                {unitTags.map(tag => (
                  <span key={tag} className="text-xs bg-slate-100 text-slate-600 border border-slate-200 px-2.5 py-1 rounded-full">{tag}</span>
                ))}
              </div>
            </div>
          )}
          <div className="w-px h-12 bg-slate-200 hidden sm:block" />
          <div className="flex-1 min-w-[160px]">
            <div className="flex items-center justify-between mb-1.5">
              <p className="text-xs text-slate-400">進捗</p>
              <p className="text-xs text-slate-500">
                <span className="text-emerald-500">{solutionEvaluations.filter(e => e.is_correct === true).length} 正解</span>
                {" · "}
                <span className="text-red-400">{solutionEvaluations.filter(e => e.is_correct === false).length} 要確認</span>
                {solutionEvaluations.filter(e => e.is_correct == null).length > 0 && (
                  <>
                    {" · "}
                    <span className="text-slate-400">{solutionEvaluations.filter(e => e.is_correct == null).length} 未採点</span>
                  </>
                )}
              </p>
            </div>
            <div className="h-2.5 bg-slate-100 rounded-full overflow-hidden flex">
              {solutionEvaluations.length > 0 ? (
                <>
                  <div className="h-full bg-emerald-400 transition-all duration-700"
                    style={{ width: `${(solutionEvaluations.filter(e => e.is_correct === true).length / solutionEvaluations.length) * 100}%` }} />
                  <div className="h-full bg-red-300 transition-all duration-700"
                    style={{ width: `${(solutionEvaluations.filter(e => e.is_correct === false).length / solutionEvaluations.length) * 100}%` }} />
                </>
              ) : (
                <div className="h-full w-full bg-slate-100" />
              )}
            </div>
            <div className="flex items-center gap-3 mt-1.5">
              <div className="flex items-center gap-1"><span className="w-2 h-2 rounded-full bg-emerald-400 inline-block" /><span className="text-[10px] text-slate-400">正解</span></div>
              <div className="flex items-center gap-1"><span className="w-2 h-2 rounded-full bg-red-300 inline-block" /><span className="text-[10px] text-slate-400">要確認</span></div>
              <div className="flex items-center gap-1"><span className="w-2 h-2 rounded-full bg-slate-100 inline-block border border-slate-200" /><span className="text-[10px] text-slate-400">未採点</span></div>
            </div>
          </div>
        </div>
      </div>

      {/* ② デジタルノート(1カラム・切替ボタン付き) */}
      <NoteBook
        key={result.documentId}
        markdown={result.markdown}
        blocks={result.blocks}
        sideBlocks={result.sideBlocks}
        documentId={result.documentId}
        originalImageUrl={item.previewUrl ?? undefined}
        solutionEvaluations={solutionEvaluations}
        problemEvaluations={problemEvaluations}
        onReEvaluated={onReEvaluated}
      />

      {/* ③ AIフィードバック */}
      {feedback ? (
        <FeedbackPanel
          key={feedback}
          feedback={feedback}
          correctCount={problemEvaluations.filter(e => e.is_correct === true).length}
          totalCount={problemEvaluations.length}
        />
      ) : (
        problemEvaluations.some(e => e.is_correct == null) && (
          <div className="rounded-2xl border border-amber-200 bg-amber-50/60 px-5 py-4 text-sm text-amber-800">
            判定できない問題が残っているため、フィードバックは作成していません。数式を確認して「保存して再評価」を試してください。
          </div>
        )
      )}

      {/* ④ 演習問題 */}
      {recommendQuestions.length > 0 && (
        <div id="recommend-section" className="rounded-2xl border border-slate-200/90 bg-white shadow-sm overflow-hidden animate-in fade-in-0 duration-500">
          <div className="px-5 py-4 border-b border-slate-100 bg-slate-50/60">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <BookOpen size={15} className="text-amber-500" />
                <span className="text-base font-semibold text-slate-800">苦手を克服する演習問題</span>
              </div>
              <span className="text-xs text-slate-400">{recommendQuestions.length}問</span>
            </div>
            <p className="text-sm text-slate-500 mt-1">今回のミスに関連した演習問題です。その場で解いて、答え合わせができます。</p>
            <div className="flex items-center gap-2 mt-2 flex-wrap">
              {[...errorTags, ...unitTags].map(tag => (
                <span key={tag} className="text-[10px] bg-slate-100 text-slate-500 border border-slate-200 px-2 py-0.5 rounded-full">{tag}</span>
              ))}
            </div>
          </div>
          <div className="grid sm:grid-cols-2 gap-0 divide-y sm:divide-y-0 sm:divide-x divide-slate-100">
            {recommendQuestions.map(q => <PracticeQuestion key={q.id} question={q} />)}
          </div>
        </div>
      )}

      {recommendQuestions.length === 0 && problemEvaluations.length > 0 && problemEvaluations.every(e => e.is_correct === true) && (
        <div className="rounded-2xl border border-emerald-200/80 bg-emerald-50/50 shadow-sm p-6 text-center">
          <div className="text-3xl mb-2">🎉</div>
          <p className="text-base font-semibold text-emerald-700">全問正解！素晴らしい！</p>
          <p className="text-sm text-slate-500 mt-1">このノートの問題は全て正しく解けています。次のノートに挑戦しましょう。</p>
        </div>
      )}
    </div>
  );
}

export default function NotePage() {
  const [items, setItems] = useState<NoteItem[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pdfProgress, setPdfProgress] = useState<{ name: string; done: number; total: number } | null>(null);
  const router = useRouter();

  // 再描画をまたいでも、最新の一覧を見られるようにする
  const itemsRef = useRef<NoteItem[]>([]);
  const mounted = useRef(true);
  const sending = useRef(false);                     // 送る処理が動いているか
  const serverActive = useRef(0);                    // サーバーの列にある自分のノートの数(最後に見たとき)
  const loadingResults = useRef(new Set<string>());  // 結果を読み込み中のノート
  const dismissedJobs = useRef(new Set<number>());   // 画面から消したノート(サーバーから消えるまで、表示に戻さない)

  const updateItems = (fn: (prev: NoteItem[]) => NoteItem[]) => {
    const next = fn(itemsRef.current);
    itemsRef.current = next;
    if (mounted.current) setItems(next);
  };
  const patchItem = (id: string, p: Partial<NoteItem>) =>
    updateItems(prev => prev.map(it => (it.id === id ? { ...it, ...p } : it)));

  // ── 完了したノートの結果を、履歴から読み込む ──
  const loadResult = async (item: NoteItem) => {
    if (item.recordId == null || loadingResults.current.has(item.id)) return;
    loadingResults.current.add(item.id);
    try {
      const rec = await fetchNoteRecord(item.recordId);
      if (isEmptyRecord(rec)) {
        patchItem(item.id, { status: "error", error: EMPTY_RESULT_MESSAGE, errorDetail: null, errorKind: "empty" });
        return;
      }
      const evals = rec.problem_evaluations ?? [];
      const units = rec.unit_tags ?? [];
      const errors = rec.error_tags ?? [];
      patchItem(item.id, {
        result: {
          documentId: rec.document_id,
          markdown: rec.markdown ?? "",
          blocks: rec.blocks ?? [],
          sideBlocks: rec.side_blocks ?? [],
        },
        solutionEvaluations: rec.solution_evaluations ?? [],
        problemEvaluations: evals,
        feedback: rec.feedback ?? null,
        unitTags: units,
        errorTags: errors,
      });
      // 前に送ったノート(手元に画像がない)は、元の画像も読み込む
      if (!item.previewUrl) {
        fetchNoteImage(item.recordId)
          .then(blob => {
            if (mounted.current) patchItem(item.id, { previewUrl: URL.createObjectURL(blob) });
          })
          .catch(() => { /* 画像がなくても、結果は見られる */ });
      }
      if (evals.some(e => e.is_correct === false) && (units.length > 0 || errors.length > 0)) {
        try {
          patchItem(item.id, { recommendQuestions: await fetchRecommendQuestions(units, errors) });
        } catch (e) {
          console.error("推薦問題の取得に失敗しました", e);
        }
      }
    } catch (e) {
      const d = describeError(e);
      patchItem(item.id, { status: "error", error: "結果を読み込めませんでした。もう一度読み込むか、履歴から確認してください。", errorDetail: d.detail || null, errorKind: "load" });
    } finally {
      loadingResults.current.delete(item.id);
    }
  };

  // ── サーバーの列の状況を、画面に反映する ──
  const syncJobs = (jobs: NoteJob[]) => {
    const visible = jobs.filter(j => !dismissedJobs.current.has(j.id));
    serverActive.current = visible.filter(j => j.status === "queued" || j.status === "processing").length;
    const byId = new Map(visible.map(j => [j.id, j]));
    updateItems(prev => {
      const known = new Set(prev.map(it => it.jobId).filter((v): v is number => v != null));
      const next = prev.map(it => {
        const job = it.jobId != null ? byId.get(it.jobId) : undefined;
        return job ? applyJob(it, job) : it;
      });
      // 別のタブや、前にこのページで送ったノート(古い順に後ろへ足す)。
      // 送っている最中は、そのノートが二重に並ばないよう、新しく足すのは次の回にする
      if (prev.some(it => it.status === "sending")) return next;
      const added = visible
        .filter(j => !known.has(j.id))
        .reverse()
        .map(j => applyJob(blankItem(j.filename || "ノート"), j));
      return [...next, ...added];
    });
    if (mounted.current) setSelectedId(prev => prev ?? itemsRef.current[0]?.id ?? null);
    itemsRef.current
      .filter(it => it.status === "done" && it.recordId != null && !it.result)
      .forEach(it => void loadResult(it));
  };

  const refresh = async () => {
    try {
      syncJobs(await fetchNoteJobs());
    } catch {
      // 一時的に見に行けなくても、次の回でまた見る
    }
    void sendWaiting();
  };

  // ── まだ送っていないノートを、3枚までになるよう順番に送る ──
  const sendWaiting = async () => {
    if (sending.current) return;
    sending.current = true;
    try {
      for (;;) {
        const list = itemsRef.current;
        const localActive = list.filter(isActive).length;
        if (Math.max(localActive, serverActive.current) >= MAX_ACTIVE_JOBS) break;
        const next = list.find(it => it.status === "waiting");
        if (!next || !next.file) break;

        patchItem(next.id, { status: "sending", error: null, errorDetail: null, errorKind: null });
        try {
          const job = await uploadNoteFile(next.file);
          serverActive.current += 1;
          updateItems(prev => prev.map(it => (it.id === next.id ? applyJob(it, job) : it)));
        } catch (e) {
          const d = describeError(e);
          if (d.status === 429) {
            // 3枚までに達していた(別のタブなど)。空いたら、また送る
            patchItem(next.id, { status: "waiting" });
            serverActive.current = MAX_ACTIVE_JOBS;
            break;
          }
          patchItem(next.id, { status: "error", error: d.message, errorDetail: d.detail || null, errorKind: "send" });
          if (d.status === 503) {
            // AIが止まっている。残りも送らずに、すぐ失敗にする
            updateItems(prev => prev.map(it => (it.status === "waiting"
              ? { ...it, status: "error", error: d.message, errorDetail: d.detail || null, errorKind: "send" }
              : it)));
            break;
          }
        }
      }
    } finally {
      sending.current = false;
    }
  };

  // ページを開いたら、前に送ったノートの状況を読み込む
  useEffect(() => {
    mounted.current = true;
    void refresh();
    return () => {
      mounted.current = false;
      itemsRef.current.forEach(it => { if (it.previewUrl) URL.revokeObjectURL(it.previewUrl); });
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 待っているノートがある間だけ、数秒おきに状況を見に行く
  const needsPoll = items.some(it => isBusy(it) || (it.status === "done" && !it.result));
  useEffect(() => {
    if (!needsPoll) return;
    const t = setInterval(() => { void refresh(); }, POLL_MS);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [needsPoll]);

  const started = items.some(it => it.status !== "ready");
  const selected = items.find(it => it.id === selectedId) ?? items[0] ?? null;

  const addFiles = async (e: ChangeEvent<HTMLInputElement>) => {
    setError(null);
    const picked = sortByName(Array.from(e.target.files ?? []));
    e.target.value = ""; // 同じファイルをもう一度選べるようにする
    if (picked.length === 0) return;

    // PDF は1ページずつの画像にして、画像と同じ流れで扱う
    const images: File[] = [];
    const notes: string[] = [];
    for (const f of picked) {
      if (!isPdf(f)) {
        if (isSupportedImage(f)) {
          images.push(f);
        } else {
          notes.push(`${f.name} は対応していない形式です(JPEG・PNG・WebP・PDFが使えます)。`);
        }
        continue;
      }
      try {
        setPdfProgress({ name: f.name, done: 0, total: 0 });
        const r = await pdfToImageFiles(f, (done, total) => setPdfProgress({ name: f.name, done, total }));
        images.push(...r.files);
        if (r.truncated) notes.push(`${f.name} は先頭の${MAX_PDF_PAGES}ページだけを使います。`);
      } catch (err) {
        console.error("PDFの読み込みに失敗しました", err);
        notes.push(`${f.name} を読み込めませんでした。`);
      }
    }
    setPdfProgress(null);
    if (notes.length > 0) setError(notes.join(" "));
    if (images.length === 0) return;

    const added = images.map(makeItem);
    // 解析を始めたあとに足したものは、そのまま送る順番に入れる
    const isStarted = itemsRef.current.some(it => it.status !== "ready");
    const status: ItemStatus = isStarted ? "waiting" : "ready";
    updateItems(prev => [...prev, ...added.map(it => ({ ...it, status }))]);
    setSelectedId(prev => prev ?? added[0].id);
    if (isStarted) void sendWaiting();
  };

  // 画面から外す(サーバーの列にあれば、取り消す)
  const removeItem = async (id: string) => {
    const target = itemsRef.current.find(it => it.id === id);
    if (!target || target.status === "analyzing" || target.status === "sending") return;
    if (target.jobId != null) {
      dismissedJobs.current.add(target.jobId);
      try {
        await deleteNoteJob(target.jobId);
      } catch (e) {
        const d = describeError(e);
        dismissedJobs.current.delete(target.jobId);
        setError(d.status === 409 ? "解析が始まったため、取り消せませんでした。" : d.message);
        void refresh();
        return;
      }
    }
    if (target.previewUrl) URL.revokeObjectURL(target.previewUrl);
    updateItems(prev => prev.filter(it => it.id !== id));
    if (selectedId === id) setSelectedId(null);
    void sendWaiting();
  };

  const onSubmit = () => {
    setError(null);
    if (itemsRef.current.length === 0) return;
    updateItems(prev => prev.map(it => (it.status === "ready" ? { ...it, status: "waiting" } : it)));
    setSelectedId(prev => prev ?? itemsRef.current[0]?.id ?? null);
    void sendWaiting();
  };

  const retry = async (id: string) => {
    const it = itemsRef.current.find(x => x.id === id);
    if (!it) return;
    // 結果を読み込めなかったもの → 読み込み直す
    if (it.errorKind === "load") {
      const again = { ...it, status: "done" as const, error: null, errorDetail: null, errorKind: null };
      patchItem(id, again);
      void loadResult(again);
      return;
    }
    // サーバーで失敗したもの → サーバーで並び直す
    if (it.errorKind === "failed" && it.jobId != null) {
      try {
        const job = await retryNoteJob(it.jobId);
        serverActive.current += 1;
        updateItems(prev => prev.map(x => (x.id === id ? applyJob(x, job) : x)));
      } catch (e) {
        const d = describeError(e);
        patchItem(id, { error: d.message, errorDetail: d.detail || null });
      }
      return;
    }
    // 送れなかったもの・空だったもの → 手元の画像を送り直す
    if (it.file) {
      if (it.jobId != null) {
        dismissedJobs.current.add(it.jobId);
        deleteNoteJob(it.jobId).catch(() => { /* 表示だけ消えればよい */ });
      }
      patchItem(id, { status: "waiting", jobId: null, recordId: null, result: null, error: null, errorDetail: null, errorKind: null });
      void sendWaiting();
    }
  };

  // 失敗したノートを、まとめてもう一度解析する
  const retryAllFailed = async () => {
    for (const it of itemsRef.current.filter(x => x.status === "error")) {
      await retry(it.id);
    }
  };

  // 終わったノートを画面から片づける(完了したノートは、履歴に残る)
  const reset = () => {
    itemsRef.current.forEach(it => {
      if (it.previewUrl) URL.revokeObjectURL(it.previewUrl);
      if (it.jobId != null) {
        dismissedJobs.current.add(it.jobId);
        deleteNoteJob(it.jobId).catch(() => { /* 表示だけ消えればよい */ });
      }
    });
    updateItems(() => []);
    setSelectedId(null);
    setError(null);
  };

  const busy = items.some(isBusy);
  const canRetry = (it: NoteItem) =>
    it.errorKind === "load" ? true : it.errorKind === "failed" ? it.jobId != null : !!it.file;
  const failedCount = items.filter(it => it.status === "error" && canRetry(it)).length;
  const unsentCount = items.filter(it => it.status === "waiting").length;

  return (
    <main className="min-h-screen bg-slate-100 pb-16 pt-16">
      <TcAccessTime page="student_note" />
      <div className="mx-auto w-full max-w-5xl space-y-4 sm:space-y-6 px-3 sm:px-6 lg:px-8">

        <div className="flex items-center justify-between gap-2 flex-wrap pb-4 border-b border-slate-200">
          <h1 className="text-lg sm:text-xl font-semibold text-slate-800 flex items-center gap-3">
            <span className="block w-1 h-5 rounded bg-sky-600" />
            ノート解析
          </h1>
          <div className="flex gap-2">
            <button
              type="button"
              className="flex items-center gap-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-slate-500 text-sm px-3 sm:px-4 py-2 transition-colors"
              onClick={() => router.push("/note/history")}
            >
              <History size={14} />履歴
            </button>
            <button
              type="button"
              className="flex items-center gap-2 rounded-xl bg-sky-600 hover:bg-sky-700 text-white text-sm font-semibold px-3 sm:px-4 py-2 transition-colors shadow-sm whitespace-nowrap"
              onClick={() => router.push("/note/dashboard")}
            >
              <BarChart2 size={14} />ダッシュボード
            </button>
          </div>
        </div>

        {error && (
          <Alert variant="destructive">
            <AlertTitle>エラー</AlertTitle>
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}

        {pdfProgress && (
          <div className="rounded-xl border border-sky-200 bg-sky-50 px-4 py-3 text-sm text-sky-800 flex items-center gap-3" role="status">
            <span className="inline-block w-4 h-4 rounded-full border-2 border-sky-400 border-t-transparent" style={{ animation: "npSpin 0.8s linear infinite" }} />
            <span>
              {pdfProgress.name} を読み込んでいます
              {pdfProgress.total > 0 && `(${pdfProgress.done}/${pdfProgress.total}ページ)`}
            </span>
          </div>
        )}

        {/* 何も選んでいないとき */}
        {items.length === 0 && (
          <label className="group block cursor-pointer rounded-2xl border border-dashed border-slate-300 bg-white hover:border-sky-400 hover:bg-sky-50/30 transition-all duration-200 shadow-sm">
            <input type="file" multiple onChange={addFiles} accept={FILE_ACCEPT} className="sr-only" />
            <div className="flex flex-col items-center py-14 px-8 text-center gap-4">
              <div className="w-16 h-16 rounded-full bg-sky-50 border border-sky-100 flex items-center justify-center text-sky-500 group-hover:scale-105 transition-transform duration-200">
                <ImagePlus size={28} strokeWidth={1.5} />
              </div>
              <div>
                <p className="text-base font-semibold text-slate-700">ノートをアップロード</p>
                <p className="text-sm text-slate-400 mt-1">クリックして画像またはPDFを選択してください(複数まとめて選べます。PDFは1ページずつ解析します)</p>
              </div>
              <p className="text-xs text-slate-300 tracking-widest uppercase">JPG · PNG · WEBP · PDF</p>
            </div>
          </label>
        )}

        {/* 選んだノートの一覧(解析前) */}
        {items.length > 0 && !started && (
          <div className="space-y-4 animate-in fade-in-0 slide-in-from-bottom-2 duration-300">
            <div className="rounded-2xl border border-slate-200/90 bg-white shadow-sm overflow-hidden">
              <div className="px-5 py-3 border-b border-slate-100 bg-slate-50/60 flex items-center justify-between gap-3 flex-wrap">
                <p className="text-xs font-medium text-slate-500 tracking-wide">アップロードする画像({items.length}枚)</p>
                <p className="text-[11px] text-slate-400">ファイル名の順に、{MAX_ACTIVE_JOBS}枚ずつ送って解析します</p>
              </div>
              <div className="p-4 grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-3">
                {items.map((it, i) => (
                  <div key={it.id} className="relative rounded-xl border border-slate-200 bg-slate-50 overflow-hidden group">
                    <Thumb url={it.previewUrl} alt={it.name} className="w-full h-36" />
                    <span className="absolute left-2 top-2 text-[10px] font-semibold bg-slate-800/70 text-white rounded-full px-2 py-0.5">{i + 1}</span>
                    <button
                      type="button"
                      onClick={() => void removeItem(it.id)}
                      className="absolute right-2 top-2 w-6 h-6 rounded-full bg-white/90 border border-slate-200 text-slate-500 hover:text-red-500 flex items-center justify-center shadow-sm"
                      aria-label="この画像を外す"
                    >
                      <X size={13} />
                    </button>
                    <p className="px-2 py-1.5 text-[11px] text-slate-500 truncate">{it.name}</p>
                  </div>
                ))}
                <label className="flex flex-col items-center justify-center gap-1 h-[11.5rem] rounded-xl border border-dashed border-slate-300 bg-white text-slate-400 hover:border-sky-400 hover:text-sky-500 cursor-pointer transition-colors">
                  <input type="file" multiple onChange={addFiles} accept={FILE_ACCEPT} className="sr-only" />
                  <Plus size={20} />
                  <span className="text-xs">画像を追加</span>
                </label>
              </div>
            </div>
            <div className="flex flex-col sm:flex-row gap-3">
              <button type="button" onClick={onSubmit}
                className="flex-1 flex items-center justify-center gap-2 rounded-xl bg-sky-600 hover:bg-sky-700 text-white text-sm font-semibold py-3.5 shadow-sm transition-all duration-200 hover:-translate-y-0.5 hover:shadow-md">
                <Sparkles size={16} />AIで解析する({items.length}枚)
              </button>
              <button type="button" onClick={reset}
                className="rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-slate-500 text-sm px-6 py-3 transition-colors">
                選び直す
              </button>
            </div>
          </div>
        )}

        {/* 解析を始める前だけ、使う前に知っておいてほしいことを、アップロードの下に示す */}
        {!started && <LimitationsNote />}

        {/* 解析を始めたあと:一覧(タブ)+選んだ1枚の表示 */}
        {items.length > 0 && started && (
          <div className="space-y-4">
            <div className="rounded-2xl border border-slate-200/90 bg-white shadow-sm overflow-hidden">
              <ProgressPanel items={items} busy={busy} selectedId={selected?.id ?? null} onSelect={setSelectedId} onAdd={addFiles} />
            </div>

            {unsentCount > 0 && (
              <div className="rounded-xl border border-amber-200 bg-amber-50/70 px-4 py-3 text-[13px] text-amber-900" role="status">
                まだ送っていない画像が{unsentCount}枚あります。送り終わるまで、このページを開いたままにしてください(送った分は、ページを離れても解析が続きます)。
              </div>
            )}

            {selected && selected.status === "analyzing" && (
              <AnalyzingView key={selected.id} previewUrl={selected.previewUrl} etaSeconds={selected.etaSeconds} />
            )}

            {selected && (selected.status === "queued" || selected.status === "waiting" || selected.status === "sending") && (
              <WaitingView item={selected} onCancel={() => void removeItem(selected.id)} />
            )}

            {selected && selected.status === "done" && !selected.result && (
              <div className="rounded-2xl border border-slate-200/90 bg-white shadow-sm p-10 text-center text-sm text-slate-500" role="status">
                結果を読み込んでいます...
              </div>
            )}

            {selected && selected.status === "error" && (
              <div className="rounded-2xl border border-red-200/80 bg-white shadow-sm overflow-hidden" role="alert">
                <div className="flex gap-4 p-5">
                  <Thumb url={selected.previewUrl} alt={selected.name}
                    className="w-20 h-28 flex-shrink-0 rounded-lg border border-slate-200" />
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-semibold text-red-700">
                      {selected.errorKind === "empty" ? "内容を読み取れませんでした"
                        : selected.errorKind === "load" ? "結果を読み込めませんでした"
                        : "解析できませんでした"}
                    </p>
                    <p className="text-xs text-slate-400 mt-0.5 truncate">{selected.name}</p>
                    <p className="mt-2 text-sm leading-relaxed text-slate-700">{selected.error}</p>
                    {selected.errorKind === "empty" && (
                      <ul className="mt-2 list-disc pl-5 space-y-0.5 text-xs text-slate-500">
                        <li>採点は行っていません(正解・不正解のどちらにもしていません)。</li>
                        <li>白紙や、文字が薄い・暗い写真では、読み取れないことがあります。</li>
                        <li>明るい場所でノート全体を撮り直すか、もう一度解析してみてください。</li>
                      </ul>
                    )}
                    <div className="mt-3 flex items-center gap-3 flex-wrap">
                      {canRetry(selected) && (
                        <button type="button" onClick={() => void retry(selected.id)}
                          className="flex items-center gap-1.5 rounded-xl bg-sky-600 hover:bg-sky-700 text-white text-sm font-semibold px-5 py-2 shadow-sm transition-colors">
                          <RotateCw size={14} />もう一度解析する
                        </button>
                      )}
                      {failedCount >= 2 && (
                        <button type="button" onClick={() => void retryAllFailed()}
                          className="rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-slate-600 text-sm px-4 py-2 transition-colors">
                          失敗したものをまとめて再解析({failedCount}枚)
                        </button>
                      )}
                      <button type="button" onClick={() => void removeItem(selected.id)}
                        className="rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-slate-500 text-sm px-4 py-2 transition-colors">
                        閉じる
                      </button>
                    </div>
                    {selected.errorDetail && (
                      <p className="mt-3 text-[11px] text-slate-400 break-all">詳細: {selected.errorDetail}</p>
                    )}
                  </div>
                </div>
              </div>
            )}

            {selected && selected.status === "done" && selected.result && (
              <ResultView key={selected.id} item={selected} patch={p => patchItem(selected.id, p)} />
            )}

            <div className="flex justify-end">
              <button type="button" onClick={reset} disabled={busy}
                className="rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-slate-500 text-sm px-5 py-2.5 transition-colors disabled:opacity-50 disabled:cursor-not-allowed">
                別のノートを解析する
              </button>
            </div>
          </div>
        )}

      </div>
      <style>{`
        @keyframes npScan  { 0%{top:0%}   100%{top:100%} }
        @keyframes npPen   { 0%{top:-5%}  100%{top:105%} }
        @keyframes npSpin  { to{transform:rotate(360deg)} }
        @keyframes npSlide { 0%{left:-50%} 100%{left:100%} }
      `}</style>
    </main>
  );
}