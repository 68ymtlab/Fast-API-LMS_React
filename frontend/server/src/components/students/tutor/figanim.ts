// 動く図（テンプレート図）。ライブラリなし・SVG。移植元: tutor/playground/static/figanim.js（動きと見た目は同じ）
// 使い方: const inst = mountEigen(div, data); inst.play(); … inst.destroy();
//   はじめは「要点の1コマ」（静止）を出す。「▶ 動かして見る」で最初から動かす。静止図と動く図を別の絵にしない。
//   mountEigen  … x を円の上で回し、Ax（楕円の上を動く）が x の直線に乗る所を探す。見つけた方向は残る
//   mountLinmap … E から A へ少しずつ変える。下のグラフで det（面積の倍率）が同時に動き、0 を通る所で止まる
//   mountSolve  … 掃き出しの段ごとに直線が動く。動いた式は太く、元の位置は薄く残す。式は線のそばに直接書く
// 部品ごとに状態を持つ（グローバル変数・id を使わない）。見えていないときと destroy 後は
// requestAnimationFrame を止める。prefers-reduced-motion: reduce のときは補間せずに次の要点へ飛ぶ。
// window・document に触るのは mount の中だけ（サーバー側で読み込んでも壊れない）。

type Pt = [number, number];
type M2 = [number, number, number, number];
type Num = string | number;
type Attrs = Record<string, string | number>;

export type FigInstance = {
	play(): void;
	pause(): void;
	destroy(): void;
	next?: () => void;
};

export type EigenData = { A: Num[][]; eigs?: { lambda: Num; v: Num[] }[] };
export type LinmapData = { A: Num[][]; det?: Num | null; rot_deg?: Num | null };
export type SolveData = {
	steps: { label?: string; text?: string; rows?: Num[][] }[];
	case?: string;
	solution?: Num[];
};

const NS = "http://www.w3.org/2000/svg";
const BLUE = "#0072B2";
const VERM = "#D55E00";
const GREEN = "#009E73";
const ORANGE = "#E69F00";
const GRAY = "#8a8a8a";
const INK = "#222";
const FAINT = "#d4d4d4";
const FONT = "'Hiragino Sans','Noto Sans CJK JP',sans-serif";
const W = 380;
const reducedMotion = () =>
	typeof window !== "undefined" &&
	!!window.matchMedia &&
	window.matchMedia("(prefers-reduced-motion: reduce)").matches;

// ---------------------------------------------------------------- 数の読み取り（"1/2", "-3", "1+√2", "\frac{1}{2}"）

export function parseNum(v: unknown): number {
	if (typeof v === "number") return v;
	const s = String(v ?? "")
		.trim()
		.replace(/[−–]/g, "-")
		.replace(/\s+/g, "")
		.replace(/\\[dt]?frac\{([^{}]*)\}\{([^{}]*)\}/g, "($1)/($2)")
		.replace(/\\sqrt\{([^{}]*)\}/g, "sqrt($1)")
		.replace(/\\cdot|×|·/g, "*")
		.replace(/[{}]/g, "")
		.replace(/√/g, "sqrt");
	let i = 0;
	const peek = () => s[i];
	function expr(): number {
		let x = term();
		while (peek() === "+" || peek() === "-") {
			const op = s[i++];
			const y = term();
			x = op === "+" ? x + y : x - y;
		}
		return x;
	}
	function term(): number {
		let x = unary();
		while (peek() === "*" || peek() === "/") {
			const op = s[i++];
			const y = unary();
			x = op === "*" ? x * y : x / y;
		}
		return x;
	}
	function unary(): number {
		if (peek() === "-") {
			i++;
			return -unary();
		}
		if (peek() === "+") {
			i++;
			return unary();
		}
		let x = atom();
		if (peek() === "^") {
			i++;
			x = x ** unary();
		}
		return x;
	}
	function atom(): number {
		if (s.startsWith("sqrt", i)) {
			i += 4;
			return Math.sqrt(atom());
		}
		if (peek() === "(") {
			i++;
			const x = expr();
			if (peek() !== ")") throw new Error("paren");
			i++;
			return x;
		}
		const m = /^(?:\d+(?:\.\d*)?|\.\d+)/.exec(s.slice(i));
		if (!m) throw new Error("num");
		i += m[0].length;
		let x = Number.parseFloat(m[0]);
		if (s.startsWith("sqrt", i) || peek() === "(") x *= atom(); // 2√2, 3(1/2)
		return x;
	}
	if (!s) return Number.NaN;
	try {
		const x = expr();
		return i === s.length ? x : Number.NaN;
	} catch {
		return Number.NaN;
	}
}

function need(x: number, what: unknown): number {
	if (!Number.isFinite(x)) throw new Error(`数を読めません: ${String(what)}`);
	return x;
}
function mat2(A: unknown): M2 {
	if (
		!Array.isArray(A) ||
		A.length !== 2 ||
		!A.every((r) => Array.isArray(r) && r.length === 2)
	)
		throw new Error("A は 2×2 ではありません");
	const [a, b, c, d] = [A[0][0], A[0][1], A[1][0], A[1][1]].map((v) =>
		need(parseNum(v), v),
	);
	return [a, b, c, d];
}
const disp = (s: unknown) => String(s ?? "").replace(/-/g, "−");
const fmt = (x: number, d = 2) =>
	Math.abs(x) < 0.5 * 10 ** -d ? "0" : String(+x.toFixed(d)).replace(/^-/, "−");
const esc = (s: unknown) =>
	String(s ?? "").replace(
		/[&<>"']/g,
		(c) =>
			({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
				c
			] ?? c,
	);
const mul = (A: M2, v: readonly number[]): Pt => [
	A[0] * v[0] + A[1] * v[1],
	A[2] * v[0] + A[3] * v[1],
];
const hyp = (p: readonly number[]) => Math.hypot(p[0], p[1]);
const matText = (A: Num[][]) =>
	`A = (${disp(A[0][0])} ${disp(A[0][1])} / ${disp(A[1][0])} ${disp(A[1][1])})`;

// ---------------------------------------------------------------- SVG の部品

type Frame = {
	px: (x: number, y: number) => Pt;
	inv: (X: number, Y: number) => Pt;
	lim: number;
	s: number;
};

function S(lim: number, w = W, h = W): Frame {
	const s = Math.min(w, h) / (2 * lim);
	return {
		px: (x, y) => [w / 2 + x * s, h / 2 - y * s],
		inv: (X, Y) => [(X - w / 2) / s, (h / 2 - Y) / s],
		lim,
		s,
	};
}
function sv(tag: string, a: Attrs): SVGElement {
	const e = document.createElementNS(NS, tag);
	for (const [k, v] of Object.entries(a)) e.setAttribute(k, String(v));
	return e;
}
function seg(
	g: Element,
	a: readonly number[],
	b: readonly number[],
	c: string,
	w = 1,
	extra: Attrs = {},
) {
	g.appendChild(
		sv("line", {
			x1: a[0],
			y1: a[1],
			x2: b[0],
			y2: b[1],
			stroke: c,
			"stroke-width": w,
			...extra,
		}),
	);
}
function axes(g: Element, T: Frame) {
	const L = T.lim * 3;
	seg(g, T.px(-L, 0), T.px(L, 0), "#d0d0d0");
	seg(g, T.px(0, -L), T.px(0, L), "#d0d0d0");
}
function arrowPx(
	g: Element,
	a: Pt,
	b: Pt,
	c: string,
	w = 2.6,
	dash?: string,
	op = 1,
) {
	const L = Math.hypot(b[0] - a[0], b[1] - a[1]);
	if (L < 1) return;
	const ux = (b[0] - a[0]) / L;
	const uy = (b[1] - a[1]) / L;
	const h = Math.min(11, L * 0.45);
	const bx = b[0] - ux * h;
	const by = b[1] - uy * h;
	seg(g, a, [bx, by], c, w, {
		...(dash ? { "stroke-dasharray": dash } : {}),
		"stroke-opacity": op,
	});
	g.appendChild(
		sv("polygon", {
			points: `${b[0]},${b[1]} ${bx - uy * h * 0.45},${by + ux * h * 0.45} ${bx + uy * h * 0.45},${by - ux * h * 0.45}`,
			fill: c,
			"fill-opacity": op,
		}),
	);
}
const arrow = (
	g: Element,
	T: Frame,
	v: Pt,
	c: string,
	w?: number,
	dash?: string,
	op?: number,
) => arrowPx(g, T.px(0, 0), T.px(v[0], v[1]), c, w, dash, op);
// 直接ラベル（白い縁どりつき）
function textAt(
	g: Element,
	X: number,
	Y: number,
	s: string,
	c: string,
	anchor = "start",
	size = 14,
	weight = "700",
) {
	const t = sv("text", {
		x: X,
		y: Y,
		fill: c,
		"font-size": size,
		"font-weight": weight,
		"text-anchor": anchor,
		stroke: "#fff",
		"stroke-width": 3.5,
		"paint-order": "stroke",
		"font-family": FONT,
	});
	t.textContent = s;
	g.appendChild(t);
	return t;
}
function label(
	g: Element,
	T: Frame,
	p: Pt,
	s: string,
	c: string,
	dx = 6,
	dy = -6,
	anchor = "start",
	size = 14,
) {
	const a = T.px(p[0], p[1]);
	return textAt(g, a[0] + dx, a[1] + dy, s, c, anchor, size);
}
// ラベルを図の枠の内側に収める（端に寄った矢印の先のラベルが切れないように）
function labelIn(
	g: Element,
	T: Frame,
	p: Pt,
	s: string,
	c: string,
	size = 14,
	away = 10,
) {
	const o = T.px(0, 0);
	const a = T.px(p[0], p[1]);
	const L = Math.hypot(a[0] - o[0], a[1] - o[1]) || 1;
	let X = a[0] + ((a[0] - o[0]) / L) * away;
	let Y = a[1] + ((a[1] - o[1]) / L) * away + size * 0.35;
	const wpx = s.length * size * 0.62;
	let anchor = a[0] >= o[0] ? "start" : "end";
	if (anchor === "start" && X + wpx > W - 4) {
		anchor = "end";
		X = Math.min(X, W - 4);
	}
	if (anchor === "end" && X - wpx < 4) {
		anchor = "start";
		X = Math.max(X, 4);
	}
	Y = Math.max(size + 2, Math.min(W - 6, Y));
	return textAt(g, X, Y, s, c, anchor, size);
}
function newSvg(aria: string, h = W): SVGSVGElement {
	return sv("svg", {
		class: "fa-svg",
		width: W,
		height: h,
		viewBox: `0 0 ${W} ${h}`,
		role: "img",
		"aria-label": aria,
	}) as SVGSVGElement;
}
function clear(svg: Element) {
	while (svg.firstChild) svg.removeChild(svg.firstChild);
}
// 原点のまわりの円弧（a0 から a0+da へ。ラジアン、数学の向き）。矢じりつき
function arcPx(
	g: Element,
	o: Pt,
	R: number,
	a0: number,
	da: number,
	c: string,
	w = 2.4,
	head = true,
) {
	if (Math.abs(da) < 0.02) return;
	const p = (t: number): Pt => [o[0] + R * Math.cos(t), o[1] - R * Math.sin(t)];
	const a = p(a0);
	const b = p(a0 + da);
	const large = Math.abs(da) > Math.PI ? 1 : 0;
	const sweep = da > 0 ? 0 : 1;
	g.appendChild(
		sv("path", {
			d: `M${a[0]},${a[1]} A${R},${R} 0 ${large} ${sweep} ${b[0]},${b[1]}`,
			fill: "none",
			stroke: c,
			"stroke-width": w,
		}),
	);
	if (head) {
		const t = a0 + da;
		const dir = Math.sign(da);
		const tx = -Math.sin(t) * dir; // 画面の座標での接線
		const ty = -Math.cos(t) * dir;
		const nx = Math.cos(t);
		const ny = -Math.sin(t);
		const h = 7;
		g.appendChild(
			sv("polygon", {
				points: `${b[0] + tx * h},${b[1] + ty * h} ${b[0] + nx * h * 0.5},${b[1] + ny * h * 0.5} ${b[0] - nx * h * 0.5},${b[1] - ny * h * 0.5}`,
				fill: c,
			}),
		);
	}
}

// ---------------------------------------------------------------- 描画の繰り返し（見えている間だけ回す）

type Loop = {
	run(): void;
	stop(): void;
	readonly running: boolean;
	destroy(): void;
};

function animLoop(root: HTMLElement, step: () => boolean): Loop {
	let raf = 0;
	let want = false;
	let visible = true;
	let dead = false;
	const io =
		"IntersectionObserver" in window
			? new IntersectionObserver((es) => {
					visible = es[es.length - 1].isIntersecting;
					kick();
				})
			: null;
	if (io) io.observe(root);
	function frame() {
		raf = 0;
		if (dead || !want || !visible) return;
		if (!root.isConnected) {
			api.destroy();
			return;
		}
		want = step() !== false;
		kick();
	}
	function kick() {
		if (!raf && want && visible && !dead) raf = requestAnimationFrame(frame);
	}
	const api: Loop = {
		run() {
			want = true;
			kick();
		},
		stop() {
			want = false;
			if (raf) {
				cancelAnimationFrame(raf);
				raf = 0;
			}
		},
		get running() {
			return want;
		},
		destroy() {
			dead = true;
			api.stop();
			if (io) io.disconnect();
		},
	};
	return api;
}

function q<E extends Element = HTMLElement>(root: Element, cls: string): E {
	const e = root.querySelector(`.${cls}`);
	if (!e) throw new Error(`部品がありません: ${cls}`);
	return e as E;
}
function qOpt<E extends Element = HTMLElement>(
	root: Element,
	cls: string,
): E | null {
	return root.querySelector(`.${cls}`) as E | null;
}

// ---------------------------------------------------------------- ① 固有ベクトル

type Eig = { l: number; ls: Num; v: Pt; c: string; u: Pt; ang: number };

export function mountEigen(root: HTMLElement, data: EigenData): FigInstance {
	const A = mat2(data?.A);
	const COLS = [BLUE, VERM];
	const TINT: Record<string, string> = { [BLUE]: "#e6f2fa", [VERM]: "#fbeee6" };
	const eig: Eig[] = (data?.eigs || [])
		.slice(0, 2)
		.map((e, i) => {
			const v: Pt = [
				need(parseNum(e.v[0]), e.v[0]),
				need(parseNum(e.v[1]), e.v[1]),
			];
			const n = hyp(v) || 1;
			const u: Pt = [v[0] / n, v[1] / n];
			return {
				l: need(parseNum(e.lambda), e.lambda),
				ls: e.lambda,
				v,
				c: COLS[i],
				u,
				ang: Math.atan2(u[1], u[0]),
			};
		})
		.filter((e) => hyp(e.v) > 1e-12);
	// x は長さ1の円の上。Ax はその像（楕円）の上。いちばん伸びる方向でも枠に収まる大きさにする
	const ell: Pt[] = [];
	let sigma = 1;
	for (let k = 0; k <= 180; k++) {
		const t = (k * 2 * Math.PI) / 180;
		const p = mul(A, [Math.cos(t), Math.sin(t)]);
		ell.push(p);
		sigma = Math.max(sigma, hyp(p));
	}
	// 楕円が枠に収まる大きさだと、よく伸びる行列では x が小さくなりすぎる。x が枠の半分の 28% 以上になるようにし、
	// はみ出す楕円の端は切る（固有ベクトルの方向の Ax = λx は必ず枠に収める）
	const lamMax = Math.max(1, ...eig.map((e) => Math.abs(e.l)));
	const T = S(Math.max(lamMax * 1.2, Math.min(sigma * 1.18, 1 / 0.28)));
	const reach = T.lim * 0.94; // これより長い Ax は枠の端までで切って、切れ目の印をつける
	const reduce = reducedMotion();
	const many = eig.length > 1 ? `${eig.length}か所` : "1か所";

	root.classList.add("fa", "fa-eigen");
	root.innerHTML = `<div class="fa-row"><div class="fa-fig"></div><div class="fa-panel">
      <div class="fa-ctrl" style="margin-top:0"><button type="button" class="fa-btn fa-primary fa-play">▶ 動かして見る</button>${eig.length ? '<button type="button" class="fa-btn fa-step">次の固有ベクトルへ</button>' : ""}</div>
      <div class="fa-read"></div>
      <div class="fa-hitline"><span class="fa-hit"></span></div>
      ${eig.length ? `<div class="fa-goal">x と Ax が同じ直線に乗る方向（${many}）</div><ul class="fa-found"></ul>` : ""}
      <p class="fa-note">${esc(matText(data.A))}。x は灰色の円の上を回り、Ax は灰色の楕円の上を動く。x の先をドラッグしても回せる。${eig.length ? "" : "<br>この行列には実数の固有ベクトルがありません（どの向きでも Ax は x の直線からずれる）。"}</p>
    </div></div>`;
	const svg = newSvg(
		"x を円の上で回すと Ax は楕円の上を動き、固有ベクトルの方向で x と Ax が同じ直線に乗る",
	);
	q(root, "fa-fig").appendChild(svg);
	const read = q(root, "fa-read");
	const hitEl = q(root, "fa-hit");
	const btn = q<HTMLButtonElement>(root, "fa-play");
	const stepBtn = qOpt<HTMLButtonElement>(root, "fa-step");
	const foundEl = qOpt(root, "fa-found");

	let th = 0;
	let play = false;
	let paused = 0;
	let lastHit: Eig | null = null;
	let travelled = 0;
	const found = new Set<Eig>();
	const angOf = (v: Pt) => Math.atan2(v[1], v[0]);
	const lamText = (e: Eig) => {
		if (Math.abs(e.l - 1) < 1e-9) return "x";
		if (Math.abs(e.l + 1) < 1e-9) return "−x";
		if (Math.abs(e.l) < 1e-9) return "0";
		const s = disp(e.ls);
		return /^−?\d+(\.\d+)?$/.test(s) ? `${s}x` : `(${s})x`;
	};
	const howText = (e: Eig) => {
		const a = Math.abs(e.l);
		if (a < 1e-9) return "Ax は 0 につぶれる";
		const len = Math.abs(a - 1) < 1e-9 ? "長さはそのまま" : `長さ ${fmt(a)} 倍`;
		return e.l < 0 ? `逆向きで${len}` : `同じ向きで${len}`;
	};
	function hitAt(t: number): Eig | null {
		for (const e of eig)
			if (Math.abs(Math.cos(t) * e.u[1] - Math.sin(t) * e.u[0]) < 0.035)
				return e;
		return null;
	}

	function draw(): Eig | null {
		clear(svg);
		axes(svg, T);
		const o = T.px(0, 0);
		// 通り道：x の円と Ax の楕円
		svg.appendChild(
			sv("circle", {
				cx: o[0],
				cy: o[1],
				r: T.s,
				fill: "none",
				stroke: FAINT,
				"stroke-width": 1.2,
				"stroke-dasharray": "3 3",
			}),
		);
		svg.appendChild(
			sv("polyline", {
				points: ell.map((p) => T.px(p[0], p[1]).join(",")).join(" "),
				fill: "none",
				stroke: FAINT,
				"stroke-width": 1.4,
			}),
		);
		// 見つけた固有ベクトルの直線（残る）
		for (const e of eig) {
			if (!found.has(e)) continue;
			const L = T.lim * 2;
			seg(
				svg,
				T.px(-e.u[0] * L, -e.u[1] * L),
				T.px(e.u[0] * L, e.u[1] * L),
				e.c,
				1.6,
				{ "stroke-opacity": 0.45 },
			);
			// 線の名前は、いまの x・Ax と反対側の端に書く（「Ax = 3x」のラベルと重ならないように）
			const xa: Pt = [Math.cos(th), Math.sin(th)];
			const axa = mul(A, xa);
			const ref = [xa[0] + axa[0], xa[1] + axa[1]];
			const end =
				e.u[0] * ref[0] + e.u[1] * ref[1] <= 0 ? e.u : [-e.u[0], -e.u[1]];
			labelIn(
				svg,
				T,
				[end[0] * T.lim * 0.86, end[1] * T.lim * 0.86],
				`λ = ${disp(e.ls)}`,
				e.c,
				13,
				0,
			);
		}
		const x: Pt = [Math.cos(th), Math.sin(th)];
		const Ax = mul(A, x);
		const zeroAx = hyp(Ax) < 1e-9;
		const hit = hitAt(th);
		// x の直線（Ax がこの線に乗れば固有ベクトル）
		if (!hit) {
			const L = T.lim * 2;
			seg(
				svg,
				T.px(-x[0] * L, -x[1] * L),
				T.px(x[0] * L, x[1] * L),
				"#9a9a9a",
				1,
				{ "stroke-dasharray": "5 4" },
			);
		}
		// ずれの角（x から Ax へ）
		let diff = 0;
		if (!zeroAx) {
			diff = Math.atan2(
				x[0] * Ax[1] - x[1] * Ax[0],
				x[0] * Ax[0] + x[1] * Ax[1],
			); // −π..π
			// 直線に乗るかどうかなので、逆向き（180°）も「乗った」とみなす。角は直線とのずれ（0〜90°）で見せる
			let d = diff;
			if (d > Math.PI / 2) d -= Math.PI;
			if (d < -Math.PI / 2) d += Math.PI;
			if (!hit)
				arcPx(
					svg,
					o,
					Math.max(22, T.s * 0.55),
					angOf(x) + (Math.abs(diff) > Math.PI / 2 ? Math.PI : 0),
					d,
					ORANGE,
					3,
					false,
				);
			diff = d;
		}
		// 当たったとき：x の何倍かを目盛りで見せる
		if (hit && !zeroAx) {
			const n = Math.min(8, Math.floor(Math.abs(hit.l) + 1e-9));
			const sg = Math.sign(hit.l) || 1;
			for (let k = 1; k <= n; k++) {
				const p = T.px(sg * k * x[0], sg * k * x[1]);
				const nx = -x[1] * 6;
				const ny = -x[0] * 6;
				seg(svg, [p[0] - nx, p[1] - ny], [p[0] + nx, p[1] + ny], hit.c, 2);
			}
		}
		const col = hit ? hit.c : INK;
		const axLen = hyp(Ax);
		const cut = !zeroAx && axLen > reach;
		const AxShown: Pt = cut
			? [(Ax[0] * reach) / axLen, (Ax[1] * reach) / axLen]
			: Ax;
		if (!zeroAx) arrow(svg, T, AxShown, hit ? hit.c : GRAY, 2.4, "6 4");
		if (cut) {
			// 枠の外まで伸びている印（矢じりの手前に2本の斜線）
			const o2 = T.px(0, 0);
			const tip = T.px(AxShown[0], AxShown[1]);
			const ux = (tip[0] - o2[0]) / (reach * T.s);
			const uy = (tip[1] - o2[1]) / (reach * T.s);
			for (const back of [20, 26]) {
				const c0 = [tip[0] - ux * back, tip[1] - uy * back];
				seg(
					svg,
					[c0[0] - uy * 6 - ux * 3, c0[1] + ux * 6 - uy * 3],
					[c0[0] + uy * 6 + ux * 3, c0[1] - ux * 6 + uy * 3],
					GRAY,
					1.6,
				);
			}
		}
		arrow(svg, T, x, col, 3.4);
		if (hit) {
			const p = T.px(x[0] * 0.6, x[1] * 0.6);
			const nx = -x[1]; // 画面での法線
			const ny = -x[0];
			const sgn = nx >= 0 ? 1 : -1;
			textAt(
				svg,
				p[0] + sgn * nx * 14,
				p[1] + sgn * ny * 14 + 5,
				"x",
				col,
				sgn > 0 ? "start" : "end",
				15,
			);
		} else labelIn(svg, T, x, "x", col, 15, 8);
		if (!zeroAx)
			labelIn(
				svg,
				T,
				AxShown,
				hit ? `Ax = ${lamText(hit)}` : cut ? "Ax（枠の外まで）" : "Ax",
				hit ? hit.c : GRAY,
				14,
				8,
			);
		const h = T.px(x[0], x[1]);
		svg.appendChild(
			sv("circle", {
				cx: h[0],
				cy: h[1],
				r: 12,
				fill: "#000",
				"fill-opacity": 0.06,
				style: "cursor:grab",
			}),
		);

		read.innerHTML = zeroAx
			? "Ax = 0（x が原点につぶれる）"
			: hit
				? "x と Ax のずれ：<b>0°</b>（同じ直線の上）"
				: `x と Ax のずれ：<b style="color:${ORANGE}">${Math.abs((diff * 180) / Math.PI).toFixed(0)}°</b>`;
		hitEl.className = `fa-hit${hit ? " on" : ""}`;
		hitEl.style.background = hit ? TINT[hit.c] : "";
		hitEl.style.color = hit ? hit.c : "";
		hitEl.textContent = hit
			? `Ax = ${lamText(hit)}（λ = ${disp(hit.ls)}、${howText(hit)}）`
			: "";
		if (foundEl) {
			foundEl.innerHTML = eig
				.map((e) =>
					found.has(e)
						? `<li style="color:${e.c}">✓ λ = ${esc(disp(e.ls))} の方向（Ax = ${esc(lamText(e))}）</li>`
						: `<li class="todo">○ まだ見つけていない</li>`,
				)
				.join("");
		}
		return hit;
	}
	function setPlay(on: boolean) {
		play = on;
		btn.textContent = play ? "❚❚ 一時停止" : "▶ 動かして見る";
		if (play) loop.run();
		else loop.stop();
	}
	const loop = animLoop(root, () => {
		if (!play) return false;
		if (paused > 0) {
			paused--;
			// 全部見つけたら、最後に見つけた方向で止める
			if (
				paused === 0 &&
				eig.length &&
				found.size === eig.length &&
				travelled > 0.5
			) {
				setPlay(false);
				return false;
			}
			return true;
		}
		th += 0.01;
		travelled += 0.01;
		const hit = draw();
		if (hit && hit !== lastHit) {
			// 固有ベクトルの方向で少し止まる
			found.add(hit);
			paused = 80;
			draw();
		}
		lastHit = hit;
		if (!eig.length && travelled >= 2 * Math.PI) {
			setPlay(false);
			return false;
		}
		return true;
	});
	function nextEigen() {
		const cands = eig
			.flatMap((e) => [e.ang, e.ang + Math.PI])
			.map((a) => (((a - th) % (2 * Math.PI)) + 2 * Math.PI) % (2 * Math.PI))
			.filter((d) => d > 0.05);
		if (!cands.length) return;
		th += Math.min(...cands);
		lastHit = draw();
		if (lastHit) {
			found.add(lastHit);
			draw();
		}
	}
	// はじめの1コマ：全部の方向を見つけた状態で、いちばん伸び縮みの大きい方向に x を置く
	function keyFrame() {
		setPlay(false);
		for (const e of eig) found.add(e);
		const best = eig.slice().sort((a, b) => Math.abs(b.l) - Math.abs(a.l))[0];
		th = best ? (best.u[1] >= 0 ? best.ang : best.ang + Math.PI) : 0.35;
		lastHit = draw();
	}
	function restart() {
		found.clear();
		travelled = 0;
		paused = 0;
		// 固有ベクトルの方向から少しずらして始める（最初は「ずれている」状態を見せる）
		const first = eig.length
			? Math.min(...eig.map((e) => (e.u[1] >= 0 ? e.ang : e.ang + Math.PI)))
			: 0;
		th = first - 0.9;
		lastHit = draw();
	}
	btn.onclick = () => {
		if (reduce) {
			// 動きを減らす設定：回さずに次の方向へ飛ぶ
			if (found.size === eig.length && lastHit) restart();
			nextEigen();
			return;
		}
		if (play) {
			setPlay(false);
			return;
		}
		if (!eig.length || found.size === eig.length) restart();
		setPlay(true);
	};
	if (stepBtn)
		stepBtn.onclick = () => {
			setPlay(false);
			nextEigen();
		};

	let drag = false;
	function move(e: PointerEvent) {
		const R = svg.getBoundingClientRect();
		const X = ((e.clientX - R.left) * W) / R.width;
		const Y = ((e.clientY - R.top) * W) / R.height;
		const p = T.inv(X, Y);
		th = Math.atan2(p[1], p[0]);
		setPlay(false);
		lastHit = draw();
		if (lastHit) {
			found.add(lastHit);
			draw();
		}
	}
	const onDown = (e: PointerEvent) => {
		drag = true;
		svg.setPointerCapture(e.pointerId);
		move(e);
	};
	const onMove = (e: PointerEvent) => {
		if (drag) move(e);
	};
	const onUp = () => {
		drag = false;
	};
	svg.addEventListener("pointerdown", onDown);
	svg.addEventListener("pointermove", onMove);
	svg.addEventListener("pointerup", onUp);
	svg.addEventListener("pointercancel", onUp);

	keyFrame();
	return {
		play() {
			restart();
			if (reduce) nextEigen();
			else setPlay(true);
		},
		pause() {
			setPlay(false);
		},
		destroy() {
			loop.destroy();
			svg.removeEventListener("pointerdown", onDown);
			svg.removeEventListener("pointermove", onMove);
			svg.removeEventListener("pointerup", onUp);
			svg.removeEventListener("pointercancel", onUp);
			root.innerHTML = "";
		},
	};
}

// ---------------------------------------------------------------- ② 1次変換と行列式

export function mountLinmap(root: HTMLElement, data: LinmapData): FigInstance {
	const A = mat2(data?.A);
	const detA = A[0] * A[3] - A[1] * A[2];
	const detGiven = data && data.det != null ? parseNum(data.det) : Number.NaN;
	const detStr =
		data && data.det != null && Number.isFinite(detGiven)
			? disp(data.det)
			: fmt(detA, 4);
	const singular = Math.abs(detA) < 1e-9;
	const reduce = reducedMotion();
	// 回転の図（data.rot_deg）は角度を少しずつ増やす。E と A を直線でつなぐと途中で縮んで見える
	const rot =
		data && data.rot_deg != null && Number.isFinite(Number(data.rot_deg))
			? (Number(data.rot_deg) * Math.PI) / 180
			: null;
	const Mt = (t: number): M2 =>
		rot != null
			? [Math.cos(rot * t), -Math.sin(rot * t), Math.sin(rot * t), Math.cos(rot * t)]
			: [1 + (A[0] - 1) * t, A[1] * t, A[2] * t, 1 + (A[3] - 1) * t];
	const detAt = (t: number) => {
		const M = Mt(t);
		return M[0] * M[3] - M[1] * M[2];
	};
	// det(M(t)) = 1 + q t + p t²。0 < t < 1 の根で止まる（det A < 0 なら必ず1つある）
	const p2 = (A[0] - 1) * (A[3] - 1) - A[1] * A[2];
	const q1 = A[0] + A[3] - 2;
	let roots: number[] = [];
	if (Math.abs(p2) < 1e-12) {
		if (Math.abs(q1) > 1e-12) roots = [-1 / q1];
	} else {
		const D = q1 * q1 - 4 * p2;
		if (D >= -1e-12) {
			const sD = Math.sqrt(Math.max(0, D));
			roots = [(-q1 - sD) / (2 * p2), (-q1 + sD) / (2 * p2)];
		}
	}
	roots = [
		...new Set(
			roots.filter((t) => t > 1e-6 && t < 1 - 1e-6).map((t) => +t.toFixed(9)),
		),
	].sort((a, b) => a - b);
	if (rot != null) roots = [];
	const flipsAt = (r: number) =>
		detAt(Math.max(0, r - 0.01)) * detAt(Math.min(1, r + 0.01)) < 0;
	// 動いている間ずっと枠に収まる大きさ（途中の形も含めて）
	let m = 1;
	for (let k = 0; k <= 50; k++)
		for (const p of [
			[1, 0],
			[0, 1],
			[1, 1],
		])
			for (const c of mul(Mt(k / 50), p)) m = Math.max(m, Math.abs(c));
	const T = S(Math.max(1.6, m * 1.2));
	const Fstrokes: Pt[][] = [
		[
			[0.3, 0.15],
			[0.3, 0.85],
			[0.72, 0.85],
		],
		[
			[0.3, 0.5],
			[0.62, 0.5],
		],
	];
	// det のグラフ
	const GH = 118;
	const gl = 40;
	const gr = 14;
	const gt = 14;
	const gb = 26;
	let dmin = 0;
	let dmax = 1;
	for (let k = 0; k <= 100; k++) {
		const d = detAt(k / 100);
		dmin = Math.min(dmin, d);
		dmax = Math.max(dmax, d);
	}
	const pad = (dmax - dmin) * 0.12;
	dmin -= pad;
	dmax += pad;
	const gx = (t: number) => gl + t * (W - gl - gr);
	const gy = (d: number) => gt + ((dmax - d) / (dmax - dmin)) * (GH - gt - gb);

	root.classList.add("fa", "fa-linmap");
	root.innerHTML = `<div class="fa-row"><div class="fa-fig"><div class="fa-graphbox"></div></div><div class="fa-panel">
      <div class="fa-ctrl" style="margin-top:0"><button type="button" class="fa-btn fa-primary fa-play">▶ 動かして見る</button></div>
      <input type="range" class="fa-range" min="0" max="1000" value="1000" aria-label="E から A への進み具合">
      <div class="fa-read"></div>
      <div class="fa-end"></div>
      <p class="fa-note">${esc(matText(data.A))}、det A = ${esc(detStr)}。${rot != null ? `原点のまわりに回す角度を 0° から ${esc(String(data.rot_deg))}° まで少しずつ増やす。` : "単位行列 E から A まで少しずつ変える。"}薄い点線の正方形ともとの F が変える前の形。<span class="fa-blue">Ae₁</span>・<span class="fa-green">Ae₂</span> は A の1列目・2列目、原点の矢印は Ae₁ から Ae₂ への回る向き。下のグラフは各時点の det。</p>
    </div></div>`;
	const svg = newSvg(
		"単位正方形が A によって平行四辺形に変形する。面積の倍率が det で、負のときは F の字が裏返る",
	);
	const graph = newSvg(
		"E から A へ変える間の det の変化。0 を通る所で図形がつぶれ、符号が変わると裏返る",
		GH,
	);
	graph.classList.add("fa-graph");
	q(root, "fa-fig").insertBefore(svg, q(root, "fa-graphbox"));
	q(root, "fa-graphbox").appendChild(graph);
	const read = q(root, "fa-read");
	const endEl = q(root, "fa-end");
	const btn = q<HTMLButtonElement>(root, "fa-play");
	const range = q<HTMLInputElement>(root, "fa-range");

	let t = 1;
	let play = false;
	let hold = 0;
	const colOf = (d: number) => (d > 1e-9 ? BLUE : d < -1e-9 ? VERM : GRAY);
	function drawGraph() {
		clear(graph);
		// 0 の線と目盛り
		seg(graph, [gl, gy(0)], [W - gr, gy(0)], "#9a9a9a", 1);
		textAt(graph, gl - 6, gy(0) + 4, "0", GRAY, "end", 11, "400");
		if (dmax > 1.05) {
			seg(graph, [gl - 3, gy(1)], [gl, gy(1)], "#9a9a9a");
			textAt(graph, gl - 6, gy(1) + 4, "1", GRAY, "end", 11, "400");
		}
		textAt(graph, gl, gt - 2, "det（面積の倍率）", GRAY, "start", 11, "400");
		textAt(graph, gx(0), GH - 6, "E", GRAY, "middle", 12);
		textAt(graph, gx(1), GH - 6, "A", GRAY, "middle", 12);
		// 曲線：全体は薄く、ここまで進んだ所は濃く（符号で色を分ける）
		const N = 120;
		for (let k = 0; k < N; k++) {
			const t0 = k / N;
			const t1 = (k + 1) / N;
			const d0 = detAt(t0);
			const d1 = detAt(t1);
			const done = t1 <= t + 1e-9;
			const c = colOf((d0 + d1) / 2);
			if (done)
				graph.appendChild(
					sv("polygon", {
						points: `${gx(t0)},${gy(0)} ${gx(t0)},${gy(d0)} ${gx(t1)},${gy(d1)} ${gx(t1)},${gy(0)}`,
						fill: c,
						"fill-opacity": 0.12,
					}),
				);
			seg(
				graph,
				[gx(t0), gy(d0)],
				[gx(t1), gy(d1)],
				done ? c : FAINT,
				done ? 2.4 : 1.6,
			);
		}
		for (const r of roots) {
			const reached = r <= t + 1e-9;
			graph.appendChild(
				sv("circle", {
					cx: gx(r),
					cy: gy(0),
					r: 4,
					fill: reached ? INK : "#fff",
					stroke: INK,
					"stroke-width": 1.2,
				}),
			);
			if (reached)
				textAt(
					graph,
					gx(r),
					gy(0) + (dmin < -0.3 * (dmax - dmin) ? -8 : 16),
					flipsAt(r) ? "ここで裏返る" : "ここでつぶれる",
					INK,
					"middle",
					11,
				);
		}
		const d = detAt(t);
		seg(graph, [gx(t), gt], [gx(t), GH - gb], "#c8c8c8", 1, {
			"stroke-dasharray": "2 3",
		});
		graph.appendChild(
			sv("circle", { cx: gx(t), cy: gy(d), r: 5, fill: colOf(d) }),
		);
	}
	function draw() {
		clear(svg);
		const M = Mt(t);
		const det = M[0] * M[3] - M[1] * M[2];
		for (let k = -3; k <= 3; k++) {
			for (const [s, e] of [
				[
					[k, -3],
					[k, 3],
				],
				[
					[-3, k],
					[3, k],
				],
			]) {
				const a = mul(M, s);
				const b = mul(M, e);
				seg(svg, T.px(a[0], a[1]), T.px(b[0], b[1]), "#e6ebf1");
			}
		}
		axes(svg, T);
		const c = colOf(det);
		const unitSq: Pt[] = [
			[0, 0],
			[1, 0],
			[1, 1],
			[0, 1],
		];
		// 変える前の形（薄く）
		if (t > 1e-6) {
			svg.appendChild(
				sv("polygon", {
					points: unitSq.map((p) => T.px(p[0], p[1]).join(",")).join(" "),
					fill: "none",
					stroke: "#b5b5b5",
					"stroke-width": 1.2,
					"stroke-dasharray": "3 3",
				}),
			);
			for (const st of Fstrokes)
				for (let i = 0; i < st.length - 1; i++)
					seg(
						svg,
						T.px(st[i][0], st[i][1]),
						T.px(st[i + 1][0], st[i + 1][1]),
						"#c4c4c4",
						2.2,
						{
							"stroke-linecap": "round",
						},
					);
		}
		const quad = unitSq.map((p) => {
			const v = mul(M, p);
			return T.px(v[0], v[1]);
		});
		svg.appendChild(
			sv("polygon", {
				points: quad.map((p) => p.join(",")).join(" "),
				fill: c,
				"fill-opacity": 0.16,
				stroke: c,
				"stroke-width": 1.8,
			}),
		);
		for (const st of Fstrokes)
			for (let i = 0; i < st.length - 1; i++) {
				const a = mul(M, st[i]);
				const b = mul(M, st[i + 1]);
				seg(svg, T.px(a[0], a[1]), T.px(b[0], b[1]), c, 3.6, {
					"stroke-linecap": "round",
				});
			}
		const a1 = mul(M, [1, 0]);
		const a2 = mul(M, [0, 1]);
		// Ae₁ から Ae₂ への回る向き（左回り＝もとと同じ、右回り＝裏返し）
		if (Math.abs(det) > 0.03 && hyp(a1) > 0.05 && hyp(a2) > 0.05) {
			let da = Math.atan2(a2[1], a2[0]) - Math.atan2(a1[1], a1[0]);
			while (da > Math.PI) da -= 2 * Math.PI;
			while (da < -Math.PI) da += 2 * Math.PI;
			arcPx(
				svg,
				T.px(0, 0),
				Math.min(44, 0.45 * T.s * Math.min(hyp(a1), hyp(a2))),
				Math.atan2(a1[1], a1[0]),
				da * 0.86,
				c,
				2.6,
				true,
			);
		}
		arrow(svg, T, a1, BLUE, 2.8);
		arrow(svg, T, a2, GREEN, 2.8);
		const e1 = T.px(a1[0], a1[1]);
		const e2 = T.px(a2[0], a2[1]);
		const near = Math.hypot(e1[0] - e2[0], e1[1] - e2[1]) < 30;
		labelIn(svg, T, a1, "Ae₁", BLUE, 14, near ? 14 : 8);
		labelIn(svg, T, a2, "Ae₂", GREEN, 14, near ? -18 : 8);
		// 面積の数（平行四辺形が十分大きいときだけ中に書く）
		const areaPx = Math.abs(det) * T.s * T.s;
		if (areaPx > 2200 && rot == null) { // 回転では F の字と重なる（面積 1 は下の det で読める）
			const cx = quad.reduce((s, p) => s + p[0], 0) / 4;
			const cy = quad.reduce((s, p) => s + p[1], 0) / 4;
			textAt(svg, cx, cy + 22, `面積 ${fmt(Math.abs(det))}`, c, "middle", 13);
		}
		const atEnd = t >= 1 - 1e-9;
		const detTxt = atEnd ? detStr : fmt(det);
		let extra = "";
		if (!atEnd && t > 0 && Math.abs(det) < 0.02)
			extra = roots.some((r) => Math.abs(r - t) < 0.01 && flipsAt(r))
				? "　← 面積 0（ここで裏返る）"
				: "　← 面積 0（一瞬つぶれる）";
		const turn =
			Math.abs(det) < 0.03
				? ""
				: det > 0
					? "　回る向き：左回り（もとと同じ）"
					: "　回る向き：右回り（裏返し）";
		read.innerHTML = `det = <b style="color:${c}">${esc(detTxt)}</b>${extra}<br><span class="fa-sub">${turn.trim()}</span>`;
		if (atEnd && singular) {
			endEl.className = "fa-end on fa-end-zero";
			endEl.textContent =
				"det A = 0：平面が直線（または1点）につぶれた。面積は 0 で、もとに戻す行列（逆行列）はない。";
		} else if (atEnd && detA < 0) {
			endEl.className = "fa-end on fa-end-neg";
			endEl.textContent =
				"det A < 0：途中で面積が 0 になり、F の字が裏返った（回る向きが逆になる）。";
		} else {
			endEl.className = "fa-end";
			endEl.textContent = "";
		}
		range.value = String(Math.round(t * 1000));
		drawGraph();
	}
	function setPlay(on: boolean) {
		play = on;
		btn.textContent = play ? "❚❚ 一時停止" : "▶ 動かして見る";
		if (play) loop.run();
		else loop.stop();
	}
	const loop = animLoop(root, () => {
		if (!play) return false;
		if (hold > 0) {
			hold--;
			return true;
		}
		const next = Math.min(1, t + 0.005);
		const r = roots.find((x) => x > t + 1e-9 && x <= next);
		if (r != null) {
			// det = 0 で止める
			t = r;
			hold = 90;
		} else t = next;
		draw();
		if (t >= 1 && hold === 0) {
			setPlay(false);
			return false;
		}
		return true;
	});
	btn.onclick = () => {
		if (reduce) {
			// 動きを減らす設定：補間せず、次の止まる所（det = 0）か終わりへ飛ぶ
			if (t >= 1) t = 0;
			else t = roots.find((x) => x > t + 1e-9) ?? 1;
			draw();
			return;
		}
		if (play) {
			setPlay(false);
			return;
		}
		if (t >= 1) {
			t = 0;
			draw();
		}
		setPlay(true);
	};
	range.oninput = () => {
		t = Number(range.value) / 1000;
		hold = 0;
		setPlay(false);
		draw();
	};

	draw(); // はじめの1コマ：A まで変えたあと（変える前の形を薄く重ね、det のグラフは全体）
	return {
		play() {
			t = 0;
			hold = 0;
			draw();
			if (reduce) {
				t = roots[0] ?? 1;
				draw();
			} else setPlay(true);
		},
		pause() {
			setPlay(false);
		},
		destroy() {
			loop.destroy();
			root.innerHTML = "";
		},
	};
}

// ---------------------------------------------------------------- ③ 連立方程式（掃き出しの各段）

type Row3 = [number, number, number];

export function mountSolve(root: HTMLElement, data: SolveData): FigInstance {
	const steps = (data?.steps || []).map((st, i) => ({
		label: st.label || `段 ${i + 1}`,
		text: st.text || "",
		eqs: String(st.text || "").split(/\s*／\s*/),
		rows: (st.rows || []).slice(0, 3).map((r): Row3 => {
			if (!Array.isArray(r) || r.length !== 3)
				throw new Error("rows は [a, b, c] の並びです");
			return [
				need(parseNum(r[0]), r[0]),
				need(parseNum(r[1]), r[1]),
				need(parseNum(r[2]), r[2]),
			];
		}),
		raw: (st.rows || []).slice(0, 3),
	}));
	if (!steps.length) throw new Error("steps がありません");
	const nRows = Math.max(...steps.map((s) => s.rows.length));
	if (!steps.every((s) => s.rows.length === nRows))
		throw new Error("段ごとの行の数がそろっていません");
	const kase = data.case;
	const sol: Pt | null =
		kase === "unique" &&
		Array.isArray(data.solution) &&
		data.solution.length === 2
			? [
					need(parseNum(data.solution[0]), data.solution[0]),
					need(parseNum(data.solution[1]), data.solution[1]),
				]
			: null;
	const lim = sol
		? Math.max(
				3.6,
				Math.ceil(Math.max(Math.abs(sol[0]), Math.abs(sol[1]))) + 1.6,
			)
		: 3.6;
	const T = S(lim);
	const reduce = reducedMotion();
	const STY: [string, string | null, string][] = [
		[BLUE, null, "①"],
		[VERM, "8 5", "②"],
		[GREEN, "2 5", "③"],
	];
	const same = (r1: Row3, r2: Row3) =>
		r1.every((v, i) => Math.abs(v - r2[i]) < 1e-9);
	const isZero = (r: Row3) => Math.abs(r[0]) < 1e-9 && Math.abs(r[1]) < 1e-9;

	root.classList.add("fa", "fa-solve");
	root.innerHTML = `<div class="fa-row"><div class="fa-fig"></div><div class="fa-panel">
      <div class="fa-ctrl" style="margin-top:0"><button type="button" class="fa-btn fa-primary fa-play">▶ 動かして見る</button>
      <button type="button" class="fa-btn fa-next">次の段</button><button type="button" class="fa-btn fa-reset">はじめから</button></div>
      <div class="fa-dots"></div>
      <div class="fa-read"></div>
      <div class="fa-end"></div>
      <p class="fa-note">式ごとに1本の直線。太い線がその段で変えた式、薄い点線は変える前の位置。行基本変形で直線が動いても、${sol ? "交点（解）は動かない" : "両方を満たす点の集まりは変わらない"}。</p>
    </div></div>`;
	const svg = newSvg(
		sol
			? "行基本変形で直線が動いても交点は変わらない"
			: "行基本変形で直線が動き、0x + 0y の式になると直線が消える",
	);
	q(root, "fa-fig").appendChild(svg);
	const read = q(root, "fa-read");
	const endEl = q(root, "fa-end");
	const playBtn = q<HTMLButtonElement>(root, "fa-play");
	const nextBtn = q<HTMLButtonElement>(root, "fa-next");
	const resetBtn = q<HTMLButtonElement>(root, "fa-reset");
	const dots = q(root, "fa-dots");

	let k = 0;
	let from: Row3[] | null = null;
	let s = 1;
	let auto = false;
	let hold = 0;
	function ends(r: Row3): [Pt, Pt] | null {
		const [a, b, c] = r;
		const L = lim;
		const pts: Pt[] = [];
		if (Math.abs(b) > 1e-9)
			for (const x of [-L, L]) {
				const y = (c - a * x) / b;
				if (Math.abs(y) <= L) pts.push([x, y]);
			}
		if (Math.abs(a) > 1e-9)
			for (const y of [-L, L]) {
				const x = (c - b * y) / a;
				if (Math.abs(x) <= L) pts.push([x, y]);
			}
		pts.sort((p, q2) => p[0] - q2[0] || p[1] - q2[1]);
		return pts.length >= 2 ? [pts[0], pts[pts.length - 1]] : null;
	}
	const lerpRow = (r1: Row3, r2: Row3, u: number): Row3 => [
		r1[0] * (1 - u) + r2[0] * u,
		r1[1] * (1 - u) + r2[1] * u,
		r1[2] * (1 - u) + r2[2] * u,
	];
	function line(
		r: Row3,
		i: number,
		{
			op = 1,
			w = 2.8,
			color,
			dash,
			text,
		}: {
			op?: number;
			w?: number;
			color?: string;
			dash?: string;
			text?: string | null;
		} = {},
	) {
		const e = ends(r);
		if (!e) return;
		const [c0, d0, mark] = STY[i];
		const c = color || c0;
		const a = T.px(e[0][0], e[0][1]);
		const b = T.px(e[1][0], e[1][1]);
		const dd = dash ?? d0;
		seg(svg, a, b, c, w, {
			"stroke-opacity": op,
			...(dd ? { "stroke-dasharray": dd } : {}),
		});
		if (text == null) return;
		// 式を線のそばに直接書く（①は線の終わり寄り、②は始め寄り。交点の近くを避ける）
		const ux = b[0] - a[0];
		const uy = b[1] - a[1];
		const L = Math.hypot(ux, uy) || 1;
		let nx = -uy / L; // 線に垂直
		let ny = ux / L;
		if (ny > 0) {
			// ②③は上側、①は下側に書く（平行な2本でもラベルが間に挟まらない）
			nx = -nx;
			ny = -ny;
		}
		if (i === 0) {
			nx = -nx;
			ny = -ny;
		}
		const str = `${mark} ${text}`;
		const wpx = str.length * 7.6;
		// 横書きの文字の箱が斜めの線にかからない距離（箱の半分の幅・高さを法線方向に写した分 + すき間）
		const d = (wpx / 2) * Math.abs(nx) + 7 * Math.abs(ny) + 6;
		// ①は線の終わり寄り、②は始め寄り（交点の近くを避ける）。枠からはみ出す位置なら、線に沿って内側へずらす
		const f0 = [0.86, 0.14, 0.5][i];
		const dir = f0 > 0.5 ? -1 : 1;
		let X = 0;
		let Y = 0;
		for (let j = 0; j <= 8; j++) {
			const f = Math.max(0.05, Math.min(0.95, f0 + dir * 0.08 * j));
			X = a[0] + (b[0] - a[0]) * f + nx * d;
			Y = a[1] + (b[1] - a[1]) * f + ny * d + (ny > 0 ? 9 : 5);
			if (X - wpx / 2 >= 4 && X + wpx / 2 <= W - 4 && Y >= 16 && Y <= W - 8)
				break;
		}
		X = Math.max(4 + wpx / 2, Math.min(W - 4 - wpx / 2, X));
		Y = Math.max(16, Math.min(W - 8, Y));
		const t = textAt(svg, X, Y, str, c, "middle", 13);
		t.setAttribute("opacity", String(Math.max(op, 0.55)));
	}
	function zeroMsg(raw: Num, c: number) {
		return Math.abs(c) > 1e-9
			? `0x + 0y = ${disp(raw)} を満たす点はない → 解なし`
			: "0x + 0y = 0 はどの点も満たす → 1本だけが残る";
	}
	function draw() {
		clear(svg);
		axes(svg, T);
		const st = steps[k];
		const prev = k > 0 ? steps[k - 1] : null;
		const tween = from && s < 1 ? from : null;
		const msgs: string[] = [];
		// 変える前の位置（はじめの式と違う行だけ、薄い点線）
		if (k > 0)
			steps[0].rows.forEach((r0, i) => {
				if (!same(r0, st.rows[i]) && !isZero(r0))
					line(r0, i, { op: 0.5, w: 1.3, color: "#b9b9b9", dash: "3 4" });
			});
		st.rows.forEach((target, i) => {
			const changed = !!prev && !same(prev.rows[i], target);
			const r = tween ? lerpRow(tween[i], target, s) : target;
			let op = prev && !changed ? 0.55 : 1;
			if (isZero(target)) {
				if (!tween) {
					msgs.push(zeroMsg(st.raw[i][2], target[2]));
					return;
				}
				const n0 = Math.hypot(tween[i][0], tween[i][1]);
				op =
					n0 > 1e-9
						? Math.max(0.15, Math.min(1, Math.hypot(r[0], r[1]) / n0))
						: 0.15;
				if (isZero(r)) return;
			}
			line(r, i, {
				op,
				w: changed ? 3.6 : 2.4,
				text: tween ? null : st.eqs[i] || "",
			});
		});
		if (sol) {
			const p = T.px(sol[0], sol[1]);
			svg.appendChild(sv("circle", { cx: p[0], cy: p[1], r: 6, fill: INK }));
			const solution = data.solution ?? [];
			label(
				svg,
				T,
				sol,
				`(${disp(solution[0])}, ${disp(solution[1])})`,
				INK,
				10,
				18,
			);
		}
		if (msgs.length) {
			const bad = msgs.some((mm) => mm.includes("解なし"));
			textAt(svg, W / 2, W - 14, msgs[0], bad ? VERM : INK, "middle", 13);
		}
		dots.innerHTML = steps
			.map(
				(_, i) =>
					`<span class="${i === k ? "on" : i < k ? "done" : ""}"></span>`,
			)
			.join("");
		const eqHtml = st.eqs
			.map((e, i) => {
				const changed = prev && !same(prev.rows[i], st.rows[i]);
				return `<span style="color:${STY[i]?.[0] ?? INK}">${STY[i]?.[2] ?? ""}</span> ${changed ? `<b>${esc(e)}</b>` : esc(e)}`;
			})
			.join("<br>");
		read.innerHTML = `段 ${k + 1}/${steps.length}：<b>${esc(st.label)}</b><br>${eqHtml}`;
		endEl.className = msgs.length
			? `fa-end on${msgs.some((mm) => mm.includes("解なし")) ? " fa-end-neg" : ""}`
			: "fa-end";
		endEl.textContent = msgs.join("　");
		nextBtn.disabled = k >= steps.length - 1;
	}
	function setAuto(on: boolean) {
		auto = on;
		playBtn.textContent = auto ? "❚❚ 一時停止" : "▶ 動かして見る";
		if (auto) loop.run();
	}
	const loop = animLoop(root, () => {
		if (s < 1) {
			s = Math.min(1, s + 0.022);
			if (s >= 1) {
				from = null;
				hold = 70;
			}
			draw();
			return true;
		}
		if (!auto) return false;
		if (hold > 0) {
			hold--;
			return true;
		}
		if (k >= steps.length - 1) {
			setAuto(false);
			return false;
		}
		go();
		return true;
	});
	function go() {
		if (k >= steps.length - 1) return;
		from = steps[k].rows;
		k++;
		if (reduce) {
			// 補間せずに飛ぶ
			s = 1;
			from = null;
			draw();
			return;
		}
		s = 0;
		draw();
		loop.run();
	}
	playBtn.onclick = () => {
		if (auto) {
			setAuto(false);
			return;
		}
		if (reduce) {
			if (k >= steps.length - 1) {
				k = 0;
				draw();
			} else go();
			return;
		}
		if (k >= steps.length - 1) {
			k = 0;
			from = null;
			s = 1;
			draw();
			hold = 40;
		}
		setAuto(true);
	};
	nextBtn.onclick = () => {
		setAuto(false);
		go();
	};
	resetBtn.onclick = () => {
		setAuto(false);
		loop.stop();
		k = 0;
		from = null;
		s = 1;
		draw();
	};
	draw();
	return {
		next: go,
		play() {
			k = 0;
			from = null;
			s = 1;
			hold = 40;
			draw();
			if (reduce) go();
			else setAuto(true);
		},
		pause() {
			setAuto(false);
		},
		destroy() {
			loop.destroy();
			root.innerHTML = "";
		},
	};
}

// 応答の template → 部品。data の形は図の種類ごとに違う（中で数を読めなければ例外を投げ、呼ぶ側が静止図にする）
export const mounters: Record<
	string,
	(root: HTMLElement, data: unknown) => FigInstance
> = {
	eigen: (root, data) => mountEigen(root, data as EigenData),
	linmap: (root, data) => mountLinmap(root, data as LinmapData),
	solve: (root, data) => mountSolve(root, data as SolveData),
};
