"use client";

// ─────────────────────────────────────────────
// 推薦された演習問題を、その場で1問だけ解く部品
//
// 対応する形式: mcq(選択式) / numeric(数値) / multiple_numeric(数値の穴埋め)
//   記述式(descriptive)は、推薦の段階で除いている(notes_router.py の PRACTICE_TYPES)。
// 正誤は、この画面に表示するだけで、記録はしない。
//
// 判定のルールは、演習ページ
//   app/(students)/weekflows/[course_id]/[week_id]/.../page.tsx の checkAnswer
// と同じにしている。向こうの判定や問題の形式が変わったら、こちらも合わせること。
// ─────────────────────────────────────────────

import { useState } from "react";
import { CheckCircle2, XCircle, Lightbulb, RotateCw, PencilLine } from "lucide-react";
import { MathJax, MathJaxSetup } from "@/components/shared/MathJax";
import type { RecommendQuestion } from "@/lib/api/notes";

type Choice = { choice_id: string; choice_text: string };
type Blank = { blank_id: string; label: string; answers: number[]; tolerance?: number };
type Answers = Record<string, string>;

// 全角数字などを半角にそろえる(演習ページの normalizeNumericInput と同じ)
function normalizeNumericInput(value: string): string {
  return value
    .replace(/[０-９]/g, s => String.fromCharCode(s.charCodeAt(0) - 0xfee0))
    .replace("．", ".")
    .replace(/[－ー]/g, "-")
    .replace(/[，、]/g, ",")
    .replace(/,/g, "");
}

function matchesNumber(raw: string | undefined, answers: number[], tolerance: number): boolean {
  const num = raw != null && raw !== "" ? Number.parseFloat(String(raw).trim()) : NaN;
  return !Number.isNaN(num) && answers.some(a => Math.abs(num - a) <= tolerance);
}

// 演習ページの checkAnswer と同じルール
function checkAnswer(type: string, content: Record<string, unknown>, input: Answers): boolean {
  if (type === "mcq") {
    return input.choice === (content.answer as string);
  }
  if (type === "numeric") {
    return matchesNumber(input.value, (content.answers as number[]) ?? [], (content.tolerance as number) ?? 0);
  }
  if (type === "multiple_numeric") {
    const blanks = (content.blanks as Blank[]) ?? [];
    return blanks.length > 0 && blanks.every(b => matchesNumber(input[`blank_${b.blank_id}`], b.answers ?? [], b.tolerance ?? 0));
  }
  return false;
}

// 間違えたときに見せる正解
function correctAnswerText(type: string, content: Record<string, unknown>): string {
  if (type === "mcq") {
    const choices = (content.choices as Choice[]) ?? [];
    const c = choices.find(x => x.choice_id === content.answer);
    return c ? c.choice_text : String(content.answer ?? "");
  }
  if (type === "numeric") {
    return ((content.answers as number[]) ?? []).join(" または ");
  }
  if (type === "multiple_numeric") {
    return ((content.blanks as Blank[]) ?? [])
      .map(b => `${b.label}: ${(b.answers ?? []).join(" または ")}`)
      .join("\n\n");
  }
  return "";
}

function isFilled(type: string, content: Record<string, unknown>, input: Answers): boolean {
  if (type === "mcq") return !!input.choice;
  if (type === "numeric") return (input.value ?? "").trim() !== "";
  if (type === "multiple_numeric") {
    return ((content.blanks as Blank[]) ?? []).every(b => (input[`blank_${b.blank_id}`] ?? "").trim() !== "");
  }
  return false;
}

export function PracticeQuestion({ question }: { question: RecommendQuestion }) {
  const type = question.question_type;
  const content = (question.content_data ?? {}) as Record<string, unknown>;
  const questionText = (content.question as string) ?? question.question ?? "";
  const hint = (content.hint as string) ?? "";
  const comment = (content.answer_comment as string) ?? "";

  const [open, setOpen] = useState(false);
  const [input, setInput] = useState<Answers>({});
  const [result, setResult] = useState<boolean | null>(null);
  const [showHint, setShowHint] = useState(false);
  const [showCorrect, setShowCorrect] = useState(false);

  const set = (key: string, value: string) => setInput(prev => ({ ...prev, [key]: value }));
  const submitted = result !== null;
  const canSubmit = !submitted && isFilled(type, content, input);

  const submit = () => {
    if (!canSubmit) return;
    setResult(checkAnswer(type, content, input));
  };
  const retry = () => {
    setInput({});
    setResult(null);
    setShowCorrect(false);
  };

  // 問題文・ヒント・解説などの本文: 文字を小さめにそろえ、長い文字列は折り返し、広い数式は枠の中で横にスクロールする
  // 問題文が Markdown の見出し(# Q1 …)で書かれていると、見出しの大きな文字で出るので、見出しも本文と同じ大きさにそろえる
  const bodyClass =
    "break-words leading-relaxed text-[0.8125rem] sm:text-sm [&_h1]:!text-[0.9375rem] [&_h1]:!font-semibold [&_h1]:!leading-relaxed [&_h1]:!m-0 [&_h1]:!p-0 [&_h1]:!border-0 [&_h2]:!text-[0.9375rem] [&_h2]:!font-semibold [&_h2]:!leading-relaxed [&_h2]:!m-0 [&_h2]:!p-0 [&_h2]:!border-0 [&_h3]:!text-[0.9375rem] [&_h3]:!font-semibold [&_h3]:!leading-relaxed [&_h3]:!m-0 [&_h3]:!p-0 [&_h3]:!border-0 [&_h4]:!text-[0.9375rem] [&_h4]:!font-semibold [&_h4]:!leading-relaxed [&_h4]:!m-0 [&_h4]:!p-0 [&_h4]:!border-0 [&_h5]:!text-[0.9375rem] [&_h5]:!font-semibold [&_h5]:!leading-relaxed [&_h5]:!m-0 [&_h5]:!p-0 [&_h5]:!border-0 [&_h6]:!text-[0.9375rem] [&_h6]:!font-semibold [&_h6]:!leading-relaxed [&_h6]:!m-0 [&_h6]:!p-0 [&_h6]:!border-0 [&_mjx-container]:!text-[1em] [&_mjx-container]:max-w-full [&_mjx-container]:overflow-x-auto [&_mjx-container]:overflow-y-hidden";

  const inputClass =
    "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-base focus:outline-none focus:ring-2 focus:ring-sky-300 disabled:bg-slate-50";

  return (
    <MathJaxSetup>
      <div className="p-3 sm:p-5 flex flex-col gap-3 min-w-0">
        <div>
          <p className="text-[0.8125rem] sm:text-sm font-semibold text-slate-700 break-words">{question.title}</p>
          {question.matched_tags.length > 0 && (
            <div className="flex items-center gap-1.5 mt-1 flex-wrap">
              {question.matched_tags.map(tag => (
                <span key={tag} className="text-[0.625rem] bg-amber-50 text-amber-600 border border-amber-100 px-2 py-0.5 rounded-full">{tag}</span>
              ))}
            </div>
          )}
        </div>

        <div className={`bg-slate-50 rounded-xl p-3 sm:p-4 overflow-x-auto min-w-0 ${bodyClass}`}>
          <MathJax text={questionText} />
        </div>

        {!open ? (
          <button type="button" onClick={() => setOpen(true)}
            className="w-full flex items-center justify-center gap-1.5 text-sm py-2.5 rounded-xl border font-medium bg-sky-50 text-sky-700 border-sky-200 hover:bg-sky-100 transition-colors">
            <PencilLine size={14} />解いてみる
          </button>
        ) : (
          <div className="flex flex-col gap-3">
            {hint && (
              <div>
                <button type="button" onClick={() => setShowHint(v => !v)}
                  className="flex items-center gap-1 text-xs text-slate-500 hover:text-slate-700">
                  <Lightbulb size={13} className={showHint ? "text-amber-500" : ""} />
                  {showHint ? "ヒントを隠す" : "ヒントを見る"}
                </button>
                {showHint && (
                  <div className={`mt-2 rounded-lg border border-amber-200 bg-amber-50/60 p-3 overflow-x-auto min-w-0 ${bodyClass}`}>
                    <MathJax text={hint} />
                  </div>
                )}
              </div>
            )}

            {/* 回答欄 */}
            {type === "mcq" && (
              <div className="space-y-2">
                {((content.choices as Choice[]) ?? []).map(choice => {
                  const selected = input.choice === choice.choice_id;
                  return (
                    <label key={choice.choice_id}
                      className={`flex items-center gap-3 p-3 border rounded-xl text-[0.8125rem] sm:text-sm transition-colors min-w-0 ${
                        submitted ? "cursor-default" : "cursor-pointer"
                      } ${selected ? "bg-sky-50 border-sky-300" : "bg-white border-slate-200 hover:bg-slate-50"}`}>
                      <input type="radio" name={`practice-${question.id}`} checked={selected} disabled={submitted}
                        onChange={() => set("choice", choice.choice_id)} className="h-4 w-4" />
                      <span className={`flex-1 min-w-0 overflow-x-auto ${bodyClass}`}><MathJax text={choice.choice_text} /></span>
                    </label>
                  );
                })}
              </div>
            )}

            {type === "numeric" && (
              <input type="text" inputMode="decimal" placeholder="数値を入力" disabled={submitted}
                value={input.value ?? ""}
                onChange={e => set("value", normalizeNumericInput(e.target.value))}
                onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); submit(); } }}
                className={inputClass} />
            )}

            {type === "multiple_numeric" && (
              <div className="space-y-2">
                {((content.blanks as Blank[]) ?? []).map(blank => (
                  <div key={blank.blank_id}>
                    <label className="block text-xs font-medium text-slate-600 mb-1">{blank.label}</label>
                    <input type="text" inputMode="decimal" disabled={submitted}
                      value={input[`blank_${blank.blank_id}`] ?? ""}
                      onChange={e => set(`blank_${blank.blank_id}`, normalizeNumericInput(e.target.value))}
                      className={inputClass} />
                  </div>
                ))}
              </div>
            )}

            {!submitted ? (
              <button type="button" onClick={submit} disabled={!canSubmit}
                className="w-full text-sm py-2.5 rounded-xl font-semibold bg-sky-600 text-white hover:bg-sky-700 disabled:opacity-40 disabled:cursor-not-allowed transition-colors">
                解答する
              </button>
            ) : (
              <div className={`rounded-xl border p-3 sm:p-4 ${result ? "border-emerald-200 bg-emerald-50/60" : "border-red-200 bg-red-50/50"}`}
                role="status">
                <p className={`flex items-center gap-2 text-sm font-semibold ${result ? "text-emerald-700" : "text-red-700"}`}>
                  {result ? <CheckCircle2 size={18} /> : <XCircle size={18} />}
                  {result ? "正解！" : "不正解"}
                </p>

                {!result && showCorrect && (
                  <div className={`mt-2 rounded-lg bg-white border border-slate-200 p-3 overflow-x-auto min-w-0 ${bodyClass}`}>
                    <p className="text-xs font-medium text-slate-500 mb-1">正解</p>
                    <MathJax text={correctAnswerText(type, content)} />
                  </div>
                )}

                {comment && (result || showCorrect) && (
                  <div className={`mt-2 rounded-lg bg-white border border-slate-200 p-3 overflow-x-auto min-w-0 ${bodyClass}`}>
                    <p className="text-xs font-medium text-slate-500 mb-1">解説</p>
                    <MathJax text={comment} />
                  </div>
                )}

                <div className="mt-3 flex items-center gap-2 flex-wrap">
                  {!result && (
                    <button type="button" onClick={retry}
                      className="flex items-center gap-1.5 text-xs px-3 py-2 rounded-lg bg-sky-600 text-white font-medium hover:bg-sky-700">
                      <RotateCw size={13} />もう一度解く
                    </button>
                  )}
                  {!result && !showCorrect && (
                    <button type="button" onClick={() => setShowCorrect(true)}
                      className="text-xs px-3 py-2 rounded-lg border border-slate-200 bg-white text-slate-600 hover:bg-slate-50">
                      正解を見る
                    </button>
                  )}
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </MathJaxSetup>
  );
}