"use client";

import { useEffect, useState } from "react";
import { useRouter, useParams } from "next/navigation";
import { ArrowLeft, Sparkles, ThumbsUp, Lightbulb, ArrowRight, Trash2, X, ZoomIn, ImageOff, ChevronDown } from "lucide-react";
import { Alert, AlertTitle, AlertDescription } from "@/components/ui/alert";
import { NoteBook } from "@/components/students/NoteBook";
import { MathJax, MathJaxSetup } from "@/components/shared/MathJax";
import apiClient from "@/lib/api/apiClient";
import { fetchNoteRecord, deleteNoteRecord } from "@/lib/api/notes";
import type { NoteRecord } from "@/lib/api/notes";
import TcAccessTime from "@/components/tc_access_time";

// フィードバックの見出しは版によって違う(古い版と新しい版のどちらも読めるようにする)
function parseFeedback(feedback: string) {
  const praiseMatch1 = feedback.match(/【よくできました】\s*([\s\S]*?)(?=【発展チャレンジ】|$)/);
  const nextMatch1 = feedback.match(/【発展チャレンジ】\s*([\s\S]*?)$/);
  const praiseMatch2 = feedback.match(/【ここまでは完璧】\s*([\s\S]*?)(?=【ここを見直そう】|$)/);
  const hintMatch2 = feedback.match(/【ここを見直そう】\s*([\s\S]*?)(?=【次の一手】|$)/);
  const nextMatch2 = feedback.match(/【次の一手】\s*([\s\S]*?)$/);
  const praiseMatch3 = feedback.match(/【称賛・共感】\s*([\s\S]*?)(?=【分析・ヒント】|$)/);
  const hintMatch3 = feedback.match(/【分析・ヒント】\s*([\s\S]*?)(?=【次への一歩】|$)/);
  const nextMatch3 = feedback.match(/【次への一歩】\s*([\s\S]*?)$/);
  const hint = (hintMatch2?.[1] ?? hintMatch3?.[1] ?? "").trim();
  return {
    praise: (praiseMatch1?.[1] ?? praiseMatch2?.[1] ?? praiseMatch3?.[1] ?? "").trim(),
    hint,
    next: (nextMatch1?.[1] ?? nextMatch2?.[1] ?? nextMatch3?.[1] ?? "").trim(),
    hasHint: !!hint,
  };
}

function FeedbackRow({ icon, label, content }: { icon: React.ReactNode; label: string; content: string }) {
  if (!content) return null;
  return (
    <div className="px-4 sm:px-5 py-3">
      <div className="flex items-center gap-2 text-xs font-semibold text-slate-500 mb-1">{icon}{label}</div>
      <div className="text-sm text-slate-700 leading-loose"><MathJax text={content} protectMath untrusted /></div>
    </div>
  );
}

function FeedbackPanel({ feedback }: { feedback: string | null }) {
  const parsed = feedback ? parseFeedback(feedback) : { praise: "", hint: "", next: "", hasHint: false };
  const hasParts = !!(parsed.praise || parsed.hint || parsed.next);
  return (
    <div className="rounded-2xl border border-slate-200/90 bg-white shadow-sm overflow-hidden">
      <div className="px-5 py-3 border-b border-slate-100 bg-gradient-to-r from-white to-slate-50/50 flex items-center gap-2">
        <Sparkles size={15} className="text-sky-600" />
        <span className="text-sm font-semibold text-slate-800">AIフィードバック</span>
      </div>
      {hasParts ? (
        <div className="divide-y divide-slate-100">
          <FeedbackRow icon={<ThumbsUp size={13} className="text-emerald-500" />} label={parsed.hasHint ? "ここまでは完璧" : "よくできました"} content={parsed.praise} />
          <FeedbackRow icon={<Lightbulb size={13} className="text-amber-500" />} label="ここを見直そう" content={parsed.hint} />
          <FeedbackRow icon={<ArrowRight size={13} className="text-sky-500" />} label={parsed.hasHint ? "次の一手" : "発展チャレンジ"} content={parsed.next} />
        </div>
      ) : feedback ? (
        <div className="px-4 sm:px-5 py-4 text-sm text-slate-700 leading-loose"><MathJax text={feedback} protectMath untrusted /></div>
      ) : (
        <p className="px-5 py-4 text-sm text-slate-400">
          このノートにはフィードバックがありません。採点できなかった問題がある場合は、誤った称賛を避けるため作成していません。
        </p>
      )}
    </div>
  );
}

function formatDate(dateStr: string): string {
  return new Date(dateStr).toLocaleString("ja-JP", {
    year: "numeric", month: "long", day: "numeric", hour: "2-digit", minute: "2-digit",
  });
}

// 元のノート画像(LMS経由で取得)。クリックで拡大。
function NoteImage({ recordId }: { recordId: number }) {
  const [src, setSrc] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [zoom, setZoom] = useState(false);

  useEffect(() => {
    let url: string | null = null;
    let cancelled = false;
    apiClient
      .get(`/notes/history/${recordId}/image`, { responseType: "blob" })
      .then((res: { data: Blob }) => {
        if (cancelled) return;
        url = URL.createObjectURL(res.data);
        setSrc(url);
      })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; if (url) URL.revokeObjectURL(url); };
  }, [recordId]);

  useEffect(() => {
    if (!zoom) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setZoom(false); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [zoom]);

  if (failed) {
    return (
      <div className="flex flex-col items-center justify-center h-48 gap-2 text-slate-300">
        <ImageOff size={24} />
        <span className="text-xs">画像を表示できません</span>
      </div>
    );
  }
  if (!src) return <div className="h-64 rounded-lg bg-slate-100 animate-pulse" />;

  return (
    <>
      <button type="button" className="group relative block w-full cursor-zoom-in" onClick={() => setZoom(true)}>
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={src} alt="元のノート" className="w-full max-h-72 sm:max-h-96 xl:max-h-[70vh] object-contain rounded-lg shadow-sm bg-white" />
        <span className="absolute right-2 top-2 inline-flex items-center gap-1 rounded-md bg-slate-900/70 px-2 py-1 text-[11px] text-white opacity-0 group-hover:opacity-100 transition-opacity">
          <ZoomIn size={12} />拡大
        </span>
      </button>
      {zoom && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 cursor-zoom-out" onClick={() => setZoom(false)}>
          <button type="button" className="absolute right-4 top-4 rounded-full bg-white/90 p-2 text-slate-700" onClick={() => setZoom(false)} aria-label="閉じる">
            <X size={18} />
          </button>
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={src} alt="元のノート(拡大)" className="max-h-full max-w-full object-contain" />
        </div>
      )}
    </>
  );
}

function Chip({ className, children }: { className: string; children: React.ReactNode }) {
  return <span className={`inline-flex items-center px-2.5 py-1 rounded-lg border text-xs font-medium ${className}`}>{children}</span>;
}

function SummaryBar({ record }: { record: NoteRecord }) {
  const evals = record.problem_evaluations ?? [];
  const ok = evals.filter(e => e.is_correct === true).length;
  const ng = evals.filter(e => e.is_correct === false).length;
  const unk = evals.length - ok - ng;
  const unitTags = record.unit_tags ?? [];
  const errorTags = record.error_tags ?? [];
  return (
    <div className="flex items-center gap-2 flex-wrap">
      {evals.length === 0 ? (
        <Chip className="bg-slate-100 border-slate-200 text-slate-500">採点なし</Chip>
      ) : (
        <>
          <Chip className="bg-emerald-50 border-emerald-200 text-emerald-700">正解 {ok}/{evals.length}</Chip>
          {ng > 0 && <Chip className="bg-red-50 border-red-200 text-red-600">要確認 {ng}</Chip>}
          {unk > 0 && <Chip className="bg-slate-100 border-slate-200 text-slate-500">判定不能 {unk}</Chip>}
        </>
      )}
      {unitTags.map(t => <Chip key={t} className="bg-sky-50 border-sky-100 text-sky-700">{t}</Chip>)}
      {errorTags.map(t => <Chip key={t} className="bg-amber-50 border-amber-200 text-amber-800">{t}</Chip>)}
    </div>
  );
}

// 元のノート。広い画面では左に常時表示、スマホでは折りたたみ(採点結果を先に見せるため)
function OriginalNotePanel({ recordId }: { recordId: number }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="xl:sticky xl:top-20 rounded-2xl border border-slate-200/90 bg-white shadow-sm overflow-hidden">
      <button
        type="button"
        onClick={() => setOpen(o => !o)}
        aria-expanded={open}
        className="xl:hidden w-full flex items-center justify-between gap-2 px-4 py-3 bg-slate-50/60 text-left"
      >
        <span className="text-xs font-medium text-slate-600 tracking-wide">元のノート{open ? "" : "(タップで開く)"}</span>
        <ChevronDown size={16} className={`text-slate-400 transition-transform ${open ? "rotate-180" : ""}`} />
      </button>
      <div className="hidden xl:block px-4 py-2.5 border-b border-slate-100 bg-slate-50/60">
        <p className="text-xs font-medium text-slate-500 tracking-wide">元のノート(クリックで拡大)</p>
      </div>
      <div className={`${open ? "block" : "hidden"} xl:block p-3 bg-slate-50/30 border-t border-slate-100 xl:border-t-0`}>
        <NoteImage recordId={recordId} />
      </div>
    </div>
  );
}

export default function NoteHistoryDetailPage() {
  const router = useRouter();
  const params = useParams();
  const id = Number(params.id);

  const [record, setRecord] = useState<NoteRecord | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);

  useEffect(() => {
    if (!id) return;
    fetchNoteRecord(id)
      .then(setRecord)
      .catch(() => setError("ノートの取得に失敗しました。"))
      .finally(() => setLoading(false));
  }, [id]);

  const handleDelete = async () => {
    if (!confirm("このノートを削除しますか？")) return;
    setDeleting(true);
    try {
      await deleteNoteRecord(id);
      router.push("/note/history");
    } catch {
      setError("削除に失敗しました。");
      setDeleting(false);
    }
  };

  const unitTags = record?.unit_tags ?? [];
  const heading = record ? (unitTags.length > 0 ? unitTags.join("・") : (record.unit ?? record.title ?? "ノート")) : "ノートの詳細";

  return (
    <main className="min-h-screen bg-slate-100 pb-16 pt-16">
      <TcAccessTime page="student_note_history_detail" />
      <div className="mx-auto w-full max-w-6xl space-y-4 sm:space-y-5 px-3 sm:px-6 lg:px-8">

        <div className="flex items-center justify-between pb-4 border-b border-slate-200">
          <div className="flex items-center gap-3 min-w-0">
            <button type="button" className="p-1.5 rounded-lg hover:bg-slate-200 text-slate-500 transition-colors" onClick={() => router.push("/note/history")} aria-label="履歴に戻る">
              <ArrowLeft size={18} />
            </button>
            <div className="min-w-0">
              <h1 className="text-lg sm:text-xl font-semibold text-slate-800 flex items-center gap-3 truncate">
                <span className="block w-1 h-5 rounded bg-sky-600 flex-shrink-0" />
                <span className="truncate">{heading}</span>
              </h1>
              {record && (
                <p className="text-xs text-slate-400 mt-0.5 ml-4 truncate">
                  {formatDate(record.created_at)}{record.title ? `　${record.title}` : ""}
                </p>
              )}
            </div>
          </div>
          <button type="button" className="flex items-center gap-2 rounded-xl border border-red-200 bg-white hover:bg-red-50 text-red-500 text-sm px-3 sm:px-4 py-2 transition-colors flex-shrink-0" onClick={handleDelete} disabled={deleting || !record} aria-label="このノートを削除">
            <Trash2 size={14} />
            <span className="hidden sm:inline">{deleting ? "削除中..." : "削除"}</span>
          </button>
        </div>

        {error && (
          <Alert variant="destructive">
            <AlertTitle>エラー</AlertTitle>
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}

        {loading && (
          <div className="space-y-4">
            <div className="h-24 rounded-2xl bg-white border border-slate-200 animate-pulse" />
            <div className="grid gap-5 xl:grid-cols-2">
              <div className="h-96 rounded-2xl bg-white border border-slate-200 animate-pulse" />
              <div className="h-96 rounded-2xl bg-white border border-slate-200 animate-pulse" />
            </div>
          </div>
        )}

        {!loading && record && (
          <div className="space-y-4 sm:space-y-5 animate-in fade-in-0 duration-300">
            <SummaryBar record={record} />
            <MathJaxSetup><FeedbackPanel feedback={record.feedback} /></MathJaxSetup>

            <div className="grid gap-5 xl:grid-cols-[minmax(0,320px)_minmax(0,1fr)] items-start">
              {/* 元のノート: 広い画面では、スクロールしても画面に残す */}
              <OriginalNotePanel recordId={record.id} />

              <div>
                {record.markdown ? (
                  <NoteBook
                    markdown={record.markdown ?? ""}
                    blocks={record.blocks ?? []}
                    sideBlocks={record.side_blocks ?? []}
                    documentId={record.document_id}
                    solutionEvaluations={record.solution_evaluations ?? []}
                    problemEvaluations={record.problem_evaluations ?? []}
                    /* 保存・再評価の結果を、上の正解数・タグ・フィードバックにも反映する */
                    onBlocksSaved={blocks => setRecord(cur => (cur ? { ...cur, blocks } : cur))}
                    onEvaluationUpdate={(sol, prob) => setRecord(cur => (cur ? { ...cur, solution_evaluations: sol, problem_evaluations: prob } : cur))}
                    onReEvaluated={r => setRecord(cur => (cur ? {
                      ...cur,
                      solution_evaluations: r.solution_evaluations ?? [],
                      problem_evaluations: r.problem_evaluations ?? [],
                      feedback: r.feedback ?? null,
                      unit_tags: r.unit_tags ?? cur.unit_tags,
                      error_tags: r.error_tags ?? cur.error_tags,
                    } : cur))}
                  />
                ) : (
                  <div className="rounded-2xl border border-slate-200/90 bg-white shadow-sm p-8 text-center text-slate-400 text-sm">
                    デジタルノートがありません
                  </div>
                )}
              </div>
            </div>
          </div>
        )}
      </div>
    </main>
  );
}