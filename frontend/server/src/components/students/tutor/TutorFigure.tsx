"use client";

// チューター v2 の図。移植元: tutor/playground/static/app.js（figureEl / templateFigureEl / hideFigures）
//   - 教科書の図（F28）: 画像＋説明文＋「この図はいらない」
//   - システムが描いた図（T1。テンプレート図）: 「見るポイント」＋動く図（figanim.ts）＋どこの図か＋「この図はいらない」
//     動く図を作れないときだけ、応答に入っている静止図（svg）を出す。「わかること」と長い説明文は出さない（読む量を減らす）
//   - 教科書の図は /api/tutor/book-images/… がトークン必須なので、axios で取って object URL にする（パスごとに共有し、使い終わったら解放）
//   - 補足の図（S26-1。あらかじめ用意した動かせる図）: 本文には置かない。回答の下に「図で見る：…」の 1 行で閉じて出し、
//     押したときに図の HTML を取って、sandbox の iframe に入れる（AuxFigure）
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import axios from "@/lib/axios";
import {
	DEFAULT_FIG_PREFS,
	type FigPrefs,
	figPrefsStore,
} from "@/lib/tutor/figPrefs";
import {
	bookImagePath,
	figHideKey,
	isAuxFig,
	isTemplateFig,
	protectMath,
	type V2Figure,
} from "@/lib/tutor/v2";
import type { FigInstance } from "./figanim";
import { SafeMathJax } from "./SafeMathJax";
import { logTutorEvent } from "./tutorStream";
import "./tutor-v2.css";

export function useFigPrefs(): FigPrefs {
	return useSyncExternalStore(
		figPrefsStore.subscribe,
		figPrefsStore.get,
		() => DEFAULT_FIG_PREFS,
	);
}

// ------------------------------------------------------------ 教科書の図の画像（トークン付きで取得）

type ImageEntry = {
	refs: number;
	promise: Promise<string>;
	url?: string;
	timer?: ReturnType<typeof setTimeout>;
};
const imageCache = new Map<string, ImageEntry>();
const RELEASE_DELAY_MS = 30_000; // 会話の切り替え直後に同じ図をまた使うことが多いので、少し待ってから解放する

function acquireBookImage(path: string): Promise<string> {
	let entry = imageCache.get(path);
	if (!entry) {
		const created: ImageEntry = {
			refs: 0,
			promise: axios
				.get<Blob>(`/tutor/book-images/${path}`, { responseType: "blob" })
				.then((res) => {
					const url = URL.createObjectURL(res.data);
					created.url = url;
					return url;
				}),
		};
		created.promise.catch(() => {
			if (imageCache.get(path) === created) imageCache.delete(path); // 次に表示するとき取り直す
		});
		imageCache.set(path, created);
		entry = created;
	}
	if (entry.timer) {
		clearTimeout(entry.timer);
		entry.timer = undefined;
	}
	entry.refs += 1;
	return entry.promise;
}

function releaseBookImage(path: string): void {
	const entry = imageCache.get(path);
	if (!entry) return;
	entry.refs -= 1;
	if (entry.refs > 0) return;
	entry.timer = setTimeout(() => {
		if (entry.refs > 0 || imageCache.get(path) !== entry) return;
		if (entry.url) URL.revokeObjectURL(entry.url);
		imageCache.delete(path);
	}, RELEASE_DELAY_MS);
}

export function BookImage({ src, alt }: { src: string; alt: string }) {
	const [url, setUrl] = useState<string | null>(null);
	const [failed, setFailed] = useState(false);
	useEffect(() => {
		if (!src) return;
		const path = bookImagePath(src);
		let alive = true;
		setUrl(null);
		setFailed(false);
		acquireBookImage(path)
			.then((u) => {
				if (alive) setUrl(u);
			})
			.catch(() => {
				if (alive) setFailed(true);
			});
		return () => {
			alive = false;
			releaseBookImage(path);
		};
	}, [src]);
	if (failed)
		return <div className="tv2-fig-img-loading">図を読み込めませんでした</div>;
	if (!url) return <div className="tv2-fig-img-loading">図を読み込み中…</div>;
	// biome-ignore lint/performance/noImgElement: object URL の画像なので next/image の最適化は使えない
	return <img src={url} alt={alt} loading="lazy" />;
}

// ------------------------------------------------------------ 図1枚

function HideButton({
	onClick,
	title,
}: {
	onClick: () => void;
	title: string;
}) {
	return (
		<button
			type="button"
			className="tv2-fig-hide"
			title={title}
			onClick={onClick}
		>
			この図はいらない
		</button>
	);
}

export function TextbookFigure({
	fig,
	where,
	onHide,
}: {
	fig: Pick<V2Figure, "id" | "src" | "path" | "caption">;
	where?: string | null;
	onHide?: () => void;
}) {
	return (
		<figure className="tv2-fig">
			<BookImage
				src={fig.src || fig.path || ""}
				alt={fig.caption || "教科書の図"}
			/>
			<figcaption>
				{fig.caption ? <span>{fig.caption}</span> : null}
				{where ? (
					<span className="tv2-fig-where">（教科書 {where}）</span>
				) : null}
				{onHide ? (
					<HideButton
						onClick={onHide}
						title="この図を今後は出しません（「図の設定」で元に戻せます）"
					/>
				) : null}
			</figcaption>
		</figure>
	);
}

function TemplateFigure({
	fig,
	turnId,
	onHide,
}: {
	fig: V2Figure;
	turnId?: number | null;
	onHide?: () => void;
}) {
	const boxRef = useRef<HTMLDivElement>(null);
	const canAnimate = !!(fig.anim && fig.template && fig.data);
	const [failed, setFailed] = useState(!canAnimate);

	useEffect(() => {
		const box = boxRef.current;
		if (!box || failed) return;
		let inst: FigInstance | null = null;
		let cancelled = false;
		import("./figanim")
			.then((mod) => {
				if (cancelled) return;
				const mount = mod.mounters[fig.template ?? ""];
				if (!mount) {
					setFailed(true);
					return;
				}
				try {
					inst = mount(box, fig.data);
				} catch {
					// 数を読めない等。静止図を出す
					box.innerHTML = "";
					setFailed(true);
				}
			})
			.catch(() => {
				if (!cancelled) setFailed(true);
			});
		// 「▶ 動かして見る」を押した（一時停止は数えない）。部品の中のボタンなので、捕捉段階で押す前の表示を見る
		const onClick = (e: MouseEvent) => {
			const btn =
				e.target instanceof Element ? e.target.closest(".fa-play") : null;
			if (btn?.textContent?.startsWith("▶"))
				logTutorEvent(
					"figure_play",
					{ template: fig.template, figure_id: fig.id },
					turnId,
				);
		};
		box.addEventListener("click", onClick, true);
		return () => {
			cancelled = true;
			box.removeEventListener("click", onClick, true);
			inst?.destroy();
			inst = null;
		};
	}, [fig, failed, turnId]);

	return (
		<figure className="tv2-fig tv2-fig-template">
			{fig.look ? (
				<div className="tv2-fig-look">
					<b>見るポイント：</b>
					{fig.look}
				</div>
			) : null}
			<div className="tv2-fig-stage">
				{/* 説明文は画面には出さず、読み上げ用に残す */}
				{fig.caption ? <span className="sr-only">{fig.caption}</span> : null}
				{failed ? (
					fig.svg ? (
						// biome-ignore lint/security/noDangerouslySetInnerHtml: チューターのサーバーが描いた静止図（SVG）。動く図を作れないときだけ使う
						<div dangerouslySetInnerHTML={{ __html: fig.svg }} />
					) : null
				) : (
					<div ref={boxRef} />
				)}
			</div>
			<figcaption>
				{fig.where ? <span className="tv2-fig-where">{fig.where}</span> : null}
				{onHide ? (
					<HideButton
						onClick={onHide}
						title="この種類の図を今後は出しません（「図の設定」で元に戻せます）"
					/>
				) : null}
			</figcaption>
		</figure>
	);
}

// 回答の中の図。隠した図は出さない（いま隠した図は「隠しました」と残す）
export function V2FigureView({
	fig,
	turnId,
}: {
	fig: V2Figure;
	turnId?: number | null;
}) {
	// 「この図はいらない」と図の設定は画面から外した（押す理由が少なく、回答の下が混むため）。
	// 以前に隠した図も、設定を戻す手段がなくなるので隠さずに出す
	if (isAuxFig(fig)) return null; // 補足の図は本文に出さない（回答の下の AuxFigure だけ）
	return isTemplateFig(fig) ? (
		<TemplateFigure fig={fig} turnId={turnId} />
	) : (
		<TextbookFigure fig={fig} where={fig.where} />
	);
}

// ------------------------------------------------------------ 補足の図（あらかじめ用意した、動かせる図）

// 図の HTML（1 ファイル。外の資源は読まない）。/api/tutor/aux-figures/… はトークン必須なので、axios で文字として取る
const auxHtmlCache = new Map<string, Promise<string>>();

function loadAuxHtml(id: string): Promise<string> {
	const cached = auxHtmlCache.get(id);
	if (cached) return cached;
	const created = axios
		.get<string>(`/tutor/aux-figures/${id}`, { responseType: "text" })
		.then((res) => {
			if (typeof res.data !== "string" || !res.data.trim())
				throw new Error("empty aux figure");
			return res.data;
		});
	created.catch(() => {
		if (auxHtmlCache.get(id) === created) auxHtmlCache.delete(id); // 次に開いたとき取り直す
	});
	auxHtmlCache.set(id, created);
	return created;
}

// 回答の下の「図で見る：…」。閉じた 1 行で出し、押すと開く。図の HTML は初めて開いたときに取る。
// 図は sandbox の iframe に入れる（スクリプトだけ許す。allow-same-origin は付けないので、LMS のページ・トークンには触れない）
// 画面に出す断り書き（教員は確認していないので、そう読める書き方をしない）
const AUX_HEAD =
	"参考図（AI が作成し、AI が点検したものです。教科書の記述と違う所があれば教科書を優先してください）";

export function AuxFigure({
	fig,
	turnId,
}: {
	fig: V2Figure;
	turnId?: number | null;
}) {
	const prefs = useFigPrefs();
	const [open, setOpen] = useState(false);
	const [html, setHtml] = useState<string | null>(null);
	const [failed, setFailed] = useState(false);

	useEffect(() => {
		if (!open || html !== null) return;
		let alive = true;
		setFailed(false);
		loadAuxHtml(fig.id)
			.then((h) => {
				if (alive) setHtml(h);
			})
			.catch(() => {
				if (alive) setFailed(true);
			});
		return () => {
			alive = false;
		};
	}, [open, html, fig.id]);

	const key = figHideKey(fig);
	if (prefs.hidden.includes(key)) return null;

	const title = (fig.title || "").trim();
	if (!open) {
		return (
			<div className="tv2-aux">
				<button
					type="button"
					className="tv2-aux-open"
					aria-expanded={false}
					onClick={() => {
						setOpen(true);
						logTutorEvent("aux_figure_open", { figure_id: fig.id }, turnId);
					}}
				>
					{title ? "図で見る：" : "図で見る"}
					{title ? (
						<SafeMathJax
							className="tv2-inline inline"
							text={protectMath(title)}
						/>
					) : null}
				</button>
			</div>
		);
	}
	return (
		<div className="tv2-aux tv2-aux-opened">
			<div className="tv2-aux-head">{AUX_HEAD}</div>
			{fig.caution?.trim() ? (
				<div className="tv2-aux-note">
					<SafeMathJax
						className="tv2-inline inline"
						text={protectMath(fig.caution)}
					/>
				</div>
			) : null}
			{/* 見るポイントは図の中に書いてあるので、ここでは重ねて出さない */}
			{failed ? (
				<div className="tv2-fig-img-loading">図を読み込めませんでした</div>
			) : html === null ? (
				<div className="tv2-fig-img-loading">図を読み込み中…</div>
			) : (
				<iframe
					className="tv2-aux-frame"
					sandbox="allow-scripts"
					srcDoc={html}
					title="参考図"
				/>
			)}
			<div className="tv2-aux-foot">
				<button
					type="button"
					className="tv2-aux-close"
					onClick={() => setOpen(false)}
				>
					閉じる
				</button>
				<HideButton
					onClick={() => {
						figPrefsStore.hide(key);
						logTutorEvent("figure_hide", { key }, turnId);
					}}
					title="この図を今後は出しません"
				/>
			</div>
		</div>
	);
}
