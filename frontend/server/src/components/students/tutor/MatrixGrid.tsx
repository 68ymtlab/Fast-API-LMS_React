"use client";

// 行列の入力欄（表に1マスずつ入れて送る）。移植元: tutor/playground/static/app.js の「行列の入力欄」
//   送るのは {name, rows: string[][], operation}（POST /api/tutor/message の matrix）。計算はしない。
//   空のマスは 0。読めないマス（赤枠）があるときは送らない。「1 2 3 / 4 5 6」を貼り付けて埋めることもできる
import { X } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import {
	isValidCell,
	matrixLatex,
	normalizeCell,
	OP_JA,
	parseMatrixPaste,
	protectMath,
	type V2Matrix,
} from "@/lib/tutor/v2";
import { SafeMathJax } from "./SafeMathJax";

const SIZES = [1, 2, 3, 4, 5];

export function MatrixGrid({
	disabled,
	onSend,
	onClose,
}: {
	disabled: boolean;
	onSend: (m: V2Matrix) => void;
	onClose: () => void;
}) {
	const [rows, setRows] = useState(3);
	const [cols, setCols] = useState(3);
	const [cells, setCells] = useState<string[][]>([]);
	const [name, setName] = useState("A");
	const [op, setOp] = useState("");
	const [paste, setPaste] = useState("");
	const [error, setError] = useState<string | null>(null);

	const cell = (r: number, c: number) => cells[r]?.[c] ?? "";
	const setCell = (r: number, c: number, v: string) =>
		setCells((prev) => {
			const next = prev.map((row) => [...row]);
			while (next.length <= r) next.push([]);
			next[r][c] = v;
			return next;
		});
	const read = (): { m: V2Matrix; bad: number } => {
		let bad = 0;
		const out: string[][] = [];
		for (let r = 0; r < rows; r++) {
			const row: string[] = [];
			for (let c = 0; c < cols; c++) {
				const v = cell(r, c);
				if (!isValidCell(v)) bad++;
				row.push(normalizeCell(v));
			}
			out.push(row);
		}
		return {
			m: { name: name.trim() || "A", rows: out, operation: op || null },
			bad,
		};
	};
	const send = () => {
		if (disabled) return;
		const { m, bad } = read();
		if (bad) {
			setError(`読めないマスが ${bad} 個あります（赤枠）。`);
			return;
		}
		setError(null);
		onSend(m);
	};
	const applyPaste = () => {
		const parsed = parseMatrixPaste(paste);
		if (!parsed.length) return;
		setRows(parsed.length);
		setCols(Math.max(...parsed.map((r) => r.length)));
		setCells(parsed);
		setPaste("");
	};

	const preview = matrixLatex(read().m);
	const selectCls = "h-7 rounded-md border bg-background px-1 text-xs";

	return (
		<div className="rounded-xl border bg-background p-3 shadow-sm">
			<div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs text-muted-foreground">
				<span className="text-sm font-semibold text-foreground">
					行列を入力
				</span>
				<label className="flex items-center gap-1">
					名前
					<input
						value={name}
						onChange={(e) => setName(e.target.value.slice(0, 8))}
						className="h-7 w-10 rounded-md border bg-background text-center"
					/>
				</label>
				<label className="flex items-center gap-1">
					<select
						value={rows}
						onChange={(e) => setRows(Number(e.target.value))}
						className={selectCls}
					>
						{SIZES.map((n) => (
							<option key={n} value={n}>
								{n}
							</option>
						))}
					</select>
					行 ×
					<select
						value={cols}
						onChange={(e) => setCols(Number(e.target.value))}
						className={selectCls}
					>
						{SIZES.map((n) => (
							<option key={n} value={n}>
								{n}
							</option>
						))}
					</select>
					列
				</label>
				<label className="flex items-center gap-1">
					やりたいこと
					<select
						value={op}
						onChange={(e) => setOp(e.target.value)}
						className={`${selectCls} max-w-56`}
					>
						<option value="">（文で書く・おまかせ）</option>
						{Object.entries(OP_JA).map(([k, v]) => (
							<option key={k} value={k}>
								{v}
							</option>
						))}
					</select>
				</label>
				<button
					type="button"
					onClick={onClose}
					className="ml-auto rounded p-1 hover:bg-muted"
					aria-label="行列の入力欄を閉じる"
				>
					<X className="h-3.5 w-3.5" />
				</button>
			</div>
			<div className="mt-3 flex flex-wrap items-start gap-4">
				<div
					className="grid gap-1 rounded-md border-x-2 border-foreground/60 px-2.5 py-1.5"
					style={{ gridTemplateColumns: `repeat(${cols}, auto)` }}
				>
					{Array.from({ length: rows * cols }, (_, i) => {
						const r = Math.floor(i / cols);
						const c = i % cols;
						const v = cell(r, c);
						const bad = !isValidCell(v);
						const augmented = op === "solve" && c === cols - 1;
						return (
							<input
								key={`${r}-${c}`}
								value={v}
								placeholder="0"
								aria-label={`${r + 1}行${c + 1}列`}
								onChange={(e) => setCell(r, c, e.target.value)}
								onKeyDown={(e) => {
									if (e.key === "Enter" && !e.nativeEvent.isComposing) {
										e.preventDefault();
										send();
									}
								}}
								className={`h-8 w-14 rounded-md border text-center text-sm outline-none focus:border-primary ${
									bad
										? "border-red-400 bg-red-50 dark:bg-red-950/40"
										: augmented
											? "bg-blue-50/60 dark:bg-blue-950/30"
											: "bg-background"
								}`}
							/>
						);
					})}
				</div>
				<div className="min-w-0 flex-1 space-y-1.5">
					<SafeMathJax
						className="tv2-math-left min-h-10"
						text={protectMath(`$$${preview}$$`)}
					/>
					<p className="text-[11px] leading-relaxed text-muted-foreground">
						整数・小数・分数（1/2）・文字（a, λ）が書けます。空のマスは 0。
						{op === "solve" ? "連立方程式は、いちばん右の列が右辺です。" : ""}
					</p>
					<div className="flex gap-1.5">
						<input
							value={paste}
							onChange={(e) => setPaste(e.target.value)}
							onKeyDown={(e) => {
								if (e.key === "Enter" && !e.nativeEvent.isComposing) {
									e.preventDefault();
									applyPaste();
								}
							}}
							placeholder="まとめて入れる（例: 1 2 3 / 4 5 6）"
							className="h-7 min-w-0 flex-1 rounded-md border bg-background px-2 text-xs"
						/>
						<Button
							variant="outline"
							size="sm"
							className="h-7 px-2 text-xs"
							onClick={applyPaste}
						>
							入れる
						</Button>
					</div>
				</div>
			</div>
			<div className="mt-2 flex items-center justify-end gap-2">
				{error ? (
					<p className="mr-auto text-xs text-destructive">{error}</p>
				) : null}
				<Button
					variant="ghost"
					size="sm"
					className="h-7 px-2 text-xs"
					onClick={() => setCells([])}
				>
					空にする
				</Button>
				<Button
					size="sm"
					className="h-7 rounded-full px-3 text-xs"
					onClick={send}
					disabled={disabled}
				>
					この行列で送る
				</Button>
			</div>
		</div>
	);
}
