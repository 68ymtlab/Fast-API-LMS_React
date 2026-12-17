"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { Search, ChevronRight, ChevronLeft } from "lucide-react";
import { Alert, AlertTitle, AlertDescription } from "@/components/ui/alert";
import { fetchAdminNotes, studentLabel, type AdminNoteList } from "@/lib/api/notes";

const PAGE_SIZE = 20;

function formatDateTime(dateStr: string): string {
  return new Date(dateStr).toLocaleString("ja-JP", {
    year: "numeric", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit",
  });
}

function Chip({ className, children }: { className: string; children: React.ReactNode }) {
  return <span className={`inline-flex items-center px-2 py-0.5 rounded-md border text-[11px] font-medium ${className}`}>{children}</span>;
}

export default function AdminNotesPage() {
  const router = useRouter();
  const [input, setInput] = useState("");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(0);
  const [data, setData] = useState<AdminNoteList | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const reqId = useRef(0);

  // 入力が止まってから検索する(1文字ごとにAPIを呼ばない)
  useEffect(() => {
    const t = setTimeout(() => { setPage(0); setQ(input.trim()); }, 350);
    return () => clearTimeout(t);
  }, [input]);

  useEffect(() => {
    const id = ++reqId.current;
    setLoading(true);
    fetchAdminNotes({ q: q || undefined, limit: PAGE_SIZE, offset: page * PAGE_SIZE })
      .then(d => { if (id === reqId.current) { setData(d); setError(null); } })
      .catch(() => { if (id === reqId.current) setError("ノート一覧の取得に失敗しました。"); })
      .finally(() => { if (id === reqId.current) setLoading(false); });
  }, [q, page]);

  const total = data?.total ?? 0;
  const lastPage = Math.max(0, Math.ceil(total / PAGE_SIZE) - 1);

  return (
    <main className="min-h-screen bg-slate-100 pb-16 pt-16">
      <div className="mx-auto w-full max-w-6xl space-y-4 px-3 sm:px-6 lg:px-8">
        <div className="pb-4 border-b border-slate-200">
          <h1 className="text-lg sm:text-xl font-semibold text-slate-800 flex items-center gap-3">
            <span className="block w-1 h-5 rounded bg-sky-600" />
            学生のノート
          </h1>
          <p className="text-xs text-slate-400 mt-1 ml-4">学生がアップロードしたノートと、AIの変換・採点の結果を確認できます(閲覧のみ)。</p>
        </div>

        <div className="relative">
          <Search size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
          <input
            type="search"
            value={input}
            onChange={e => setInput(e.target.value)}
            placeholder="学生の名前・学籍番号・メール、ファイル名で検索"
            className="w-full rounded-xl border border-slate-200 bg-white pl-9 pr-3 py-2.5 text-sm text-slate-700 placeholder:text-slate-400 focus:outline-none focus:ring-2 focus:ring-sky-200"
          />
        </div>

        {error && (
          <Alert variant="destructive">
            <AlertTitle>エラー</AlertTitle>
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}

        <div className="rounded-2xl border border-slate-200/90 bg-white shadow-sm overflow-hidden">
          {loading && !data ? (
            <div className="divide-y divide-slate-100">
              {Array.from({ length: 5 }).map((_, i) => <div key={i} className="h-16 animate-pulse bg-slate-50/60" />)}
            </div>
          ) : data && data.items.length === 0 ? (
            <p className="px-5 py-10 text-center text-sm text-slate-400">
              {q ? "条件に合うノートがありません。" : "まだノートがアップロードされていません。"}
            </p>
          ) : (
            <ul className={`divide-y divide-slate-100 transition-opacity ${loading ? "opacity-60" : ""}`}>
              {data?.items.map(item => {
                const s = item.summary;
                return (
                  <li key={item.id}>
                    <button
                      type="button"
                      onClick={() => router.push(`/admin/notes/${item.id}`)}
                      className="w-full text-left px-4 sm:px-5 py-3 hover:bg-slate-50 transition-colors flex items-center gap-3"
                    >
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex items-baseline gap-2 flex-wrap">
                          <span className="text-sm font-semibold text-slate-800">{studentLabel(item.student)}</span>
                          {item.student.student_number && <span className="text-xs text-slate-400">{item.student.student_number}</span>}
                          <span className="text-xs text-slate-400">{formatDateTime(item.created_at)}</span>
                        </div>
                        <p className="text-xs text-slate-500 truncate">{item.title ?? "(ファイル名なし)"}</p>
                        <div className="flex items-center gap-1.5 flex-wrap">
                          {s.total === 0 ? (
                            <Chip className="bg-slate-100 border-slate-200 text-slate-500">採点なし</Chip>
                          ) : (
                            <>
                              <Chip className="bg-emerald-50 border-emerald-200 text-emerald-700">正解 {s.ok}/{s.total}</Chip>
                              {s.ng > 0 && <Chip className="bg-red-50 border-red-200 text-red-600">要確認 {s.ng}</Chip>}
                              {s.unknown > 0 && <Chip className="bg-slate-100 border-slate-200 text-slate-500">判定不能 {s.unknown}</Chip>}
                            </>
                          )}
                          {item.unit_tags.slice(0, 3).map(t => <Chip key={t} className="bg-sky-50 border-sky-100 text-sky-700">{t}</Chip>)}
                        </div>
                      </div>
                      <ChevronRight size={16} className="text-slate-300 flex-shrink-0" />
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        {data && total > PAGE_SIZE && (
          <div className="flex items-center justify-between text-sm text-slate-500">
            <span>{total}件中 {page * PAGE_SIZE + 1}–{Math.min(total, (page + 1) * PAGE_SIZE)}件</span>
            <div className="flex items-center gap-2">
              <button type="button" disabled={page === 0 || loading} onClick={() => setPage(p => p - 1)}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 disabled:opacity-40 hover:bg-slate-50">
                <ChevronLeft size={14} />前へ
              </button>
              <button type="button" disabled={page >= lastPage || loading} onClick={() => setPage(p => p + 1)}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 disabled:opacity-40 hover:bg-slate-50">
                次へ<ChevronRight size={14} />
              </button>
            </div>
          </div>
        )}
      </div>
    </main>
  );
}