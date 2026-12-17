"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { FileText, Trash2, ArrowLeft, Clock, ChevronRight } from "lucide-react";
import { Alert, AlertTitle, AlertDescription } from "@/components/ui/alert";
import apiClient from "@/lib/api/apiClient";
import { fetchNoteHistory, deleteNoteRecord, parseApiDate } from "@/lib/api/notes";
import type { NoteRecord } from "@/lib/api/notes";
import TcAccessTime from "@/components/tc_access_time";

const PAGE_SIZE = 10;

function formatDateTime(dateStr: string): string {
  return parseApiDate(dateStr).toLocaleString("ja-JP", {
    year: "numeric",
    month: "long",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function monthKey(dateStr: string): string {
  const d = parseApiDate(dateStr);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

function monthLabel(key: string): string {
  const [y, m] = key.split("-");
  return `${y}年${Number(m)}月`;
}

// 一覧に出す、採点の要約(件数だけ。フィードバックの文章は出さない)
function summarize(record: NoteRecord) {
  const evals = record.problem_evaluations ?? [];
  const ok = evals.filter(e => e.is_correct === true).length;
  const ng = evals.filter(e => e.is_correct === false).length;
  const unk = evals.length - ok - ng;
  return { total: evals.length, ok, ng, unk };
}

// サムネイルは、画面に入ったときだけ、LMS経由で取得する(失敗したら代わりの絵を出す)
function Thumbnail({ recordId }: { recordId: number }) {
  const holderRef = useRef<HTMLDivElement>(null);
  const [src, setSrc] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let objectUrl: string | null = null;
    let cancelled = false;

    const load = async () => {
      try {
        const res = await apiClient.get(`/notes/history/${recordId}/image`, { responseType: "blob" });
        if (cancelled) return;
        objectUrl = URL.createObjectURL(res.data as Blob);
        setSrc(objectUrl);
      } catch {
        if (!cancelled) setFailed(true);
      }
    };

    const el = holderRef.current;
    let observer: IntersectionObserver | null = null;
    if (el && typeof IntersectionObserver !== "undefined") {
      observer = new IntersectionObserver(
        entries => {
          if (entries.some(e => e.isIntersecting)) {
            observer?.disconnect();
            void load();
          }
        },
        { rootMargin: "200px" },
      );
      observer.observe(el);
    } else {
      void load();
    }

    return () => {
      cancelled = true;
      observer?.disconnect();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [recordId]);

  return (
    <div ref={holderRef} className="w-20 h-24 sm:w-24 sm:h-28 flex-shrink-0 bg-slate-50 flex items-center justify-center overflow-hidden border-r border-slate-100">
      {src && !failed ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img
          src={src}
          alt="ノートの画像"
          className="w-full h-full object-cover object-top"
          onError={() => setFailed(true)}
        />
      ) : failed ? (
        <div className="flex flex-col items-center gap-1 text-slate-300">
          <FileText size={22} />
          <span className="text-[10px]">画像なし</span>
        </div>
      ) : (
        <div className="w-full h-full animate-pulse bg-slate-100" />
      )}
    </div>
  );
}

function TagList({ tags, className }: { tags: string[]; className: string }) {
  if (tags.length === 0) return null;
  const shown = tags.slice(0, 3);
  return (
    <>
      {shown.map(t => (
        <span key={t} className={`inline-flex items-center px-2 py-0.5 rounded-md border text-[11px] ${className}`}>{t}</span>
      ))}
      {tags.length > shown.length && (
        <span className="text-[11px] text-slate-400">ほか{tags.length - shown.length}</span>
      )}
    </>
  );
}

function NoteCard({
  record,
  onDelete,
  onClick,
}: {
  record: NoteRecord;
  onDelete: (id: number) => void;
  onClick: (record: NoteRecord) => void;
}) {
  const [deleting, setDeleting] = useState(false);
  const { total, ok, ng, unk } = summarize(record);
  const unitTags = record.unit_tags ?? [];
  const errorTags = record.error_tags ?? [];
  const title = unitTags.length > 0 ? unitTags.join("・") : (record.unit ?? "ノート");

  const handleDelete = async (e: React.MouseEvent) => {
    e.stopPropagation();
    if (!confirm("このノートを削除しますか？")) return;
    setDeleting(true);
    await onDelete(record.id);
    setDeleting(false);
  };

  return (
    <div
      className="group flex gap-3 sm:gap-4 rounded-2xl border border-slate-200/90 bg-white shadow-sm hover:shadow-md hover:border-sky-200 transition-all duration-200 cursor-pointer overflow-hidden animate-in fade-in-0 slide-in-from-bottom-2"
      onClick={() => onClick(record)}
    >
      <Thumbnail recordId={record.id} />

      <div className="flex-1 py-3 pr-3 sm:pr-4 min-w-0">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <p className="text-sm font-semibold text-slate-800 truncate">{title}</p>
            <div className="flex items-center gap-1 mt-1">
              <Clock size={11} className="text-slate-400" />
              <p className="text-xs text-slate-400">{formatDateTime(record.created_at)}</p>
            </div>
            {record.title && (
              <p className="text-[11px] text-slate-300 mt-0.5 truncate">{record.title}</p>
            )}
          </div>
          <div className="flex items-center gap-2 flex-shrink-0">
            <button
              type="button"
              className="opacity-100 sm:opacity-0 sm:group-hover:opacity-100 transition-opacity p-2 sm:p-1.5 rounded-lg hover:bg-red-50 text-slate-400 hover:text-red-500"
              onClick={handleDelete}
              disabled={deleting}
              aria-label="このノートを削除"
            >
              <Trash2 size={14} />
            </button>
            <ChevronRight size={16} className="text-slate-300 group-hover:text-sky-400 transition-colors" />
          </div>
        </div>

        <div className="flex items-center gap-1.5 flex-wrap mt-2">
          {total === 0 ? (
            <span className="inline-flex items-center px-2 py-0.5 rounded-md bg-slate-100 border border-slate-200 text-[11px] text-slate-500">採点なし</span>
          ) : (
            <>
              <span className="inline-flex items-center px-2 py-0.5 rounded-md bg-emerald-50 border border-emerald-200 text-[11px] font-medium text-emerald-700">
                正解 {ok}/{total}
              </span>
              {ng > 0 && (
                <span className="inline-flex items-center px-2 py-0.5 rounded-md bg-red-50 border border-red-200 text-[11px] font-medium text-red-600">
                  要確認 {ng}
                </span>
              )}
              {unk > 0 && (
                <span className="inline-flex items-center px-2 py-0.5 rounded-md bg-slate-100 border border-slate-200 text-[11px] text-slate-500">
                  判定不能 {unk}
                </span>
              )}
            </>
          )}
          <TagList tags={unitTags} className="bg-sky-50 border-sky-100 text-sky-700" />
          <TagList tags={errorTags} className="bg-amber-50 border-amber-200 text-amber-800" />
        </div>
      </div>
    </div>
  );
}

export default function NoteHistoryPage() {
  const router = useRouter();
  const [records, setRecords] = useState<NoteRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // "recent" = 最近のノート / "all" = すべて / "2026-10" のような月
  const [filter, setFilter] = useState<string>("recent");
  const [visibleCount, setVisibleCount] = useState(PAGE_SIZE);

  useEffect(() => {
    fetchNoteHistory()
      .then(list => setRecords([...list].sort((a, b) => b.created_at.localeCompare(a.created_at))))
      .catch(() => setError("履歴の取得に失敗しました。"))
      .finally(() => setLoading(false));
  }, []);

  const handleDelete = async (id: number) => {
    await deleteNoteRecord(id);
    setRecords(prev => prev.filter(r => r.id !== id));
  };

  const handleClick = (record: NoteRecord) => {
    router.push(`/note/history/${record.id}`);
  };

  // ノートがある月の一覧(新しい月から)と、その件数
  const months = useMemo(() => {
    const counts = new Map<string, number>();
    for (const r of records) {
      const k = monthKey(r.created_at);
      counts.set(k, (counts.get(k) ?? 0) + 1);
    }
    return [...counts.entries()].sort((a, b) => b[0].localeCompare(a[0]));
  }, [records]);

  const filtered = useMemo(() => {
    if (filter === "recent" || filter === "all") return records;
    return records.filter(r => monthKey(r.created_at) === filter);
  }, [records, filter]);

  const shown = filtered.slice(0, visibleCount);

  const changeFilter = (value: string) => {
    setFilter(value);
    setVisibleCount(PAGE_SIZE);
  };

  return (
    <main className="min-h-screen bg-slate-100 pb-16 pt-16">
      <TcAccessTime page="student_note_history" />
      <div className="mx-auto w-full max-w-3xl space-y-4 sm:space-y-6 px-3 sm:px-6 lg:px-8">

        {/* ヘッダー */}
        <div className="flex items-center justify-between pb-4 border-b border-slate-200">
          <div className="flex items-center gap-3">
            <button
              type="button"
              className="p-1.5 rounded-lg hover:bg-slate-200 text-slate-500 transition-colors"
              onClick={() => router.push("/note")}
              aria-label="戻る"
            >
              <ArrowLeft size={18} />
            </button>
            <h1 className="text-lg sm:text-xl font-semibold text-slate-800 flex items-center gap-3">
              <span className="block w-1 h-5 rounded bg-sky-600" />
              ノート履歴
            </h1>
          </div>
          <button
            type="button"
            className="flex items-center gap-2 rounded-xl bg-sky-600 hover:bg-sky-700 text-white text-sm font-medium px-3 sm:px-4 py-2 transition-colors whitespace-nowrap"
            onClick={() => router.push("/note")}
          >
            新しく解析する
          </button>
        </div>

        {/* エラー */}
        {error && (
          <Alert variant="destructive">
            <AlertTitle>エラー</AlertTitle>
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}

        {/* ローディング */}
        {loading && (
          <div className="space-y-3">
            {[...Array(3)].map((_, i) => (
              <div key={i} className="h-28 rounded-2xl bg-white border border-slate-200 animate-pulse" />
            ))}
          </div>
        )}

        {/* 空の状態 */}
        {!loading && records.length === 0 && !error && (
          <div className="flex flex-col items-center py-20 text-center gap-4">
            <div className="w-16 h-16 rounded-full bg-slate-100 flex items-center justify-center">
              <FileText size={28} className="text-slate-300" />
            </div>
            <div>
              <p className="text-base font-semibold text-slate-600">まだノートがありません</p>
              <p className="text-sm text-slate-400 mt-1">ノートを解析すると、ここに履歴が表示されます。</p>
            </div>
            <button
              type="button"
              className="mt-2 rounded-xl bg-sky-600 hover:bg-sky-700 text-white text-sm font-medium px-5 py-2.5 transition-colors"
              onClick={() => router.push("/note")}
            >
              ノートを解析する
            </button>
          </div>
        )}

        {/* 履歴一覧 */}
        {!loading && records.length > 0 && (
          <div className="space-y-3">
            <div className="flex items-center justify-between gap-3 flex-wrap">
              <p className="text-xs text-slate-400 tracking-wide">
                {filtered.length}件中 {shown.length}件を表示
              </p>
              <label className="flex items-center gap-2 text-xs text-slate-500">
                表示する期間
                <select
                  value={filter}
                  onChange={e => changeFilter(e.target.value)}
                  className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-sm text-slate-700 focus:outline-none focus:ring-2 focus:ring-sky-200"
                >
                  <option value="recent">最近のノート</option>
                  <option value="all">すべて({records.length}件)</option>
                  {months.map(([key, count]) => (
                    <option key={key} value={key}>{monthLabel(key)}({count}件)</option>
                  ))}
                </select>
              </label>
            </div>

            {shown.map((record, i) => (
              <div key={record.id} style={{ animationDelay: `${Math.min(i, 9) * 40}ms` }}>
                <NoteCard record={record} onDelete={handleDelete} onClick={handleClick} />
              </div>
            ))}

            {filtered.length > shown.length && (
              <button
                type="button"
                onClick={() => setVisibleCount(n => n + PAGE_SIZE)}
                className="w-full rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-slate-600 text-sm py-3 transition-colors"
              >
                もっと見る(残り{filtered.length - shown.length}件)
              </button>
            )}
          </div>
        )}

      </div>
    </main>
  );
}