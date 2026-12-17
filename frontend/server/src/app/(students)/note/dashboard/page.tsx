"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { fetchDashboard, parseApiDate, type DashboardData } from "@/lib/api/notes";
import { MathJax, MathJaxSetup } from "@/components/shared/MathJax";
import {
  BarChart2, BookOpen, CheckCircle2, XCircle,
  TrendingUp, History, FileText, AlertCircle
} from "lucide-react";
import TcAccessTime from "@/components/tc_access_time";

function TagBar({ name, count, max, color }: { name: string; count: number; max: number; color: string }) {
  const pct = max > 0 ? Math.round((count / max) * 100) : 0;
  return (
    <div className="flex items-center gap-3">
      <div className="w-20 sm:w-28 text-xs text-slate-600 truncate shrink-0" title={name}>{name}</div>
      <div className="flex-1 bg-slate-100 rounded-full h-2">
        <div className={`h-2 rounded-full ${color} transition-all duration-500`} style={{ width: `${pct}%` }} />
      </div>
      <div className="text-xs text-slate-500 w-6 text-right">{count}</div>
    </div>
  );
}

function RecommendCard({ question }: {
  question: {
    id: number;
    title: string;
    question_type: string;
    difficulty: number | null;
    question: string;
    answer: string;
    matched_tags: string[];
  }
}) {
  const [showAnswer, setShowAnswer] = useState(false);

  return (
    <div className="px-3 sm:px-5 py-4">
      <div className="flex items-start justify-between gap-4 mb-3">
        <div className="flex-1 min-w-0">
          <p className="text-sm font-medium text-slate-700">{question.title}</p>
          <div className="flex items-center gap-2 mt-1 flex-wrap">
            {question.matched_tags.map(tag => (
              <span key={tag} className="text-[10px] bg-amber-50 text-amber-600 border border-amber-100 px-2 py-0.5 rounded-full">
                {tag}
              </span>
            ))}
          </div>
        </div>
      </div>

      <div className="bg-slate-50 rounded-xl p-3 sm:p-4 mb-3 overflow-x-auto">
        <p className="text-xs font-medium text-slate-500 mb-2">問題</p>
        <MathJaxSetup>
          <MathJax text={question.question} />
        </MathJaxSetup>
      </div>

      {showAnswer && question.answer && (
        <div className="bg-emerald-50 rounded-xl p-3 sm:p-4 mb-3 border border-emerald-100 overflow-x-auto">
          <p className="text-xs font-medium text-emerald-600 mb-2">解答</p>
          <MathJaxSetup>
            <MathJax text={question.answer} />
          </MathJaxSetup>
        </div>
      )}

      <div className="flex items-center gap-2">
        <button
          type="button"
          className={`text-xs px-4 py-2.5 sm:py-2 rounded-lg border font-medium transition-colors ${
            showAnswer
              ? "bg-slate-100 text-slate-600 border-slate-200 hover:bg-slate-200"
              : "bg-emerald-50 text-emerald-600 border-emerald-200 hover:bg-emerald-100"
          }`}
          onClick={() => setShowAnswer(v => !v)}
        >
          {showAnswer ? "解答を隠す" : "解答を見る"}
        </button>
      </div>
    </div>
  );
}

function AccuracyTimeline({ data, overallAccuracy }: { data: DashboardData["timeline"]; overallAccuracy: number }) {
  const [tooltip, setTooltip] = useState<{
    x: number; y: number; item: DashboardData["timeline"][0]
  } | null>(null);
  const [hoveredIndex, setHoveredIndex] = useState<number | null>(null);
  // グラフの幅は、画面(枠)の幅に合わせる。固定の幅だと、スマホで文字が小さくなりすぎる
  const wrapRef = useRef<HTMLDivElement>(null);
  const [boxWidth, setBoxWidth] = useState(600);

  useEffect(() => {
    const el = wrapRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const update = () => setBoxWidth(Math.max(240, Math.round(el.clientWidth)));
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, [data.length]);

  if (data.length === 0) {
    return (
      <div className="rounded-2xl border border-slate-200/90 bg-white shadow-sm overflow-hidden">
        <div className="px-4 sm:px-5 py-4 border-b border-slate-100 bg-slate-50/60">
          <div className="flex items-center gap-2">
            <TrendingUp size={15} className="text-emerald-600" />
            <span className="text-sm font-semibold text-slate-800">正答率の推移</span>
          </div>
          <p className="text-xs text-slate-400 mt-1">ノートを解析するたびに更新されます</p>
        </div>
        <div className="flex items-center justify-center h-40 text-xs text-slate-400">
          まだデータがありません
        </div>
      </div>
    );
  }

  const W = Math.min(boxWidth, 760);
  const compact = W < 480;
  const H = compact ? 170 : 190;
  const padL = compact ? 34 : 40;
  const padR = 16;
  const padT = 16;
  const padB = 36;
  const chartW = W - padL - padR;
  const chartH = H - padT - padB;

  const n = data.length;
  const xStep = n > 1 ? chartW / (n - 1) : chartW;

  const toX = (i: number) => padL + (n > 1 ? i * xStep : chartW / 2);
  const toY = (v: number) => padT + chartH - (v / 100) * chartH;

  const polyline = data.map((d, i) => `${toX(i)},${toY(d.accuracy)}`).join(" ");
  const refY = toY(overallAccuracy);

  // グラデーション塗りつぶし用パス
  const areaPath = `
    M ${toX(0)},${toY(data[0].accuracy)}
    ${data.map((d, i) => `L ${toX(i)},${toY(d.accuracy)}`).join(" ")}
    L ${toX(n - 1)},${padT + chartH}
    L ${toX(0)},${padT + chartH}
    Z
  `;

  // X軸ラベルを間引く（最大10件）
  const maxLabels = Math.max(3, Math.floor(W / (compact ? 70 : 80)));
  const labelStep = n <= maxLabels ? 1 : Math.ceil(n / maxLabels);
  const labelIndices = new Set<number>();
  for (let i = 0; i < n; i += labelStep) labelIndices.add(i);
  // 最後のインデックスは直前のラベルと近すぎる場合はスキップ
  const lastSteppedIndex = Math.floor((n - 1) / labelStep) * labelStep;
  if (n - 1 - lastSteppedIndex >= labelStep / 2) {
    labelIndices.add(n - 1);
  }

  // データが多い場合はドットを小さく・少なく
  const showAllDots = n <= 30;
  const dotR = n <= 30 ? 4 : 3;

  return (
    <div className="rounded-2xl border border-slate-200/90 bg-white shadow-sm overflow-hidden">
      <div className="px-4 sm:px-5 py-4 border-b border-slate-100 bg-slate-50/60">
        <div className="flex items-center justify-between gap-3">
          <div>
            <div className="flex items-center gap-2">
              <TrendingUp size={15} className="text-emerald-600" />
              <span className="text-sm font-semibold text-slate-800">正答率の推移</span>
            </div>
            <p className="text-xs text-slate-400 mt-1">解析を重ねるごとの累積正答率の変化</p>
          </div>
          <div className="text-right">
            <div className="text-xs text-slate-400">現在の正答率</div>
            <div className="text-lg font-bold text-emerald-600">{overallAccuracy}%</div>
          </div>
        </div>
      </div>
      <div className="p-3 sm:p-5">
      <div className="relative" ref={wrapRef}>
        <svg
          viewBox={`0 0 ${W} ${H}`}
          width={W}
          height={H}
          className="block max-w-full"
          onMouseLeave={() => { setTooltip(null); setHoveredIndex(null); }}
        >
          <defs>
            <linearGradient id="areaGrad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#0ea5e9" stopOpacity="0.15" />
              <stop offset="100%" stopColor="#0ea5e9" stopOpacity="0" />
            </linearGradient>
          </defs>

          {/* グリッド線 */}
          {[0, 25, 50, 75, 100].map(v => (
            <g key={v}>
              <line
                x1={padL} y1={toY(v)} x2={W - padR} y2={toY(v)}
                stroke="#f1f5f9" strokeWidth="1"
              />
              <text x={padL - 6} y={toY(v) + 4} textAnchor="end" fontSize="10" fill="#94a3b8">
                {v}%
              </text>
            </g>
          ))}

          {/* 基準線（全体正答率） */}
          <line
            x1={padL} y1={refY} x2={W - padR} y2={refY}
            stroke="#10b981" strokeWidth="1" strokeDasharray="4 4" opacity="0.5"
          />

          {/* グラデーション塗りつぶし */}
          <path d={areaPath} fill="url(#areaGrad)" />

          {/* 折れ線 */}
          <polyline
            points={polyline}
            fill="none"
            stroke="#0ea5e9"
            strokeWidth="2"
            strokeLinejoin="round"
            strokeLinecap="round"
          />

          {/* データポイント（間引き表示 or ホバー時のみ） */}
          {data.map((d, i) => {
            const isHovered = hoveredIndex === i;
            const showDot = showAllDots || isHovered;
            return (
              <g key={i}>
                {/* ホバー検知用の透明な広いエリア */}
                <rect
                  x={toX(i) - xStep / 2}
                  y={padT}
                  width={xStep}
                  height={chartH}
                  fill="transparent"
                  style={{ cursor: "pointer" }}
                  onMouseEnter={() => {
                    setHoveredIndex(i);
                    setTooltip({ x: toX(i) / W * 100, y: toY(d.accuracy) / H * 100, item: d });
                  }}
                  onClick={() => {
                    // タッチ端末ではホバーできないので、タップでも表示する
                    setHoveredIndex(i);
                    setTooltip({ x: toX(i) / W * 100, y: toY(d.accuracy) / H * 100, item: d });
                  }}
                />
                {/* ドット */}
                {showDot && (
                  <circle
                    cx={toX(i)} cy={toY(d.accuracy)}
                    r={isHovered ? dotR + 2 : dotR}
                    fill={isHovered ? "#0284c7" : "#0ea5e9"}
                    stroke="white"
                    strokeWidth="2"
                    style={{ pointerEvents: "none", transition: "r 0.1s ease" }}
                  />
                )}
              </g>
            );
          })}

          {/* X軸ラベル（間引き） */}
          {data.map((d, i) => (
            labelIndices.has(i) ? (
              <text
                key={i}
                x={toX(i)} y={H - 4}
                textAnchor="middle" fontSize={compact ? 9 : 10} fill="#94a3b8"
              >
                {d.date}
              </text>
            ) : null
          ))}
        </svg>

        {/* ツールチップ */}
        {tooltip && (
          <div
            className="absolute pointer-events-none bg-white border border-slate-200 rounded-lg shadow-lg px-3 py-2 text-xs z-10 whitespace-nowrap"
            style={{
              left: `${Math.min(Math.max(tooltip.x, 10), 75)}%`,
              top: `${Math.max(tooltip.y - 10, 5)}%`,
              transform: "translate(-50%, -100%)",
            }}
          >
            <div className="font-medium text-slate-700 truncate max-w-[200px]">
              {tooltip.item.date}｜{tooltip.item.note_title}
            </div>
            <div className="text-emerald-600 font-bold mt-1">
              累積正答率: {tooltip.item.accuracy}%
            </div>
          </div>
        )}
      </div>
      </div>
    </div>
  );
}

export default function DashboardPage() {
  const router = useRouter();
  const [data, setData] = useState<DashboardData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchDashboard()
      .then(setData)
      .catch(() => setError("データの取得に失敗しました。"))
      .finally(() => setLoading(false));
  }, []);

  const maxErrorCount = data?.error_tag_ranking[0]?.[1] ?? 1;
  const maxUnitCount = data?.unit_tag_ranking[0]?.[1] ?? 1;

  return (
    <main className="min-h-screen bg-slate-100 pb-16 pt-16">
      <TcAccessTime page="student_note_dashboard" />
      <div className="mx-auto w-full max-w-5xl space-y-4 sm:space-y-6 px-3 sm:px-6 lg:px-8">

        {/* ヘッダー */}
        <div className="flex items-center justify-between gap-2 flex-wrap pb-4 border-b border-slate-200">
          <h1 className="text-lg sm:text-xl font-semibold text-slate-800 flex items-center gap-3">
            <span className="block w-1 h-5 rounded bg-sky-600" />
            学習ダッシュボード
          </h1>
          <div className="flex gap-2">
            <button
              type="button"
              className="flex items-center gap-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-slate-600 text-sm px-3 sm:px-4 py-2 transition-colors"
              onClick={() => router.push("/note/history")}
            >
              <History size={14} />
              履歴
            </button>
            <button
              type="button"
              className="flex items-center gap-2 rounded-xl bg-sky-600 hover:bg-sky-700 text-white text-sm font-semibold px-3 sm:px-4 py-2 transition-colors shadow-sm whitespace-nowrap"
              onClick={() => router.push("/note")}
            >
              <FileText size={14} />
              ノート解析
            </button>
          </div>
        </div>

        {loading && (
          <div className="flex justify-center py-20">
            <div className="w-8 h-8 rounded-full border-2 border-sky-400 border-t-transparent animate-spin" />
          </div>
        )}

        {error && (
          <div className="rounded-2xl border border-red-200 bg-red-50 p-6 text-center text-sm text-red-600">
            {error}
          </div>
        )}

        {data && (
          <>
            {/* サマリーカード */}
            <div className="grid grid-cols-1 min-[480px]:grid-cols-2 gap-3 sm:gap-4">
              {/* 総解析枚数 */}
              <div className="rounded-2xl border border-slate-200/90 bg-white shadow-sm p-4 sm:p-5 flex items-center gap-4">
                <div className="w-10 h-10 rounded-xl flex items-center justify-center bg-sky-50 flex-shrink-0">
                  <FileText size={20} className="text-sky-600" />
                </div>
                <div>
                  <div className="text-xs font-medium text-slate-400 tracking-wide">総解析枚数</div>
                  <div className="text-2xl font-bold text-slate-800">
                    {data.total_notes} <span className="text-sm font-normal text-slate-500">枚</span>
                  </div>
                </div>
              </div>

              {/* 正答率 */}
              <div className="rounded-2xl border border-slate-200/90 bg-white shadow-sm p-4 sm:p-5 flex items-center gap-4">
                <svg width="64" height="64" viewBox="0 0 64 64" className="flex-shrink-0">
                  <circle cx="32" cy="32" r="26" fill="none" stroke="#e2e8f0" strokeWidth="7" />
                  <circle
                    cx="32" cy="32" r="26" fill="none" stroke="#10b981" strokeWidth="7"
                    strokeDasharray={2 * Math.PI * 26}
                    strokeDashoffset={2 * Math.PI * 26 - (data.accuracy / 100) * 2 * Math.PI * 26}
                    strokeLinecap="round" transform="rotate(-90 32 32)"
                    style={{ transition: "stroke-dashoffset 0.8s ease" }}
                  />
                  <text x="32" y="36" textAnchor="middle" fontSize="11" fontWeight="700" fill="#1e293b">
                    {data.accuracy}%
                  </text>
                </svg>
                <div>
                  <div className="text-xs font-medium text-slate-400 tracking-wide">正答率</div>
                  <div className="text-2xl font-bold text-slate-800">
                    {data.accuracy}<span className="text-sm font-normal text-slate-500">%</span>
                  </div>
                  <div className="text-xs text-slate-400 mt-0.5">{data.correct_problems} / {data.total_problems} 問</div>
                </div>
              </div>
            </div>

            {/* 正答率の推移グラフ */}
            <AccuracyTimeline
              data={data.timeline}
              overallAccuracy={data.accuracy}
            />

            {/* タグランキング */}
            <div className="grid gap-4 sm:gap-5 lg:grid-cols-2">
              {/* ミスタグ */}
              <div className="rounded-2xl border border-slate-200/90 bg-white shadow-sm overflow-hidden">
                <div className="px-4 sm:px-5 py-4 border-b border-slate-100 bg-slate-50/60">
                  <div className="flex items-center gap-2">
                    <AlertCircle size={15} className="text-red-500" />
                    <span className="text-sm font-semibold text-slate-800">よく出るミスのパターン</span>
                  </div>
                  <p className="text-xs text-slate-400 mt-1">AIが分析した間違いの傾向</p>
                </div>
                <div className="p-4 sm:p-5 space-y-3">
                  {data.error_tag_ranking.length === 0 ? (
                    <p className="text-xs text-slate-400 text-center py-4">まだデータがありません</p>
                  ) : (
                    data.error_tag_ranking.map(([name, count]) => (
                      <TagBar key={name} name={name} count={count} max={maxErrorCount} color="bg-red-400" />
                    ))
                  )}
                </div>
              </div>

              {/* 単元タグ */}
              <div className="rounded-2xl border border-slate-200/90 bg-white shadow-sm overflow-hidden">
                <div className="px-4 sm:px-5 py-4 border-b border-slate-100 bg-slate-50/60">
                  <div className="flex items-center gap-2">
                    <BookOpen size={15} className="text-sky-600" />
                    <span className="text-sm font-semibold text-slate-800">学習した単元</span>
                  </div>
                  <p className="text-xs text-slate-400 mt-1">解析したノートの単元分布</p>
                </div>
                <div className="p-4 sm:p-5 space-y-3">
                  {data.unit_tag_ranking.length === 0 ? (
                    <p className="text-xs text-slate-400 text-center py-4">まだデータがありません</p>
                  ) : (
                    data.unit_tag_ranking.map(([name, count]) => (
                      <TagBar key={name} name={name} count={count} max={maxUnitCount} color="bg-sky-400" />
                    ))
                  )}
                </div>
              </div>
            </div>

            {/* 最近のノート */}
            <div className="rounded-2xl border border-slate-200/90 bg-white shadow-sm overflow-hidden">
              <div className="px-4 sm:px-5 py-4 border-b border-slate-100 bg-slate-50/60">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <History size={15} className="text-slate-600" />
                    <span className="text-sm font-semibold text-slate-800">最近の解析</span>
                  </div>
                  <button
                    type="button"
                    className="text-xs text-sky-600 hover:text-sky-700"
                    onClick={() => router.push("/note/history")}
                  >
                    すべて見る →
                  </button>
                </div>
              </div>
              <div className="divide-y divide-slate-100">
                {data.recent_notes.length === 0 ? (
                  <p className="text-xs text-slate-400 text-center py-8">まだノートがありません</p>
                ) : (
                  data.recent_notes.map((note) => (
                    <div
                      key={note.id}
                      className="px-3 sm:px-5 py-4 flex items-center gap-3 sm:gap-4 hover:bg-slate-50 transition-colors cursor-pointer"
                      onClick={() => router.push(`/note/history/${note.id}`)}
                    >
                      <div className="hidden min-[400px]:flex w-9 h-9 rounded-xl bg-sky-50 items-center justify-center flex-shrink-0">
                        <FileText size={16} className="text-sky-600" />
                      </div>
                      <div className="flex-1 min-w-0">
                        <p className="text-sm font-medium text-slate-700 truncate">{note.title ?? "無題"}</p>
                        <div className="flex items-center gap-2 mt-1 flex-wrap">
                          {note.unit_tags.map(tag => (
                            <span key={tag} className="text-[10px] bg-sky-50 text-sky-600 border border-sky-100 px-2 py-0.5 rounded-full">{tag}</span>
                          ))}
                          {note.error_tags.map(tag => (
                            <span key={tag} className="text-[10px] bg-red-50 text-red-500 border border-red-100 px-2 py-0.5 rounded-full">{tag}</span>
                          ))}
                        </div>
                      </div>
                      <div className="text-right flex-shrink-0">
                        <div className={`text-sm font-semibold ${note.total > 0 && note.correct === note.total ? "text-emerald-600" : "text-slate-700"}`}>
                          {note.total > 0 ? `${note.correct}/${note.total}` : "-"}
                        </div>
                        <div className="text-[10px] text-slate-400 mt-0.5">
                          {parseApiDate(note.created_at).toLocaleDateString("ja-JP")}
                        </div>
                      </div>
                    </div>
                  ))
                )}
              </div>
            </div>

            {/* おすすめの演習問題 */}
            {data.recommended_questions.length > 0 && (
              <div className="rounded-2xl border border-slate-200/90 bg-white shadow-sm overflow-hidden">
                <div className="px-4 sm:px-5 py-4 border-b border-slate-100 bg-gradient-to-r from-amber-50 to-white">
                  <div className="flex items-center gap-2">
                    <BookOpen size={15} className="text-amber-600" />
                    <span className="text-sm font-semibold text-slate-800">おすすめの演習問題</span>
                  </div>
                  <p className="text-xs text-slate-400 mt-1">
                    よく間違えている単元に関連する問題です
                  </p>
                </div>
                <div className="divide-y divide-slate-100">
                  {data.recommended_questions.map((q) => (
                    <RecommendCard key={q.id} question={q} />
                  ))}
                </div>
              </div>
            )}
          </>
        )}
      </div>
    </main>
  );
}