"use client";

// 行列の入力欄。移植元: tutor/playground/static/app.js の「行列の入力欄」
//   「A = (表)」の形で 1 マスずつ入れて「入れる」（または Enter）を押すと、チャット欄の上に行列の札として付く。
//   質問はチャット欄で書いて送る（送るときに文の頭に「A = [[1,0],[0,1]]、」を付ける。チューターは文の中の [[...]] を行列として読む）。
//   空のマスは 0。読めないマス（赤枠）があるときは書き込まない。
import { CornerDownLeft, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { isValidCell, normalizeCell, type V2Matrix } from "@/lib/tutor/v2";

const SIZES = [1, 2, 3, 4, 5];

export function MatrixGrid({
	onInsert,
	onClose,
	defaultName = "A",
	initial,
}: {
	onInsert: (m: V2Matrix) => void;
	onClose: () => void;
	defaultName?: string;
	initial?: V2Matrix; // 付けた行列を直すとき
}) {
	const [rows, setRows] = useState(initial?.rows.length || 3);
	const [cols, setCols] = useState(initial?.rows[0]?.length || 3);
	const [cells, setCells] = useState<string[][]>(() =>
		(initial?.rows ?? []).map((r) => r.map((x) => (x === "0" ? "" : x))),
	);
	const [name, setName] = useState(initial?.name ?? defaultName);
	const [bad, setBad] = useState(false);
	const gridRef = useRef<HTMLDivElement>(null);
	// 開いたら最初のマスから打てるようにする
	useEffect(() => {
		gridRef.current?.querySelector("input")?.focus();
	}, []);

	const cell = (r: number, c: number) => cells[r]?.[c] ?? "";
	const setCell = (r: number, c: number, v: string) =>
		setCells((prev) => {
			const next = prev.map((row) => [...row]);
			while (next.length <= r) next.push([]);
			next[r][c] = v;
			return next;
		});
	const insert = () => {
		const out: string[][] = [];
		let n = 0;
		for (let r = 0; r < rows; r++) {
			const row: string[] = [];
			for (let c = 0; c < cols; c++) {
				const v = cell(r, c);
				if (!isValidCell(v)) n++;
				row.push(normalizeCell(v));
			}
			out.push(row);
		}
		setBad(n > 0);
		if (n === 0)
			onInsert({ name: name.trim() || "A", rows: out, operation: null });
	};
	const sizeCls =
		"h-6 cursor-pointer appearance-none rounded bg-transparent px-1 text-center text-xs text-muted-foreground hover:bg-muted focus:bg-muted focus:outline-none";

	return (
		<div className="flex w-fit max-w-full items-stretch gap-3 rounded-xl border bg-popover p-2.5 text-popover-foreground shadow-md">
			<div className="flex items-center gap-1">
				<input
					value={name}
					// チューターが文の中で名前として読むのは大文字 1 文字だけ（「AB」は B と読まれた）。最後に打った字を使う
					onChange={(e) =>
						setName(
							e.target.value
								.toUpperCase()
								.replace(/[^A-Z]/g, "")
								.slice(-1),
						)
					}
					aria-label="行列の名前"
					className="h-7 w-6 rounded bg-transparent text-right font-serif text-base italic outline-none hover:bg-muted focus:bg-muted"
				/>
				<span className="text-muted-foreground">=</span>
				<div
					ref={gridRef}
					className="grid gap-1 rounded-lg border-x-[1.5px] border-foreground/50 px-1.5 py-1"
					style={{ gridTemplateColumns: `repeat(${cols}, auto)` }}
				>
					{Array.from({ length: rows * cols }, (_, i) => {
						const r = Math.floor(i / cols);
						const c = i % cols;
						const v = cell(r, c);
						return (
							<input
								key={`${r}-${c}`}
								value={v}
								placeholder="0"
								aria-label={`${r + 1}行${c + 1}列`}
								onChange={(e) => {
									setCell(r, c, e.target.value);
									setBad(false);
								}}
								onKeyDown={(e) => {
									if (e.key === "Enter" && !e.nativeEvent.isComposing) {
										e.preventDefault();
										insert();
									} else if (e.key === "Escape") {
										onClose();
									}
								}}
								className={`h-7 w-10 rounded-md bg-muted/60 text-center text-sm outline-none placeholder:text-muted-foreground/40 focus:bg-background focus:ring-1 focus:ring-primary ${
									isValidCell(v) ? "" : "ring-1 ring-red-400"
								}`}
							/>
						);
					})}
				</div>
			</div>
			<div className="flex flex-col items-end justify-between gap-2">
				<div className="flex items-center">
					<select
						value={rows}
						onChange={(e) => setRows(Number(e.target.value))}
						className={sizeCls}
						aria-label="行の数"
					>
						{SIZES.map((n) => (
							<option key={n} value={n}>
								{n}
							</option>
						))}
					</select>
					<span className="text-xs text-muted-foreground">×</span>
					<select
						value={cols}
						onChange={(e) => setCols(Number(e.target.value))}
						className={sizeCls}
						aria-label="列の数"
					>
						{SIZES.map((n) => (
							<option key={n} value={n}>
								{n}
							</option>
						))}
					</select>
					<button
						type="button"
						onClick={onClose}
						className="ml-1 rounded p-1 text-muted-foreground hover:bg-muted"
						aria-label="行列の入力欄を閉じる"
					>
						<X className="h-3.5 w-3.5" />
					</button>
				</div>
				<div className="flex flex-col items-end gap-1">
					{bad ? (
						<span className="text-[11px] text-destructive">
							読めないマスがあります
						</span>
					) : null}
					<button
						type="button"
						onClick={insert}
						title="チャット欄に付ける（Enter）"
						aria-label="チャット欄に付ける"
						className="inline-flex h-7 items-center gap-1 rounded-md px-2 text-xs text-primary hover:bg-primary/10"
					>
						入れる
						<CornerDownLeft className="h-3.5 w-3.5" />
					</button>
				</div>
			</div>
		</div>
	);
}
